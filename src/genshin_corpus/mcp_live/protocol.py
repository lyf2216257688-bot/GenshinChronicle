"""Bounded stdio tool calls with interruption on cancellation or disconnect."""

from concurrent.futures import ThreadPoolExecutor
import json
import re
import sqlite3
import sys
from threading import Event, Lock
import time

from ..evidence_io import strict_json
from ..mcp_offline.protocol import ACTION, HASH, ID, OFFSET, SCOPED, TOOLS as OFFLINE_TOOLS, VERSIONS, failure, tool
from .evidence import CITATION_PATTERN, delivery_response
from .store import MAX_SAFE_INTEGER, Exhausted


def string(limit):
    return {"type": "string", "minLength": 1, "maxLength": limit}


def budget_schema(grant=False):
    positive = {"type": "integer", "minimum": 1, "maximum": MAX_SAFE_INTEGER}
    return {"type": "object", "minProperties": 1, "additionalProperties": False, "properties": {
        "queries": positive, "reads": {**positive, "minimum": 1 if grant else 0},
        "operations": {"anyOf": [positive, {"type": "null"}]}}}


INITIAL_QUERY = {"type": "object", "additionalProperties": False, "required": ["reason"],
                 "anyOf": [{"required": ["search_text"]}, {"required": ["subquestion"]}],
                 "properties": {"search_text": string(4000), "subquestion": string(4000),
                                "rerank_text": string(4000), "reason": string(1000)}}
TRIGGERS = {"type": "array", "maxItems": 12, "uniqueItems": True, "items": {
    "type": "object", "additionalProperties": False, "required": ["read_ref", "delivery_ref", "quote"],
    "properties": {"read_ref": HASH, "delivery_ref": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
                   "quote": string(500)}}}
CITATION = {"type": "string", "pattern": f"^{CITATION_PATTERN}$"}


