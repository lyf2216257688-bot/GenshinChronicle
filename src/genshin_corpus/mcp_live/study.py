"""Durable release-scoped research, verified source readback and Packet delivery."""

from contextlib import ExitStack, closing
from difflib import SequenceMatcher
import re
import sqlite3
import time

from ..evidence_io import digest, require
from ..generation.clean_evidence import (EVIDENCE_QUALITY_ADMISSION, EvidenceReader, assemble, fragment_content,
                                         validate_citations)
from ..mcp_offline.study import Studies, WRITES as BASE_WRITES, load, page, put
from ..model_calls import locked
from ..rag.clean_research_catalog import _row as catalog_row
from ..retrieval.clean_based.query_v2 import ResearchQuery
from .evidence import CITATION_PATTERN, MARKER, evidence_key, quote_location
from .store import (DEFAULT_LIMITS, HISTORY_PAGE, MAX_SAFE_INTEGER, Exhausted, History,
                    budget_view, init_store, limits_from, upgrade_state)


GRANT = "grant_study_budget"
WRITES = {*BASE_WRITES, GRANT}
FIRST_READS = 6
BUDGET = {"context_tokens": 60000, "output_tokens": 8192, "thinking_tokens": 0}


def assemble_live(groups, receipts, context, selection=None, *, preserve=(), working_scope=None):
    options = {"context": context, "budget": BUDGET, "selection_ids": selection, "working_scope": working_scope}
    if selection is not None:
        require(len(selection) == len(set(selection)), "Repeated selection ID")
        options["selection_ids"] = list(dict.fromkeys([*preserve, *selection]))
        packet = assemble(groups, receipts, **options, compact_content=True)
        require(set(preserve) <= {entry["fragment_id"] for entry in packet["evidence"]},
                "Selection would replace preserved evidence")
        return packet
    original = assemble(groups, receipts, **options)
    preserved = [entry["fragment_id"] for entry in original["evidence"]]
    compact = assemble(groups, receipts, **{**options, "selection_ids": preserved},
                       admission=EVIDENCE_QUALITY_ADMISSION, compact_content=True)
    visible = {entry["fragment_id"] for entry in compact["evidence"]}
    return compact if set(preserved) <= visible else original


