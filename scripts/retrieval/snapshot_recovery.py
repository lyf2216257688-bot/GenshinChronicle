"""Rebind independently built snapshot assets without encoding or indexing."""

from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from genshin_corpus.chunking import pilot, snapshot_build as chunks
from genshin_corpus.clean import snapshot_build as clean
from genshin_corpus.collector.run_store import create_json
from genshin_corpus.evidence_io import digest, inside, read, require, sha
from genshin_corpus.indexing import snapshot_lexical as lexical, snapshot_vectors as vectors
from genshin_corpus.indexing.snapshot_inputs import ROWS, SnapshotInput, build_inputs
from genshin_corpus.retrieval.clean_based.snapshot import open_release, package, pin


ARMS = ("incremental", "full")
VERSION = "gc-corpus-binding-recovery-1"


def create_or_check(path, value):
    if path.exists():
        require(read(path) == value, "Recovered artifact differs: " + str(path))
    else:
        create_json(path, value)


def bound(ref):
    path = Path(ref["path"])
    require(path.is_absolute() and path == path.resolve() and sha(path) == ref["sha256"],
            "Recovery input binding differs: " + str(path))
    return path


def capture_sources(repo, run, seal_sha):
    """Capture only verified primary stage outputs from the original run."""
    require(read(run / "run.json")["execution_sha256"] == seal_sha, "Foreign source run")
    arms, files = {}, {}
    for arm in ARMS:
        stages = {}
        for stage in ("clean", "chunk", "inputs", "vectors", "bm25f", "release"):
            name = f"{arm}-{stage}"
            receipt = run / "receipts" / (name + ".json")
            record = read(receipt)
            require(record["stage"] == name and record["execution_sha256"] == seal_sha
                    and set(record["outputs"]) == {"main"}, "Foreign source receipt: " + name)
            target = record["outputs"]["main"]
            path = inside(run, target["path"])
            stages[stage] = {"path": str(path), "sha256": target["sha256"]}
            bound(stages[stage])
            files.update({receipt: sha(receipt), path: target["sha256"]})
        release, source, _, _ = open_release(bound(stages["release"]))
        require(release["input"] == stages["inputs"] and release["vectors"] == stages["vectors"]
                and release["bm25f"] == stages["bm25f"] and source.manifest["clean"] == stages["clean"]
                and {key: source.manifest["chunk"][key] for key in ("path", "sha256")} == stages["chunk"],
                "Original release and source receipts differ: " + arm)
        row_file = source.path.with_name(ROWS)
        files[row_file] = source.manifest["rows_sha256"]
        for layer in ("clean", "chunk"):
            manifest = read(bound(stages[layer]))
            plan = Path(stages[layer]["path"]).with_name("plan.json")
            files[plan] = manifest["plan_sha256"]
        arms[arm] = stages
    for name in ("run.json", "progress.jsonl"):
        path = run / name
        files[path] = sha(path)
    return {"version": VERSION, "root": str(run), "source_execution_sha256": seal_sha, "arms": arms}, {
        path.relative_to(repo).as_posix(): checksum for path, checksum in files.items()}