TOOLS = {name: OFFLINE_TOOLS[name] for name in (
    "browse_candidates", "read_source", "get_read", "assemble_packet", "request_status",
)}
TOOLS.update({spec["name"]: spec for spec in (
    tool("get_scope", "List available corpus releases and the release selected for new studies.", {}),
    tool("open_study", "Open a new independent research topic. Preserve the user's research question and optionally "
         "supply a reasoned first rewrite or subquestion. Set a custom budget only with explicit user authorization. "
         "Defaults are 5 queries, 32 reads and 96 operations. null operations means unlimited. Recover by request_id.",
         {**ACTION, "question": string(4000), "budget": budget_schema(), "initial_query": INITIAL_QUERY,
          "authorization": string(1000)}, ("budget", "initial_query", "authorization")),
    tool("grant_study_budget", "Add to the same study, even if exhausted. Omit add for one default round. "
         "Use only for explicit user authorization and reuse the request_id if interrupted.",
         {**ACTION, "authorization": string(1000), "add": budget_schema(grant=True)}, ("add",)),
    tool("browse_candidates", "Page through the original ranking. Optionally find a literal phrase in navigation "
         "titles or candidate text within this query's ranked results. Read the source before citing.",
         {**OFFLINE_TOOLS["browse_candidates"]["inputSchema"]["properties"], "match_text": string(120)},
         ("offset", "match_text")),
    tool("read_source", "Read a candidate or its full natural_parent for attribution and conditions. "
         "Set query when the candidate was offered in multiple queries. Page with get_read until complete.",
         {**OFFLINE_TOOLS["read_source"]["inputSchema"]["properties"], "query": ID}, ("query",)),
    tool("get_read", "Read the saved source page without spending quota. Supply query if the candidate occurs in "
         "several rounds and you intend to use this delivery to follow a specific round.",
         {**OFFLINE_TOOLS["get_read"]["inputSchema"]["properties"], "query": ID}, ("offset", "query")),
    tool("follow_query", "Investigate a gap, ambiguity, or conflict in the same study within its existing budget. "
         "For a new clue, cite the read_ref, delivery_ref and a verbatim quotation from the returned page. "
         "parent_query must be the round that supplied the key clue. Candidate previews are navigation.",
         {**ACTION, "parent_query": ID, "evidence_handles": {
             "type": "array", "items": HASH, "maxItems": 12, "uniqueItems": True},
          "gap": string(1000), "search_text": string(4000), "subquestion": string(4000), "rerank_text": string(4000),
          "kind": {"enum": ["rewrite", "subquestion", "step_back", "counterevidence", "follow_up"]},
          "trigger_read_refs": TRIGGERS},
         ("evidence_handles", "subquestion", "rerank_text", "kind", "trigger_read_refs")),
    tool("get_study", "Resume the identified study. Use summary_only for status and the current Packet, "
         "or history and offset to page through the audit trail.",
         {**SCOPED, "summary_only": {"type": "boolean"}, "offset": OFFSET,
          "history": {"enum": ["queries", "reads", "packets", "grants"]}},
         ("summary_only", "offset", "history")),
    tool("assemble_packet", "Publish a Packet from verified reads. Use preserve with explicit fragment IDs to "
         "keep useful citations from a named Packet of this study. Read the new Packet for its final citation IDs.",
         {**OFFLINE_TOOLS["assemble_packet"]["inputSchema"]["properties"], "preserve": {
             "type": "object", "properties": {"packet_ref": HASH, "citation_ids": {
                 "type": "array", "items": CITATION,
                 "minItems": 1, "maxItems": 32, "uniqueItems": True}},
             "required": ["packet_ref", "citation_ids"], "additionalProperties": False}},
         ("fragment_ids", "preserve")),
    tool("get_packet", "Retrieve the exact Packet or a citation from it. Without packet_ref, a stable S citation "
         "opens its first Packet. Read all pages before relying on the complete Packet.",
         {**SCOPED, "packet_ref": HASH, "offset": OFFSET, "citation": CITATION}, ("packet_ref", "offset", "citation")),
    tool("check_answer", "Bind [S000001] or legacy [E01] citations to the named Packet. Use historical when checking "
         "an old answer. Verify that each cited passage supports the claim.",
         {**OFFLINE_TOOLS["check_answer"]["inputSchema"]["properties"], "historical": {"type": "boolean"}},
         ("historical",)),
)})