class LiveStudies:
    def __init__(self, releases, root, active):
        self.releases, self.root = releases, root
        self.active = releases.selected(active)
        # Use the same content-addressed artifact and operation tables as the offline service.
        self.path = Studies(None, root).path
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            init_store(db)

    def close(self):
        self.releases.close()

    def record_delivery(self, delivery):
        # Serialize with study mutations. The protocol calls this after a
        # successful flush and before accepting the host's next request.
        with locked(self.root / "write.lock"), closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            db.execute("INSERT INTO live_deliveries VALUES (?,?,?)",
                       (delivery["study"], delivery["id"], put(db, delivery)))

    def call(self, name, args, check):
        if name == "get_scope":
            return {"new_studies": self.active.summary(), "releases": self.releases.catalog(),
                    "retrieval": "S0", "reranking": "bge_structural", "remote_calls": 0,
                    "limits": DEFAULT_LIMITS.copy()}
        study, writing = args["study"], name in WRITES
        with ExitStack() as stack:
            if writing:
                try:
                    stack.enter_context(locked(self.root / "write.lock"))
                except OSError as exc:
                    raise ValueError("Study store is busy") from exc
            db = stack.enter_context(closing(sqlite3.connect(self.path, timeout=2)))
            db.execute("BEGIN")
            row = db.execute("SELECT binding,state FROM studies WHERE id=?", (study,)).fetchone()
            state = load(db, row[1]) if row else None
            binding = row[0] if row else self.active.binding
            if writing or name == "request_status":
                saved = db.execute("SELECT args,result FROM operations WHERE study=? AND id=?",
                                   (study, args["request_id"])).fetchone()
                if name == "request_status":
                    if saved:
                        return {"status": "committed", "result": load(db, saved[1])}
                    failure = db.execute("SELECT error_type FROM failed_attempts WHERE study=? AND id=? "
                                         "ORDER BY rowid DESC LIMIT 1",
                                         (study, args["request_id"])).fetchone()
                    return {"status": "no_committed_result", "last_failure_type": failure[0] if failure else None}
                if saved:
                    require(load(db, saved[0]) == [name, args], "Request ID reused with different arguments")
                    return load(db, saved[1])
            if name == "open_study":
                require(state is None and args["question"].strip(), "Existing study or empty question")
                release = self.active
                state = {"version": 2, "release": release.key, "raw_run": release.spec["raw_run"],
                         "question": args["question"], "current": None, "last_packet_read_count": 0,
                         "limits": limits_from(args), "used": dict.fromkeys(DEFAULT_LIMITS, 0)}
                require("budget" not in args or args.get("authorization", "").strip(),
                        "Explicit quota requires a user authorization note")
            else:
                require(state is not None, "Unknown study")
                try:
                    release = self.releases.resolve(state["release"], binding)
                except ValueError:
                    require(not writing, "Study is archived and read only")
                    release = None
            history = History(db, study, binding)
            legacy = state if "version" not in state else None
            if legacy is not None:
                count, = db.execute("SELECT count(*) FROM operations WHERE study=?", (study,)).fetchone()
                state = upgrade_state(legacy, count)
                first = db.execute("SELECT result FROM operations WHERE study=? ORDER BY rowid LIMIT 1",
                                   (study,)).fetchone()
                state["raw_run"] = load(db, first[0])["raw_run"]
            try:
                check()
                if release is not None:
                    release.files.check()
                if legacy is not None:
                    if writing:
                        migrate(history, legacy, check)
                    else:
                        history = LegacyHistory(db, study, binding, legacy)
                research = Research(history, release, state, check)
                if name in BASE_WRITES:
                    research.require_budget("operations")
                result = research.run(name, args, self.root)
                if release is not None:
                    release.files.check()
                check()
                if name in BASE_WRITES:
                    state["used"]["operations"] += 1
                result.update(study=study, binding=binding, release=state["release"], raw_run=state["raw_run"])
                if writing or name == "get_study":
                    result["budget"] = research.budget()
                if writing:
                    result["execution_binding"] = release.binding
                    db.execute("INSERT INTO studies VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state",
                               (study, binding, put(db, state)))
                    db.execute("INSERT INTO operations VALUES (?,?,?,?)",
                               (study, args["request_id"], put(db, [name, args]), put(db, result)))
                    check()
                db.commit()
            except Exception as exc:
                db.rollback()
                if writing:
                    db.execute("INSERT INTO failed_attempts VALUES (?,?,?,?,?,?)",
                               (study, args["request_id"], binding, digest([name, args]),
                                type(exc).__name__, str(exc)[:512]))
                    db.commit()
                raise
            return result


def candidate_handles(ranked):
    return {c["chunk_id"]: digest(["gc-source-handle-1", ranked["input_bundle_id"],
                                   c["chunk_id"], digest(c["source"])]) for c in ranked["candidates"]}


class LegacyHistory(History):
    def __init__(self, db, study, binding, state):
        super().__init__(db, study, binding)
        self.state = state

    def get(self, kind, key):
        if kind == "queries":
            return self.state["groups"].get(key)
        if kind == "packets" and key in self.state["packets"]:
            ref = self.state["packets"][key]
            packet = load(self.db, ref)
            return {"ref": ref, "query_ids": list(self.state["groups"])[:len(packet["input_group_digests"])],
                    "citations": {}}
        return None

    def list(self, kind, *, offset=0, limit=None, values=False):
        items = {"queries": self.state["groups"], "packets": self.state["packets"]}.get(kind, {})
        return dict(list(items.items())[offset:][:limit])

    def read_refs(self, offset, limit):
        return [self.address("read", rid) for rid in list(self.state["reads"])[offset:offset + limit]]

    def receipt(self, field, value):
        if field == "read_ref":
            value = next((rid for rid in self.state["reads"] if self.address("read", rid) == value), None)
        require(value in self.state["reads"], "Foreign read receipt")
        return load(self.db, self.state["reads"][value])

    def scopes(self, chunk):
        return self.state["scopes"].get(chunk, [])


