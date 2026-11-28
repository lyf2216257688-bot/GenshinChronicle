"""Live tool contracts with real small source fixtures and controlled retrieval."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Event
import time
import tracemalloc
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from genshin_corpus.evidence_io import digest
from genshin_corpus.generation.clean_evidence import EvidenceReader
from genshin_corpus.mcp_live.evidence import delivery_response, evidence_key
from genshin_corpus.mcp_live.store import Exhausted
from genshin_corpus.mcp_live.study import LiveStudies, Research, candidate_handles
from genshin_corpus.mcp_offline.study import load
from genshin_corpus.retrieval.clean_based.query_v2 import fuse_v2, validate_ancestry
from genshin_corpus.retrieval.clean_based.rerank_v2 import rank_v2
from genshin_corpus.retrieval.clean_based.source import FileBinding
from tests.generation.test_clean_evidence import EvidenceFixture, profile


class FixtureReleases:
    def __init__(self, fixture):
        self.points = {}
        self.calls = []
        for key in ("older", "newer"):
            self.points[key] = SimpleNamespace(key=key, binding=digest(key), files=FileBinding(),
                                                reader=fixture.reader, spec={"raw_run": "fixture-run"})
            self.points[key].summary = lambda key=key: {"release": key, "binding": digest(key), "raw_run": "fixture-run"}

            def search(query, parents, refs, root, check, key=key):
                validate_ancestry(query, parents, refs)
                self.calls.append((key, query.value()))
                hits = [] if query.search_text == "无结果" else [
                    {**hit, "question_id": query.turn_id, "query_id": query.query_id,
                     "round": query.round, "kind": query.kind} for hit in fixture.hits]
                value = fuse_v2(query, hits, fixture.docs, profile(), input_bundle_id=fixture.reader.bundle_id, code={})
                return rank_v2(value, fixture.scores(value) if hits else None, fixture.selection)

            self.points[key].search = search

    def selected(self, key):
        return self.points[key]

    def resolve(self, key, binding):
        release = self.selected(key)
        if release.binding != binding:
            raise ValueError("Study bound to a different release or implementation")
        return release

    def catalog(self):
        return list(self.points)

    def close(self):
        pass


class LiveResearch(EvidenceFixture):
    def setUp(self):
        super().setUp()
        self.releases = FixtureReleases(self)
        self.audit = self.root / "audit"
        self.service = LiveStudies(self.releases, self.audit, "older")

    def call(self, name, study="s", check=lambda: None, **args):
        return self.service.call(name, {"study": study, **args}, check)

    def test_live_question_and_free_follow_up(self):
        question = "敌人来临前后，人物说了什么？"
        first = self.call("open_study", request_id="start", question=question)
        h = self.call("browse_candidates", query="original")["rows"][0]["handle"]
        result = self.call("follow_query", request_id="more", parent_query="original", gap="核对触发条件",
                           search_text="出现 条件", rerank_text="人物在何种条件下说话？", evidence_handles=[h])
        self.assertEqual(result["query_ids"], ["original", "more"])
        self.assertEqual(result["query"]["original_question"], question)
        self.assertEqual(result["query"]["search_text"], "出现 条件")
        self.assertEqual(result["query"]["rerank_text"], "人物在何种条件下说话？")
        self.assertEqual(result["query"]["round"], 1)
        self.assertEqual(result["search_coverage"], "ranked_candidates_only")
        self.assertGreater(result["candidate_count"], 0)
        self.assertNotEqual(first["packet_ref"], result["packet_ref"])
        self.assertEqual(self.call("get_packet", packet_ref=first["packet_ref"])["projection"], first["projection"])
        with self.assertRaisesRegex(ValueError, "superseded"):
            self.call("check_answer", packet_ref=first["packet_ref"], answer="[E01]")

    def test_navigation_phrase_preserves_original_ranks(self):
        self.call("open_study", request_id="start", question="问题")
        original = self.call("browse_candidates", query="original")
        match = original["rows"][0]
        filtered = self.call("browse_candidates", query="original", match_text=match["title"])
        self.assertEqual(filtered["query_total"], original["total"])
        self.assertEqual(filtered["rows"][0], match)
        self.assertTrue(filtered["navigation_only"])
        empty = self.call("browse_candidates", query="original", match_text="语料中没有此导航词")
        self.assertEqual(empty["rows"], [])
        self.assertIsNone(empty["next_offset"])

    def test_expanding_packet_preserves_cited_fragments(self):
        first = self.call("open_study", request_id="start", question="问题")
        candidate = self.call("browse_candidates", query="original")["rows"][0]
        source = self.call("read_source", request_id="source", handle=candidate["handle"], scope="parent")
        original = self.call("check_answer", packet_ref=first["packet_ref"],
                             answer=" ".join(f"[{cid}]" for cid in first["citation_ids"]))
        preserve = {"packet_ref": first["packet_ref"], "citation_ids": first["citation_ids"]}
        expanded = self.call("assemble_packet", request_id="expanded",
                             fragment_ids=[source["fragment_id"]], preserve=preserve)
        current = self.call("check_answer", packet_ref=expanded["packet_ref"],
                            answer=" ".join(f"[{cid}]" for cid in expanded["citation_ids"]))
        self.assertEqual(current["packet_ref"], expanded["packet_ref"])
        self.assertEqual(current["semantic_support"], "NOT_EVALUATED")
        self.assertEqual(expanded["preserved_citations"].keys(), original["citations"].keys())
        for previous, new in expanded["preserved_citations"].items():
            self.assertEqual(original["citations"][previous]["fragment_id"], current["citations"][new]["fragment_id"])
        self.assertLessEqual({item["fragment_id"] for item in original["citations"].values()},
                             {item["fragment_id"] for item in current["citations"].values()})
        self.assertEqual(expanded["selected_dispositions"][0]["disposition"], "context_expansion")
        with self.assertRaisesRegex(ValueError, "explicit fragments"):
            self.call("assemble_packet", request_id="invalid", preserve=preserve)
        with self.assertRaisesRegex(ValueError, "Unknown preserved citation"):
            self.call("assemble_packet", request_id="unknown", fragment_ids=[source["fragment_id"]],
                      preserve={**preserve, "citation_ids": ["E999"]})
        self.assertEqual(self.call("get_study")["current_packet_ref"], expanded["packet_ref"])

    def test_release_switch_rollback_and_source_isolation(self):
        first = self.call("open_study", request_id="start", question="任意标题")
        h = self.call("browse_candidates", query="original")["rows"][0]["handle"]
        self.service = LiveStudies(self.releases, self.audit, "newer")
        new = self.call("open_study", study="new", request_id="start", question="任意标题")
        self.assertNotEqual(first["binding"], new["binding"])
        self.assertEqual((first["release"], new["release"]), ("older", "newer"))
        with self.assertRaisesRegex(ValueError, "Foreign Packet"):
            self.call("get_packet", study="new", packet_ref=first["packet_ref"])
        with self.assertRaisesRegex(ValueError, "outside study"):
            self.call("read_source", study="new", request_id="bad", handle=h, scope="chunk")
        with self.assertRaisesRegex(ValueError, "Foreign follow-up"):
            self.call("follow_query", study="new", request_id="bad", parent_query="original",
                      gap="补查", search_text="新问题", evidence_handles=[h])
        old_read = self.call("read_source", request_id="source", handle=h, scope="chunk")
        self.assertEqual(old_read["release"], "older")
        self.service = LiveStudies(self.releases, self.audit, "older")
        self.assertEqual(self.call("request_status", study="new", request_id="start")["result"], new)
        self.assertEqual(self.call("get_read", read_ref=old_read["read_ref"]),
                         {k: v for k, v in old_read.items() if k not in {"budget", "execution_binding"}})
        self.assertEqual(len(self.releases.calls), 2)

    def test_cancelled_commit_and_worker_error_are_recoverable(self):
        executed = False
        run = Research.run

        def mark_completed(*args, **kwargs):
            nonlocal executed
            result = run(*args, **kwargs)
            executed = True
            return result

        def check():
            if executed:
                raise TimeoutError("Interrupted before commit")

        with patch.object(Research, "run", mark_completed), self.assertRaises(TimeoutError):
            self.call("open_study", request_id="start", question="问题", check=check)
        self.assertEqual(self.call("request_status", request_id="start"),
                         {"status": "no_committed_result", "last_failure_type": "TimeoutError"})
        with closing(sqlite3.connect(self.service.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM artifacts").fetchone(), (0,))
        with patch.object(self.releases.points["older"], "search", side_effect=OSError("Worker failed")):
            with self.assertRaises(OSError):
                self.call("open_study", request_id="start", question="问题")
        first = self.call("open_study", request_id="start", question="问题")
        self.assertEqual(self.call("open_study", request_id="start", question="问题"), first)
        with self.assertRaisesRegex(ValueError, "different arguments"):
            self.call("open_study", request_id="start", question="其他问题")

    def test_empty_and_corrupt_source(self):
        empty = self.call("open_study", request_id="empty", question="无结果")
        self.assertEqual(empty["projection"]["body"], [])
        self.assertEqual(self.call("check_answer", packet_ref=empty["packet_ref"], answer="无查证结果")["status"], "MISSING")
        self.call("open_study", study="real", request_id="start", question="问题")
        handle = self.call("browse_candidates", study="real", query="original")["rows"][0]["handle"]
        clean_path = self.reader.clean_root / self.ranked["candidates"][0]["source"]["clean_record"]["record_path"]
        clean_path.write_bytes(clean_path.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "Clean record changed"):
            self.call("read_source", study="real", request_id="reread", handle=handle, scope="chunk")

    def deliver(self, name, args, outcome):
        # Used by the transport once it has written this result to the host.
        result, event = delivery_response(name, args, outcome, "test-call")
        self.service.record_delivery(event)
        return result["delivery_ref"]

    def test_custom_budget_resume_grant_then_follow_delivered_clue(self):
        question = "调查人物来历与故事。"
        first = self.call("open_study", request_id="start", question=question,
                          budget={"queries": 100, "reads": 600, "operations": None},
                          authorization="本次可检索100次、阅读600次、操作无上限",
                          initial_query={"subquestion": "人物的简介记载什么？", "search_text": "人物 简介",
                                         "reason": "先通过简介寻找称谓线索"})
        self.assertEqual(first["query"]["original_question"], question)
        self.assertEqual(first["query"]["search_text"], "人物 简介")
        self.assertEqual(first["query"]["rerank_text"], "人物的简介记载什么？")
        self.assertEqual(first["budget"]["queries"], {"limit": 100, "used": 1, "remaining": 99})
        delivery = self.deliver("open_study", {}, first)
        marker = first["citation_bindings"]["E01"]
        packet_ref, stable = first["packet_ref"], marker["stable_id"]
        old = self.call("get_packet", packet_ref=packet_ref, citation=stable)
        self.service = LiveStudies(self.releases, self.audit, "older")
        self.assertEqual(self.call("get_study", summary_only=True)["current_packet_ref"], packet_ref)
        args = {"request_id": "grant", "authorization": "继续这项调查，再给一轮默认配额"}
        grant = self.call("grant_study_budget", **args)
        self.assertEqual(self.call("grant_study_budget", **args), grant)
        self.assertEqual(grant["budget"]["queries"], {"limit": 105, "used": 1, "remaining": 104})
        self.assertEqual(grant["budget"]["reads"]["limit"], 632)
        self.assertIsNone(grant["budget"]["operations"]["limit"])
        self.assertEqual(len(self.call("get_study", history="grants")["rows"]), 1)
        trigger = {"read_ref": marker["read_ref"], "delivery_ref": delivery, "quote": "简介原句😀"}
        follow = self.call("follow_query", request_id="next", parent_query="original", gap="追查简介中的线索",
                           search_text="简介原句", trigger_read_refs=[trigger])
        self.assertEqual(follow["study"], first["study"])
        self.assertEqual(follow["query"]["parent_query_ids"], ["original"])
        self.assertEqual(follow["query"]["original_question"], question)
        self.assertEqual(follow["budget"]["queries"]["used"], 2)
        self.assertEqual(follow["spent"], {"queries": 1, "reads": 0, "operations": 1})
        self.assertEqual(follow["trigger_read_refs"][0]["delivery"]["tool"], "open_study")
        self.assertEqual(self.call("get_packet", packet_ref=packet_ref, citation=stable), old)
        self.assertEqual(self.call("check_answer", packet_ref=packet_ref, historical=True,
                                   answer=f"【{stable}】")["status"], "PASS")
        second = self.call("open_study", study="other", request_id="open", question="另一题")
        self.assertEqual(second["budget"]["queries"]["limit"], 5)
        self.assertEqual(second["budget"]["reads"]["limit"], 32)
        self.assertEqual(second["budget"]["operations"]["limit"], 96)

    def test_grant_when_exhausted_and_cancel_before_commit(self):
        self.call("open_study", request_id="open", question="问题",
                  budget={"queries": 1, "reads": 1, "operations": 1}, authorization="每项一次")
        before = self.call("get_study")["budget"]
        self.assertTrue(all(entry["remaining"] == 0 for entry in before.values()))
        with self.assertRaises(Exhausted):
            self.call("follow_query", request_id="follow", parent_query="original", gap="缺口", search_text="检索")
        args = {"request_id": "grant", "authorization": "再给一轮默认配额"}
        original = Research.grant
        completed = False

        def grant(*a):
            nonlocal completed
            result = original(*a)
            completed = True
            return result

        def check():
            if completed:
                raise TimeoutError("aborted")

        with patch.object(Research, "grant", grant), self.assertRaises(TimeoutError):
            self.call("grant_study_budget", check=check, **args)
        self.assertEqual(self.call("get_study")["budget"], before)
        self.assertEqual(self.call("get_study", history="grants")["rows"], [])
        result = self.call("grant_study_budget", **args)
        self.assertEqual([result["budget"][k]["remaining"] for k in before], [5, 32, 96])
        with self.assertRaisesRegex(ValueError, "different arguments"):
            self.call("grant_study_budget", **{**args, "add": {"reads": 1}})

    def test_concurrent_grant_replays_one_addition(self):
        self.call("open_study", request_id="open", question="问题")
        args = {"request_id": "grant", "authorization": "再给一轮默认配额"}
        entered, resume = Event(), Event()
        original = Research.grant

        def grant(*a):
            entered.set()
            self.assertTrue(resume.wait(5))
            return original(*a)

        with patch.object(Research, "grant", grant), ThreadPoolExecutor(max_workers=2) as executor:
            work = executor.submit(self.call, "grant_study_budget", **args)
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaisesRegex(ValueError, "busy"):
                    self.call("grant_study_budget", **args)
            finally:
                resume.set()
            receipt = work.result()
        self.assertEqual(receipt, self.call("grant_study_budget", **args))
        self.assertEqual(self.call("get_study")["budget"]["queries"]["limit"], 10)

    def test_source_identity_reuses_number_for_two_real_candidate_entries(self):
        self.call("open_study", request_id="open", question="问题")
        candidates = self.call("browse_candidates", query="original")["rows"]
        original = candidates[1]
        same_parent = candidates[2]
        self.assertNotEqual(original["handle"], same_parent["handle"])
        left = self.call("read_source", request_id="left", handle=original["handle"], scope="parent")
        right = self.call("read_source", request_id="right", handle=same_parent["handle"], scope="parent")
        self.assertNotEqual(left["fragment_id"], right["fragment_id"])
        first = self.call("assemble_packet", request_id="first", fragment_ids=[left["fragment_id"]])
        first_alias, = first["citation_bindings"].values()
        old = self.call("get_packet", packet_ref=first["packet_ref"], citation=first_alias["stable_id"])
        self.call("follow_query", request_id="more", parent_query="original", gap="补充", search_text="下一轮")
        second = self.call("assemble_packet", request_id="second", fragment_ids=[right["fragment_id"]])
        second_alias, = second["citation_bindings"].values()
        self.assertEqual(first_alias["stable_id"], second_alias["stable_id"])
        self.assertNotEqual(first_alias["read_ref"], second_alias["read_ref"])
        self.assertNotEqual(first["packet_ref"], second["packet_ref"])
        self.assertEqual(self.call("get_packet", packet_ref=first["packet_ref"],
                                   citation=first_alias["stable_id"]), old)
        self.assertEqual(self.call("get_packet", citation=first_alias["stable_id"]), old)
        checked = self.call("check_answer", packet_ref=first["packet_ref"], historical=True,
                            answer=f"[{first_alias['stable_id']}]")
        self.assertEqual(checked["sources"][first_alias["stable_id"]]["read_ref"], left["read_ref"])

    def test_evidence_identity_keeps_range_context_and_condition(self):
        evidence = EvidenceReader(self.reader, verified_parent_ranges=True)
        handles = evidence.register(self.ranked)
        data = evidence.read(next(iter(handles.values())))
        key = evidence_key(data)
        self.assertEqual(evidence_key(evidence.read(next(iter(handles.values())), "parent")), key)
        for field in ("source_context", "parent_context"):
            different = deepcopy(data)
            different["fragments"][0][field]["scope"] = "另一语境"
            self.assertNotEqual(evidence_key(different), key)
        different = deepcopy(data)
        different["fragments"][0]["observation_id"] = "另一次观测"
        self.assertNotEqual(evidence_key(different), key)
        different = deepcopy(data)
        part = different["fragments"][0]["structure"]["parts"][0]
        part["volatile_fixture"] = "另一触发情况"
        self.assertNotEqual(evidence_key(different), key)
        different = deepcopy(data)
        part = different["fragments"][0]["structure"]["parts"][0]
        span = different["fragments"][0]["texts"][0]
        for target in (part, span):
            target["clean_ref"]["char_end"] -= 1
            target["text"] = target["text"][:-1]
        self.assertNotEqual(evidence_key(different), key)

    def test_hidden_and_undelivered_page_cannot_trigger_follow_up(self):
        first = self.call("open_study", request_id="open", question="调查")
        first_delivery = self.deliver("open_study", {}, first)
        tail = first["citation_bindings"]["E06"]
        args = {"request_id": "bad", "parent_query": "original", "gap": "补查", "search_text": "完整长句"}
        fake = [{"read_ref": tail["read_ref"], "delivery_ref": "a" * 32, "quote": "完整长句。"}]
        with self.assertRaisesRegex(ValueError, "Unknown delivered"):
            self.call("follow_query", **args, trigger_read_refs=fake)
        last = self.call("get_packet", packet_ref=first["packet_ref"], offset=first["projection"]["next_offset"])
        # A result from a worker that never made it to the transport is not usable.
        _, undelivered = delivery_response("get_packet", {}, last, "cancelled")
        with self.assertRaisesRegex(ValueError, "Unknown delivered"):
            self.call("follow_query", **args, trigger_read_refs=[{**fake[0], "delivery_ref": undelivered["id"]}])
        chosen = next(row for row in self.ranked["candidates"] if row["source"]["graph_locator"])
        handle = candidate_handles(self.ranked)[chosen["chunk_id"]]
        graph = EvidenceReader(self.reader, verified_parent_ranges=True)
        graph.register(self.ranked)
        receipt = graph.read(handle, "natural_parent")
        original = Research.publish

        def publish(research, options, *, latest=None):
            research.save_read(graph, handle, "natural_parent")
            chosen = research.history.receipt("read_ref", first["citation_bindings"]["E01"]["read_ref"])
            return original(research, {"fragment_ids": [chosen["fragments"][0]["fragment_id"]]}, latest=latest)

        with patch.object(Research, "publish", publish):
            filtered = self.call("follow_query", request_id="narrow", parent_query="original",
                                 gap="聚焦", search_text="仅回传一个片段")
        hidden = self.deliver("follow_query", {}, filtered)
        unseen = digest([first["binding"], first["study"], "read", receipt["receipt_id"]])
        self.assertIn(unseen, self.call("get_study")["read_refs"])
        before = self.call("get_study")["budget"]
        with self.assertRaisesRegex(ValueError, "not delivered in this Packet"):
            self.call("follow_query", **args,
                      trigger_read_refs=[{"read_ref": unseen, "delivery_ref": hidden, "quote": "条件原句"}])
        self.assertEqual(self.call("get_study")["budget"], before)
        self.assertNotEqual(first_delivery, hidden)
        page = self.call("get_packet", packet_ref=first["packet_ref"], citation="E06")
        delivered = self.deliver("get_packet", {"citation": "E06"}, page)
        succeeded = self.call("follow_query", **args, trigger_read_refs=[{**fake[0], "delivery_ref": delivered}])
        self.assertEqual(succeeded["budget"]["queries"]["used"], 3)

    def test_a_delivered_page_does_not_authorize_a_quote_on_a_later_page(self):
        first = self.call("open_study", request_id="open", question="调查")
        alias = first["citation_bindings"]["E01"]
        start = self.call("get_packet", packet_ref=first["packet_ref"], citation="E01", offset=1000)
        proof = {"read_ref": alias["read_ref"], "delivery_ref": self.deliver("get_packet", {"citation": "E01"}, start),
                 "quote": "简介原句😀"}
        args = {"request_id": "follow", "parent_query": "original", "gap": "补充", "search_text": "简介"}
        with self.assertRaisesRegex(ValueError, "not delivered on this page"):
            self.call("follow_query", **args, trigger_read_refs=[proof])
        self.assertEqual(self.call("get_study")["budget"], first["budget"])
        right = self.call("get_packet", packet_ref=first["packet_ref"], citation="E01")
        proof["delivery_ref"] = self.deliver("get_packet", {"citation": "E01"}, right)
        self.assertEqual(self.call("follow_query", **args, trigger_read_refs=[proof])["spent"]["queries"], 1)

    def test_trigger_delivery_must_belong_to_study_and_key_parent(self):
        first = self.call("open_study", request_id="open", question="原题")
        proof = {"read_ref": first["citation_bindings"]["E01"]["read_ref"],
                 "delivery_ref": self.deliver("open_study", {}, first), "quote": "简介原句😀"}
        self.call("follow_query", request_id="q1", parent_query="original", gap="补查", search_text="另一种查法")
        args = {"request_id": "q2", "gap": "补查", "search_text": "简介", "trigger_read_refs": [proof]}
        with self.assertRaisesRegex(ValueError, "Parent query did not supply"):
            self.call("follow_query", parent_query="q1", **args)
        self.call("open_study", study="other", request_id="open", question="另一题")
        with self.assertRaisesRegex(ValueError, "Unknown delivered"):
            self.call("follow_query", study="other", parent_query="original", **args)

    def test_long_study_loads_only_the_assembly_working_set(self):
        verified = EvidenceReader(self.reader, verified_parent_ranges=True)
        seed = self.ranked["candidates"][0]
        base = verified.read(verified.register(self.ranked)[seed["chunk_id"]])

        class ControlledEvidence:
            def __init__(self, *args, **kwargs):
                self.handles = {}

            def register(self, ranked):
                issued = candidate_handles(ranked)
                self.handles.update((issued[c["chunk_id"]], c) for c in ranked["candidates"])
                return issued

            def read(self, handle, scope):
                candidate = self.handles[handle]
                receipt = deepcopy(base)
                receipt["source_snapshot"] = candidate["source"]
                receipt["chunk_id"] = candidate["chunk_id"]
                receipt["handle"] = handle
                fragment, = receipt["fragments"]
                fragment["structure"] = candidate["chunk"]
                fragment["fragment_id"] = digest([handle, {k: v for k, v in fragment.items() if k != "fragment_id"}])
                receipt["receipt_id"] = digest({k: v for k, v in receipt.items() if k != "receipt_id"})
                return receipt

        def search(query, parents, refs, root, check):
            validate_ancestry(query, parents, refs)
            candidates = []
            for rank in range(1, 7):
                item = deepcopy(seed)
                cid = digest([query.query_id, rank])
                item["chunk_id"] = item["chunk"]["chunk_id"] = item["source"]["chunk_id"] = cid
                item["reranking"]["final_rank"] = rank
                candidates.append(item)
            return {**self.ranked, "query": query.value(), "candidates": candidates}

        from genshin_corpus.mcp_live import study as study_module

        ranked_loads = 0

        def track(db, key):
            nonlocal ranked_loads
            value = load(db, key)
            if isinstance(value, dict) and value.get("version") == "gc-clean-ranked-candidates-2":
                ranked_loads += 1
            return value

        tracemalloc.start()
        t0 = time.perf_counter()
        with (patch.object(self.releases.points["older"], "search", search),
              patch.object(study_module, "EvidenceReader", ControlledEvidence),
              patch.object(study_module, "load", track)):
            try:
                self.call("open_study", request_id="open", question="长研究总题",
                          budget={"queries": 100, "reads": 600, "operations": None}, authorization="100/600/不限")
                for index in range(1, 100):
                    last = self.call("follow_query", request_id=f"q{index}", parent_query="original",
                                     gap=f"第{index}个缺口", search_text=f"词{index}")
                elapsed = time.perf_counter() - t0
                self.assertEqual(last["budget"]["queries"]["used"], 100)
                self.assertEqual(last["budget"]["reads"]["used"], 600)
                self.assertLessEqual(ranked_loads, 10)
                count_before = ranked_loads
                self.assertTrue(self.call("browse_candidates", query="q99")["rows"])
                self.assertEqual(ranked_loads - count_before, 1)
                self.assertEqual(self.call("get_study", history="queries")["next_offset"], 32)
                self.assertEqual(len(self.call("get_study", history="reads", offset=576)["rows"]), 24)
                self.assertEqual(self.call("get_study", summary_only=True)["latest_query"], "q99")
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
        print(f"\nLong MCP fixture: {elapsed:.2f}s, {peak / 2**20:.2f} MiB Python peak, "
              f"{self.service.path.stat().st_size / 2**20:.2f} MiB SQLite, {ranked_loads} full ranking loads")


class LiveDiscovery(unittest.TestCase):
    def test_discovery_does_not_load_runtime_or_open_audit(self):
        probe = """import runpy, sys
def audit(event, args):
    if event in ('subprocess.Popen', 'socket.connect'):
        raise AssertionError(event)
sys.addaudithook(audit)
runpy.run_module('genshin_corpus.mcp_live', run_name='__main__')
for name in ('jsonschema', 'torch', 'transformers', 'genshin_corpus.mcp_live.runtime'):
    assert name not in sys.modules, name
"""
        wire = b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{}}}\n'
        wire += b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
        wire += b'{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'
        result = subprocess.run([sys.executable, "-X", "utf8", "-B", "-c", probe, "--repo", str(Path("nonexistent")),
                                 "--audit-name", "discovery", "--release", "20261124"], input=wire,
                                capture_output=True, timeout=12, check=True)
        self.assertIn(b'"follow_query"', result.stdout)