def recover_clean(source, output):
    path = bound(source)
    old = read(path)
    rules = clean._rules()
    old_plan = path.with_name("plan.json")
    require(old["schema_version"] == clean.VERSION and old["status"] == "complete"
            and old["rules"] == clean.legacy_rules(rules) and clean._logical_id(old) == old["logical_id"]
            and sha(old_plan) == old["plan_sha256"], "Unsupported Clean recovery source")
    plan = {**read(old_plan), "rules": rules, "recovery": {"version": VERSION, "source": source}}
    require(plan["current"] == old["current_raw"] and clean.legacy_rules(rules) == read(old_plan)["rules"],
            "Foreign Clean recovery plan")
    create_or_check(output / "plan.json", plan)
    archives, expected, changes, pending, records = {}, {}, {}, [], []
    current = clean._open_raw(old["current_raw"], archives)
    for original in old["records"]:
        entry = dict(original)
        cid = entry["source_item"]["content_id"]
        raw = clean._open_raw(entry["effective_raw"], archives)
        checksum = clean._read_record(entry, raw, check_serialization=True)
        if checksum != entry["record"]["sha256"]:
            require(plan["mode"] == "incremental" and entry["disposition"] == "reused"
                    and current.observation(cid) == entry["current_observation"]
                    and raw.observation(cid) == entry["effective_observation"]
                    and entry["current_observation"]["consumed_source_sha256"]
                    == entry["effective_observation"]["consumed_source_sha256"],
                    "Ineligible historical Clean correction: " + cid)
            expected[cid] = checksum
            changes[cid] = {"before": entry["record"], "effective_raw": entry["effective_raw"],
                            "current_raw": old["current_raw"], "reason": clean.SERIALIZATION}
            entry["disposition"] = "built"
            pending.append(entry)
        records.append(entry)
    clean.derive_records(pending, archives, output, expected=expected)
    for entry in pending:
        cid = entry["source_item"]["content_id"]
        raw = archives[Path(entry["effective_raw"]["root"])]
        require(clean._read_record(entry, raw, verify_origins=True, check_serialization=True) == expected[cid],
                "Recovered Clean proof differs: " + cid)
        changes[cid]["after"] = entry["record"]
    for raw in archives.values():
        raw.verify_binding()
    value = {**old, "rules": rules, "records": records, "plan_sha256": sha(output / "plan.json"),
             "counts": dict(Counter(row["disposition"] for row in records))}
    value["logical_id"] = clean._logical_id(value)
    create_or_check(output / "normalization.json", {"version": VERSION, "source": source, "changes": changes})
    create_or_check(output / "manifest.json", value)
    return value


def _verify_recut(cid, entry, ranges, rules, tokenizers, job):
    ref = entry["record"]
    path = Path(ref["path"])
    item = entry["source_item"]
    selection = {key: rules[key] for key in ("bge_document_token_cap",)}
    selection.update(profiles=rules["profile"], review_content_ids=[])
    pilot._init_chunk_worker(path.parent, job, (item["source"], item["locale"], entry["effective_raw"]["run_id"]),
                             selection, tokenizers, digest([VERSION, ref, rules]))
    pilot._chunk_record_job({"content_id": cid, "observation_id": ref["clean_observation_id"],
                             "record_sha256": ref["sha256"], "record_path": path.name})
    for name, prior in ranges.items():
        piece = job / "_records" / ref["clean_observation_id"] / name
        observed = None if piece.stat().st_size == 0 else piece.read_bytes()
        require((prior is None and observed is None)
                or (prior is not None and observed == chunks._read_bytes(prior)),
                "Recovered Chunk range differs: " + cid + "/" + name)


def recover_chunk(source, clean_path, cleaned, selection, tokenizers, output):
    path = bound(source)
    old = read(path)
    old_plan = path.with_name("plan.json")
    rules = chunks._rules(read(selection), tokenizers)
    require(old["version"] == chunks.VERSION and old["status"] == "complete" and old["rules"] == rules
            and sha(old_plan) == old["plan_sha256"], "Foreign Chunk recovery source")
    prior_plan = read(old_plan)
    require(prior_plan["rules"] == rules and prior_plan["clean"] == old["clean_snapshot"],
            "Foreign Chunk recovery plan")
    plan = {**prior_plan, "clean": pin(clean_path), "recovery": {"version": VERSION, "source": source}}
    create_or_check(output / "plan.json", plan)
    records, old_ids, ids = {}, [], []
    changes = read(clean_path.with_name("normalization.json"))["changes"]
    with TemporaryDirectory(prefix="recut-", dir=output) as scratch:
        for row in cleaned["records"]:
            cid, ref = row["source_item"]["content_id"], row["record"]
            prior = old["records"][cid]
            require(prior["source_item"] == row["source_item"] and prior["artifact_id"] == chunks._record_id(prior, rules)
                    and prior["clean_observation_id"] == ref["clean_observation_id"], "Foreign Chunk source: " + cid)
            if cid in changes:
                require(changes[cid]["after"] == ref and changes[cid]["before"]["sha256"] == prior["clean_sha256"],
                        "Missing Clean transition proof: " + cid)
                _verify_recut(cid, row, prior["ranges"], rules, tokenizers, Path(scratch))
            else:
                require(prior["clean_sha256"] == ref["sha256"], "Unexpected Clean transition: " + cid)
            old_ids.append(prior["artifact_id"])
            entry = {**prior, "clean_sha256": ref["sha256"]}
            entry["artifact_id"] = chunks._record_id(entry, rules)
            ids.append(entry["artifact_id"])
            records[cid] = entry
    require(records.keys() == old["records"].keys() and digest(old_ids) == old["logical_id"],
            "Original Chunk coverage differs")
    create_or_check(output / "manifest.json", {**old, "clean_snapshot": plan["clean"], "records": records,
                    "plan_sha256": sha(output / "plan.json"), "logical_id": digest(ids)})