def migrate(history, state, check):
    reads = {rid: load(history.db, ref) for rid, ref in state["reads"].items()}
    wanted = {receipt["handle"] for receipt in reads.values()}
    for key, info in state["groups"].items():
        check()
        ranked = load(history.db, info["ref"])
        require(ranked["query"] == info["query"], "Legacy query binding changed")
        handles = candidate_handles(ranked)
        history.index_candidates(key, ranked, {cid: history.address("source", h) for cid, h in handles.items()})
        for candidate in ranked["candidates"]:
            handle = handles[candidate["chunk_id"]]
            if handle in wanted:
                history.add_read_candidate(handle, candidate)
                wanted.remove(handle)
        history.add("queries", key, query_info(ranked, info["ref"], []))
    require(not wanted, "Missing legacy candidate for receipt")
    for seq, receipt in enumerate(reads.values(), 1):
        history.add_read(receipt, seq)
    legacy = LegacyHistory(history.db, history.study, history.binding, state)
    for key in state["packets"]:
        history.add("packets", key, legacy.get("packets", key))


def query_info(ranked, ref, triggers, spent=None):
    return {"ref": ref, "query": ranked["query"], "candidates": len(ranked["candidates"]),
            "input_bundle_id": ranked["input_bundle_id"], "version": ranked["version"], "status": ranked["status"],
            "trigger_read_refs": triggers, "spent": spent}