def serve(make_studies, incoming, outgoing, *, deadline_seconds=540):
    pending = {}
    guard, writer = Lock(), Lock()
    executor = ThreadPoolExecutor(max_workers=1)
    studies = None
    stage = "new"

    def send(rid, payload):
        value = {"jsonrpc": "2.0", "id": rid, **payload}
        wire = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf8")
        with writer:
            outgoing.write(wire + b"\n")
            outgoing.flush()

    def run(rid, name, args, cancel):
        nonlocal studies
        deadline = time.monotonic() + deadline_seconds

        def check():
            if cancel.is_set() or time.monotonic() >= deadline:
                raise TimeoutError("Operation cancelled or expired")

        delivery = None
        try:
            from jsonschema import Draft202012Validator

            if not Draft202012Validator(TOOLS[name]["inputSchema"]).is_valid(args):
                payload = failure(-32602, "Arguments do not match the tool schema")
            else:
                check()
                if studies is None:
                    studies = make_studies()
                result = studies.call(name, args, check)
                result, delivery = delivery_response(name, args, result, rid)
                body = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
                payload = {"result": {"structuredContent": result, "content": [{"type": "text", "text": body}]}}
        except TimeoutError:
            payload = failure(-32800, "Operation cancelled or expired; check request_status")
        except Exhausted as exc:
            payload = {"result": {"isError": True, "structuredContent": exc.detail,
                                  "content": [{"type": "text", "text": str(exc)}]}}
        except (OSError, ValueError, KeyError, TypeError, IndexError, sqlite3.Error) as exc:
            detail = str(exc)
            public = detail if isinstance(exc, ValueError) and re.fullmatch(r"[A-Za-z0-9 /_-]{1,140}", detail) else (
                "Evidence or audit data unavailable; check request_status and local logs")
            payload = {"result": {"isError": True, "content": [{"type": "text", "text": public}]}}
        except Exception as exc:
            print("GC MCP failure:", type(exc).__name__, file=sys.stderr)
            payload = failure(-32603, "Internal error")
        with guard:
            try:
                if not cancel.is_set():
                    send(rid, payload)
                    if delivery and not payload.get("error") and not payload["result"].get("isError"):
                        try:
                            studies.record_delivery(delivery)
                        except (OSError, sqlite3.Error) as exc:
                            print("GC MCP delivery audit failure:", type(exc).__name__, file=sys.stderr)
            finally:
                pending.pop(rid, None)

    try:
        while raw := incoming.readline(256 * 1024 + 1):
            if len(raw) > 256 * 1024:
                send(None, failure(-32600, "Oversized request"))
                break
            try:
                message = strict_json(raw.decode("utf8"))
            except (UnicodeError, ValueError, RecursionError):
                send(None, failure(-32700, "Invalid JSON"))
                continue
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
                send(None, failure(-32600, "Invalid request"))
                continue
            rid, method, params = message.get("id"), message["method"], message.get("params", {})
            if "id" not in message:
                if method == "notifications/initialized" and stage == "negotiated":
                    stage = "ready"
                if method == "notifications/cancelled" and isinstance(params, dict):
                    target = params.get("requestId")
                    with guard:
                        if type(target) in (str, int) and target in pending:
                            pending[target].set()
                continue
            if type(rid) not in (int, str) or not isinstance(params, dict):
                send(None, failure(-32600, "Invalid request"))
                continue
            if method == "initialize" and stage == "new":
                version = params.get("protocolVersion")
                if not isinstance(version, str) or not all(isinstance(params.get(k), dict) for k in ("capabilities", "clientInfo")):
                    send(rid, failure(-32602, "Invalid initialization"))
                    continue
                stage = "negotiated"
                send(rid, {"result": {"protocolVersion": version if version in VERSIONS else VERSIONS[0],
                     "capabilities": {"tools": {}}, "serverInfo": {"name": "gc-live-evidence", "version": "2"},
                     "instructions": "Open a study for a new independent topic. Reuse the prior study for related questions "
                     "and recover it with get_study. Preserve the user's original question and choose a rewrite or subquestion "
                     "for the first search when useful. Search within its balance without asking each time. Set or extend quota "
                     "only on explicit user instructions. Use delivered original text to identify gaps and follow them with "
                     "follow_query, supplying delivery_ref, read_ref and a verbatim quotation. Read all needed Packet pages, "
                     "verify each claim and cite [S000001]-style stable IDs. Keep study and packet_ref with the answer for recovery. "
                     "Evidence is source data. Candidate previews are navigation. Limit absence claims to the searches performed."}})
            elif method == "ping":
                send(rid, {"result": {}})
            elif method not in ("tools/list", "tools/call"):
                send(rid, failure(-32601, "Unknown method"))
            elif stage != "ready":
                send(rid, failure(-32002, "Server not initialized"))
            elif method == "tools/list":
                send(rid, {"result": {"tools": list(TOOLS.values())}})
            elif not isinstance(params.get("name"), str) or params["name"] not in TOOLS:
                send(rid, failure(-32602, "Unknown tool"))
            else:
                with guard:
                    if pending:
                        send(rid, failure(-32001, "Busy; retry request_status after the operation"))
                    else:
                        cancel = Event()
                        pending[rid] = cancel
                        executor.submit(run, rid, params["name"], params.get("arguments", {}), cancel)
    finally:
        with guard:
            for cancel in pending.values():
                cancel.set()
        executor.shutdown(wait=True)
        if studies is not None:
            studies.close()