def recover_upstream(stages, selection, tokenizers, output):
    old = SnapshotInput(bound(stages["inputs"]))
    cleaned = recover_clean(stages["clean"], output / "clean")
    chunk = output / "chunk/manifest.json"
    recover_chunk(stages["chunk"], output / "clean/manifest.json", cleaned, selection, tokenizers, chunk.parent)
    target = output / "inputs"
    if not target.exists():
        with TemporaryDirectory(prefix="inputs-", dir=output) as scratch:
            prepared = Path(scratch) / "input"
            build_inputs(chunk, prepared)
            prepared.rename(target)
    new = SnapshotInput(target / "manifest.json")
    require(new.manifest["chunk"]["path"] == str(chunk) and new.manifest["clean"] == pin(output / "clean/manifest.json")
            and new.manifest["projection"] == old.manifest["projection"]
            and new.manifest["rows_sha256"] == old.manifest["rows_sha256"] and new.rows == old.rows,
            "Recovery changes the physical input projection")


def _equal_clean(cleans):
    require(all(item["logical_id"] == clean._logical_id(item) for item in cleans)
            and cleans[0]["logical_id"] == cleans[1]["logical_id"], "Independent Clean identities differ before indexing")
    return cleans[0]["logical_id"]


def clean_parity(left, right, output):
    clean_id = _equal_clean([read(path) for path in (left, right)])
    create_json(output, {"status": "PASS", "inputs": [pin(path) for path in (left, right)], "clean_logical_id": clean_id})


def upstream_parity(left, right, output):
    sources = [SnapshotInput(path) for path in (left, right)]
    a, b = sources
    clean_id = _equal_clean([read(source.manifest["clean"]["path"]) for source in sources])
    for source in sources:
        ids = []
        for cid, row in source.clean.items():
            chunk, record = source.chunk["records"][cid], row["record"]
            require(chunk["clean_sha256"] == record["sha256"] and chunk["source_item"] == row["source_item"]
                    and chunk["clean_observation_id"] == record["clean_observation_id"]
                    and chunk["artifact_id"] == chunks._record_id(chunk, source.chunk["rules"]),
                    "Independent Clean/Chunk binding differs before indexing: " + cid)
            ids.append(chunk["artifact_id"])
        require(source.chunk["logical_id"] == digest(ids), "Invalid Chunk identity before indexing")
    require(a.chunk["logical_id"] == b.chunk["logical_id"], "Independent Chunk identities differ before indexing")
    require(a.manifest["input_bundle_id"] == b.manifest["input_bundle_id"] and a.rows == b.rows
            and a.manifest["rows_sha256"] == b.manifest["rows_sha256"], "Independent input row maps differ before indexing")
    create_json(output, {"status": "PASS", "inputs": [pin(path) for path in (left, right)],
                         "clean_logical_id": clean_id, "chunk_logical_id": a.chunk["logical_id"],
                         "input_bundle_id": a.manifest["input_bundle_id"], "rows_sha256": a.manifest["rows_sha256"]})


def _owned(refs, root, layer):
    for ref in refs:
        path = bound(ref)
        require(path.is_relative_to(root / layer), "Physical payload is outside its original arm: " + str(path))