class Research:
    def __init__(self, history, release, state, check):
        self.history, self.db, self.study = history, history.db, history.study
        self.release, self.state, self.check, self.address = release, state, check, history.address

    def budget(self):
        return budget_view(self.state["limits"], self.state["used"])

    def require_budget(self, dimension):
        if self.budget()[dimension]["remaining"] == 0 or self.state["used"][dimension] >= MAX_SAFE_INTEGER:
            raise Exhausted(dimension, self.budget())

    def grant(self, args):
        require(args.get("authorization", "").strip(), "Quota grant requires a user authorization note")
        additions = limits_from(args, grant=True)
        before = self.budget()
        for dimension, amount in additions.items():
            previous = self.state["limits"][dimension]
            value = None if previous is None or amount is None else previous + amount
            require(value is None or value <= MAX_SAFE_INTEGER, "Study budget exceeds safe integer range")
            self.state["limits"][dimension] = value
        grant = {"request_id": args["request_id"], "authorization": args["authorization"], "add": additions,
                 "before": before, "after": self.budget()}
        self.history.add("grants", args["request_id"], grant)
        return {"grant": grant}

    def group(self, query):
        info = self.history.get("queries", query)
        require(info is not None, "Query outside study")
        return load(self.db, info["ref"])

    def save_read(self, evidence, handle, scope):
        self.check()
        saved = self.history.read_for_handle(handle, scope)
        if saved is None:
            self.require_budget("reads")
        receipt = evidence.read(handle, scope)
        raw = receipt["source_snapshot"].get("raw_observations")
        effective_run = raw["effective"]["archive"]["run_id"] if raw else self.state["raw_run"]
        require(raw is None or raw["current"]["archive"]["run_id"] == self.state["raw_run"],
                "Foreign current Raw observation")
        require(all(t["raw_lineage"]["raw_run_id"] == effective_run
                    for f in receipt["fragments"] for t in f["texts"]), "Foreign effective Raw observation")
        if saved:
            require(saved[0] == receipt["receipt_id"], "Previously verified receipt changed")
        else:
            self.state["used"]["reads"] += 1
            self.history.add_read(receipt, self.state["used"]["reads"])
            self.history.add_read_candidate(handle, evidence.handles[handle])
        return receipt

    def search(self, args, root):
        self.require_budget("queries")
        question = self.state["question"]
        triggers = []
        if self.state["used"]["queries"] == 0:
            initial = args.get("initial_query")
            if initial is None:
                query = ResearchQuery(self.study, self.study, "original", question, question, question, question)
            else:
                subquestion = initial.get("subquestion", question)
                search = initial.get("search_text", initial.get("subquestion"))
                query = ResearchQuery(self.study, self.study, "original", question, subquestion, search,
                                      initial.get("rerank_text", subquestion),
                                      "subquestion" if "subquestion" in initial else "rewrite",
                                      trigger_gap=initial["reason"], version="gc-research-query-3")
            parents, refs = (), ()
        else:
            key, parent = args["request_id"], args["parent_query"]
            info = self.history.get("queries", parent)
            require(info and self.history.get("queries", key) is None, "Duplicate query or unknown parent")
            inputs = args.get("evidence_handles", [])
            refs = ()
            if inputs:
                handles = candidate_handles(self.group(parent)).values()
                offered = {self.address("source", h): h for h in handles}
                require(set(inputs) <= offered.keys(), "Foreign follow-up source handle")
                refs = tuple(offered[h] for h in inputs)
            previous = ResearchQuery.parse(info["query"])
            parents = (previous,)
            triggers = self.triggers(args.get("trigger_read_refs", []), parent)
            text = args["search_text"]
            query = ResearchQuery(self.study, self.study, key, question, args.get("subquestion", text),
                                  text, args.get("rerank_text", text), args.get("kind", "follow_up"),
                                  previous.round + 1, (parent,), refs, args["gap"])
        started = time.perf_counter()
        ranked = self.release.search(query, parents, refs, root / "queries", self.check)
        ranked_at = time.perf_counter()
        require(ranked["query"] == query.value(), "Ranked query identity differs")
        evidence = EvidenceReader(self.release.reader, verified_parent_ranges=True)
        handles = evidence.register(ranked)
        require(handles == candidate_handles(ranked), "Registered source handle differs")
        self.history.index_candidates(query.query_id, ranked,
                                      {cid: self.address("source", h) for cid, h in handles.items()})
        reads_before = self.state["used"]["reads"]
        for handle in list(handles.values())[:FIRST_READS]:
            if self.budget()["reads"]["remaining"] == 0:
                break
            if self.history.read_for_handle(handle, "chunk") is None:
                self.save_read(evidence, handle, "chunk")
        spent = {"queries": 1, "operations": 1, "reads": self.state["used"]["reads"] - reads_before}
        self.history.add("queries", query.query_id, query_info(ranked, put(self.db, ranked), triggers, spent))
        self.state["used"]["queries"] += 1
        result = self.publish({}, latest=(query.query_id, ranked))
        result.update(query=query.value(), search_seconds=ranked_at - started,
                      read_and_packet_seconds=time.perf_counter() - ranked_at,
                      search_coverage="ranked_candidates_only", candidate_count=len(handles),
                      trigger_read_refs=triggers, spent=spent)
        return result

    def working_set(self, selected, preserve, latest):
        counts = self.state["used"]
        if all(counts[k] <= DEFAULT_LIMITS[k] for k in ("queries", "reads")):
            query_ids = list(self.history.list("queries"))
            groups = {k: latest[1] if latest and k == latest[0] else self.group(k) for k in query_ids}
            receipts = {rid: load(self.db, ref) for rid, ref in self.history.reads()}
            return groups, receipts, None
        receipts = {}
        if selected is None:
            if self.state["current"]:
                old = self.packet(self.state["current"])
                receipts.update((entry["receipt_id"], self.history.receipt("receipt_id", entry["receipt_id"]))
                                for entry in old["evidence"])
            receipts.update((rid, load(self.db, ref)) for rid, ref in self.history.reads(
                since=self.state["last_packet_read_count"], limit=32, scope="chunk") if rid not in receipts)
        else:
            for fid in dict.fromkeys([*preserve, *selected]):
                receipt = self.history.receipt("fragment_id", fid)
                receipts[receipt["receipt_id"]] = receipt
        groups, refs = {}, []
        by_query = {}
        for receipt in receipts.values():
            handle = receipt["handle"]
            position = self.history.candidate(self.address("source", handle))
            require(position is not None, "Read receipt outside candidate history")
            key, rank = position
            by_query.setdefault(key, {})[rank] = handle
        ordered_queries = self.history.list("queries")
        for key in ordered_queries:
            candidates = by_query.get(key)
            if candidates or latest and key == latest[0]:
                info = self.history.get("queries", key)
                refs.append(info["ref"])
                groups[key] = {**{k: info[k] for k in ("input_bundle_id", "version", "status")},
                               "candidates": [self.history.read_candidate(h, rank)
                                              for rank, h in sorted((candidates or {}).items())]}
        scope = {"policy": "explicit_fragments" if selected is not None else "previous_packet_and_recent_reads",
                 "previous_packet_ref": self.state["current"], "ranked_group_refs": refs,
                 "query_ids": list(groups), "study_queries": counts["queries"], "study_reads": counts["reads"],
                 "outside_scope": "Other candidates and receipts remain in study history"}
        return groups, receipts, scope

    def publish(self, args, *, latest=None):
        selected = args.get("fragment_ids")
        preserve = ()
        if "preserve" in args:
            require(selected, "Preserving current evidence requires explicit fragments")
            request = args["preserve"]
            previous = self.packet(request["packet_ref"])
            citations = request["citation_ids"]
            previous_citations = [self.packet_citation(request["packet_ref"], cid) for cid in citations]
            require(set(previous_citations) <= previous["citations"].keys(), "Unknown preserved citation")
            preserve = [previous["citations"][cid]["fragment_id"] for cid in previous_citations]
        groups, receipts, scope = self.working_set(selected, preserve, latest)
        context = {"system": "依据已核验原文作答，保留来源范围、说话归属、条件和未知状态。",
                   "question": self.state["question"], "conversation": {"query_ids": list(groups)},
                   "tools": [], "protocol_history": []}
        packet = assemble_live(list(groups.values()), list(receipts.values()), context, selected, preserve=preserve,
                               working_scope=scope)
        pref = self.address("packet", packet["packet_id"])
        previous_info = self.history.get("packets", pref)
        if previous_info is None or not previous_info["citations"] and packet["evidence"]:
            bindings = self.register_citations(pref, packet, receipts, list(groups))
            info = {"ref": put(self.db, packet), "query_ids": list(groups), "citations": bindings}
            if previous_info is None:
                self.history.add("packets", pref, info)
            else:
                self.history.update("packets", pref, info)
        self.state["current"] = pref
        self.state["last_packet_read_count"] = self.state["used"]["reads"]
        result = {**self.packet_view(packet, 0), "query_ids": list(groups)}
        if selected is not None:
            result["selected_dispositions"] = [part for row in packet["dispositions"] for part in row["fragments"]
                                               if part["fragment_id"] in selected]
        if preserve:
            admitted = {e["fragment_id"]: e["citation_id"] for e in packet["evidence"]}
            result["preserved_citations"] = dict(zip(citations, (admitted[fid] for fid in preserve), strict=True))
        return result

    def register_citations(self, pref, packet, receipts, query_ids):
        included = {}
        for row in packet["dispositions"]:
            for part in row["fragments"]:
                if part["disposition"] in {"included", "context_expansion"}:
                    included[part["fragment_id"]] = query_ids[row["group"]]
        bindings = {}
        for entry in packet["evidence"]:
            rid = entry["receipt_id"]
            receipt = receipts[rid]
            bindings[entry["citation_id"]] = {
                "stable_id": self.history.citation(evidence_key(receipt), pref),
                "read_ref": self.address("read", rid), "query": included[entry["fragment_id"]]}
        return bindings

    def packet_info(self, pref):
        info = self.history.get("packets", pref)
        require(info is not None, "Foreign Packet")
        return info

    def packet(self, pref):
        packet = load(self.db, self.packet_info(pref)["ref"])
        require(self.address("packet", packet["packet_id"]) == pref, "Packet address changed")
        return packet

    def packet_citation(self, pref, citation):
        if citation and citation.startswith("S"):
            aliases = self.packet_info(pref)["citations"]
            cid = next((cid for cid, row in aliases.items() if row["stable_id"] == citation), None)
            require(cid is not None, "Unknown Packet stable citation")
            return cid
        return citation

    def packet_view(self, packet, offset, citation=None):
        pref = self.address("packet", packet["packet_id"])
        result = Studies.packet_view(packet, self.address, offset, citation=self.packet_citation(pref, citation))
        aliases = self.packet_info(pref)["citations"]
        return {**result, "budget": packet["policy"]["budget"], "packet_budget": packet["policy"]["budget"],
                "estimated_message_tokens": packet["estimated_message_tokens"], "citation_bindings": aliases}

    def triggers(self, inputs, parent):
        found = []
        for trigger in inputs:
            row = self.db.execute("SELECT ref FROM live_deliveries WHERE study=? AND id=?",
                                  (self.study, trigger["delivery_ref"])).fetchone()
            require(row is not None, "Unknown delivered evidence")
            delivery = load(self.db, row[0])
            receipt = self.history.receipt("read_ref", trigger["read_ref"])
            cid = None
            if "packet_ref" in delivery:
                pref = delivery["packet_ref"]
                packet = self.packet(pref)
                selector = self.packet_citation(pref, delivery.get("citation"))
                validate_citations(packet, packet["citations"])
                view = [e for e in packet["evidence"] if selector is None or e["citation_id"] == selector]
                cid = next((e["citation_id"] for e in view if e["receipt_id"] == receipt["receipt_id"]), None)
                require(cid is not None, "Trigger source was not delivered in this Packet")
                origin = self.packet_info(pref)["citations"].get(cid, {}).get("query")
                if origin is None:  # V1 has the original rank groups in its Packet dispositions.
                    info = self.packet_info(pref)
                    fid = packet["citations"][cid]["fragment_id"]
                    origin = next((info["query_ids"][row["group"]] for row in packet["dispositions"]
                                   for part in row["fragments"] if part["fragment_id"] == fid
                                   and part["disposition"] in {"included", "context_expansion"}), None)
            else:
                require(delivery.get("read_ref") == trigger["read_ref"], "Foreign trigger read receipt")
                view = fragment_content(receipt["fragments"][0])
                position = self.history.candidate(self.address("source", receipt["handle"]), delivery.get("query"))
                origin = position[0] if position else None
            require(origin is not None, "Trigger source query is unavailable")
            location = quote_location(view, receipt, delivery, trigger["quote"], citation=cid)
            found.append({**trigger, **location, "source_query": origin, "delivery": delivery})
        require(not found or any(row["source_query"] == parent for row in found),
                "Parent query did not supply a delivered trigger")
        return found

    def source_identity(self, receipt):
        fragment, = receipt["fragments"]
        row = receipt["source_snapshot"]
        raw = row.get("raw_observations")
        effective = raw["effective"]["archive"]["run_id"] if raw else self.state["raw_run"]
        return {"source_item": fragment["source_item"], "observation_id": fragment["observation_id"],
                "scope": receipt["scope"], "handle": self.address("source", receipt["handle"]),
                "read_ref": self.address("read", receipt["receipt_id"]),
                "current_raw_run": self.state["raw_run"], "effective_raw_run": effective,
                "raw_byte_revalidation": "current_and_effective" if raw else "not_performed"}

    def show_read(self, receipt, offset, query=None):
        fragment, = receipt["fragments"]
        result = {**self.source_identity(receipt), "receipt_id": receipt["receipt_id"], "fragment_id": fragment["fragment_id"],
                  "read_extent": receipt["read_extent"], "unread": receipt["unread"], "semantic_support": "NOT_EVALUATED",
                  "projection": page(fragment_content(fragment), offset)}
        if not isinstance(self.history, LegacyHistory):
            position = self.history.candidate(result["handle"], query)
            require(position is not None, "Read receipt outside source query")
            result["source_query"] = position[0]
        return result

    def status(self, args):
        kind = args.get("history")
        if kind:
            offset = args.get("offset", 0)
            if kind == "reads":
                rows = self.history.read_refs(offset, HISTORY_PAGE + 1)
            else:
                rows = list(self.history.list(kind, offset=offset, limit=HISTORY_PAGE + 1, values=True).items())
                if kind == "packets":
                    rows = [key for key, _ in rows]
                elif kind == "queries":
                    rows = [self.query_view(row) for _, row in rows]
                else:
                    rows = [row for _, row in rows]
            return {"history": kind, "rows": rows[:HISTORY_PAGE],
                    "next_offset": offset + HISTORY_PAGE if len(rows) > HISTORY_PAGE else None}
        result = {"question": self.state["question"], "current_packet_ref": self.state["current"],
                  "continuation": "writable" if self.release is not None else "read_only"}
        recent = self.history.list("queries", offset=max(0, self.state["used"]["queries"] - 1), limit=1)
        result["latest_query"] = next(iter(recent), None)
        if not args.get("summary_only"):
            queries = self.history.list("queries", limit=HISTORY_PAGE, values=True)
            result.update(queries=[self.query_view(row) for row in queries.values()],
                          packet_refs=list(self.history.list("packets", limit=HISTORY_PAGE)),
                          read_refs=self.history.read_refs(0, HISTORY_PAGE))
        return result

    def query_view(self, row):
        return {k: row[k] for k in ("query", "candidates", "trigger_read_refs", "spent") if k in row}

    def check_answer(self, args):
        pref = args["packet_ref"]
        require(args.get("historical") or pref == self.state["current"], "Foreign or superseded Packet")
        packet = self.packet(pref)
        ids = {}
        for match in MARKER.finditer(args["answer"]):
            ids.update(dict.fromkeys(re.findall(CITATION_PATTERN, match.group())))
        mapped = {cid: self.packet_citation(pref, cid) for cid in ids}
        status = validate_citations(packet, mapped.values())
        if not mapped:
            status["status"] = "MISSING"
        bindings = {label: packet["citations"][cid] for label, cid in mapped.items()}
        return {**status, "packet_ref": pref, "citations": bindings, "sources": {
            label: self.source_identity(self.history.receipt("receipt_id", entry["receipt_id"]))
            for label, entry in bindings.items()}}

    def run(self, name, args, root):
        if name == "get_study":
            return self.status(args)
        if name == GRANT:
            return self.grant(args)
        if name == "get_packet":
            citation = args.get("citation")
            pref = args.get("packet_ref")
            if pref is None:
                require(isinstance(citation, str) and citation.startswith("S"), "Packet address or stable citation required")
                pref = self.history.first_packet(citation)
            return self.packet_view(self.packet(pref), args.get("offset", 0), citation)
        if name == "check_answer":
            return self.check_answer(args)
        if name == "get_read":
            return self.show_read(self.history.receipt("read_ref", args["read_ref"]), args.get("offset", 0),
                                  args.get("query"))
        if name in {"open_study", "follow_query"}:
            return self.search(args, root)
        if name == "assemble_packet":
            return self.publish(args)
        if name == "browse_candidates":
            return self.browse(self.group(args["query"]), args)
        if name == "read_source":
            evidence = EvidenceReader(self.release.reader, verified_parent_ranges=True)
            position = self.history.candidate(args["handle"], args.get("query"))
            require(position is not None, "Source handle outside study")
            query, rank = position
            ranked = self.group(query)
            item = ranked["candidates"][rank - 1]
            handle = digest(["gc-source-handle-1", ranked["input_bundle_id"], item["chunk_id"], digest(item["source"])])
            require(self.address("source", handle) == args["handle"]
                    and item["reranking"]["final_rank"] == rank, "Candidate index binding changed")
            evidence.handles[handle] = item
            return self.show_read(self.save_read(evidence, handle, args["scope"]), 0, query)
        raise ValueError("Unknown study action")

    def browse(self, ranked, args):
        key, start = args["query"], args.get("offset", 0)
        handles = candidate_handles(ranked)
        items = ranked["candidates"]
        query_total = len(items)
        match_text = args.get("match_text")
        if match_text is not None:
            phrase = match_text.strip().casefold()
            require(phrase, "Empty navigation phrase")
            items = [item for item in items if matches_candidate(item, phrase)]
        pref = self.state["current"]
        packet = self.packet(pref)
        query_ids = self.packet_info(pref)["query_ids"]
        index = query_ids.index(key) if key in query_ids else -1
        dispositions = {d["chunk_id"]: d["disposition"] for d in packet["dispositions"] if d["group"] == index}
        require(start <= len(items), "Candidate cursor outside group")
        rows = []
        matcher = SequenceMatcher(None, "", ranked["query"]["search_text"][:500], autojunk=False)
        for item in items[start:start + 12]:
            cid = item["chunk_id"]
            scopes = self.history.scopes(cid)
            disposition = dispositions.get(cid, "outside_working_set")
            included = disposition in {"included", "context_expansion"}
            status = "in_current_packet" if included else "read" if scopes else "not_read"
            row = catalog_row(item, item["reranking"]["final_rank"], self.address("source", handles[cid]),
                              matcher, status, {}, included)
            rows.append({**row, "read_scopes": scopes, "packet_disposition": disposition})
        end = start + len(rows)
        result = {"query": key, "total": len(items), "rows": rows, "navigation_only": True,
                  "next_offset": end if end < len(items) else None}
        if match_text is not None:
            result.update(match_text=match_text, query_total=query_total)
        return result


def matches_candidate(item, phrase):
    context = item["source"]["source_context"]
    labels = context["label_evidence"]
    headings = (labels.get("document_title"), labels.get("section_title"), context.get("group_title"))
    return phrase in item["chunk"]["retrieval_text"].casefold() or any(
        phrase in heading["text"].casefold() for heading in headings if heading and heading.get("text"))