def recover_indexes(stages, arm_root, new_input, output):
    original = SnapshotInput(bound(stages["inputs"]))
    new = SnapshotInput(new_input)
    require(new.rows == original.rows and new.manifest["projection"] == original.manifest["projection"]
            and new.manifest["rows_sha256"] == original.manifest["rows_sha256"], "Foreign recovery index inputs")
    old_vector = vectors.VectorIndex(bound(stages["vectors"]), original)
    vector = old_vector.manifest
    _owned(vector["blocks"], arm_root, "vectors")
    require(set(vector["contract"]) == {"dense", "sparse"} and old_vector.active == vectors.active_keys(new)
            and vector["encoded_keys"] == {key: len(old_vector.active) for key in vector["contract"]}
            and not any(vector["reused_keys"].values()), "Source vectors lack an independent cold build")
    numerical = {**vector, **vectors.identity(new, vector["contract"]), "input_manifest": str(new.path),
                 "input_sha256": sha(new.path), "previous_blocks_sha256": digest(vector["blocks"]),
                 "reused_keys": {key: len(old_vector.active) for key in vector["contract"]},
                 "encoded_keys": {key: 0 for key in vector["contract"]}, "recovery_source": stages["vectors"]}

    old_bm = bound(stages["bm25f"])
    configuration = read(old_bm)["configuration"]
    # The membership and file checks open no scoring readers and require no segmenter.
    index = lexical.LexicalIndex(old_bm, original, configuration, None)
    index.close()
    bm25f = index.manifest
    _owned(bm25f["buckets"], arm_root, "bm25f")
    groups = lexical.assignments(new)
    require(groups == lexical.assignments(original) and bm25f["built_buckets"] == len(groups)
            and bm25f["reused_buckets"] == 0, "Source BM25F lacks an independent cold build")
    words = {**bm25f, **lexical.identity(new, configuration), "input_manifest": str(new.path),
             "input_sha256": sha(new.path), "prior_buckets_sha256": digest(bm25f["buckets"]),
             "reused_buckets": len(groups), "built_buckets": 0, "recovery_source": stages["bm25f"]}
    vector_path, bm_path = output / "vectors/manifest.json", output / "bm25f/manifest.json"
    create_or_check(vector_path, numerical)
    create_or_check(bm_path, words)
    release = output / "release.json"
    if not release.exists():
        package(new.path, vector_path, bm_path, release)
    else:
        value, _, _, _ = open_release(release)
        require(value["vectors"] == pin(vector_path) and value["bm25f"] == pin(bm_path)
                and value["input"] == pin(new.path), "Existing recovery release differs")


def retain_assets(origin, releases, output):
    """Record and revalidate the resolved dependencies before Quick completion."""
    all_arms = {}
    for arm, release_path in zip(ARMS, releases, strict=True):
        release, source, stores, binding = open_release(release_path)
        old = origin["arms"][arm]
        require(stores["vectors"]["recovery_source"] == old["vectors"]
                and stores["bm25f"]["recovery_source"] == old["bm25f"]
                and not any(stores["vectors"]["encoded_keys"].values()) and stores["bm25f"]["built_buckets"] == 0,
                "Release lacks the required recovery accounting")
        raw_roots = {source.current_raw["root"]: source.current_raw}
        clean_files, ranges, numerical_files, lexical_files = {}, {}, {}, {}
        for entry in source.clean.values():
            ref = entry["effective_raw"]
            require(raw_roots.setdefault(ref["root"], ref) == ref, "Inconsistent Raw retention binding")
            clean_ref = entry["record"]
            clean_files[str(bound(clean_ref))] = clean_ref["sha256"]
        for entry in source.chunk["records"].values():
            for name, ref in entry["ranges"].items():
                if ref is not None:
                    chunks._read_bytes(ref)
                    ranges.setdefault(ref["path"], set()).add(name)
        for root, ref in raw_roots.items():
            bound({"path": str(Path(root) / "metadata/manifest.json"), "sha256": ref["manifest_sha256"]})
        for layer, refs, destination, nested in (
            ("vectors", stores["vectors"]["blocks"], numerical_files, ""),
            ("bm25f", stores["bm25f"]["buckets"], lexical_files, "whoosh"),
        ):
            _owned(refs, Path(origin["root"]) / arm, layer)
            for ref in refs:
                path = Path(ref["path"])
                destination[str(path)] = ref["sha256"]
                for name, checksum in read(path)["files"].items():
                    payload = inside(path.parent / nested, name)
                    destination[str(bound({"path": str(payload), "sha256": checksum}))] = checksum
        binding.check()
        all_arms[arm] = {
            "release": pin(release_path), "manifests": {**{key: release[key] for key in ("input", "vectors", "bm25f")},
                                                      **{key: source.manifest[key] for key in ("clean", "chunk")}},
            "raw_archives": raw_roots, "clean_files": clean_files,
            "chunk_pack_paths": {path: sorted(names) for path, names in ranges.items()},
            "chunk_range_checksums": source.manifest["chunk"],
            "vector_files": numerical_files, "bm25f_files": lexical_files,
        }
    create_json(output, {"version": VERSION, "original_audit": origin, "arms": all_arms})
