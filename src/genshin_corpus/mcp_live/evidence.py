"""Source-based citation identity and proof of a delivered verbatim quotation."""

import re
from uuid import uuid4

from ..evidence_io import digest, require
from ..mcp_offline.study import encode


CITATION_PATTERN = r"(?:E[0-9]{2,4}|S[0-9]{6,16})"
_IDS = rf"{CITATION_PATTERN}(?:\s*[,，、]\s*{CITATION_PATTERN})*"
MARKER = re.compile("|".join(
    rf"{re.escape(left)}\s*(?:{_IDS})\s*{re.escape(right)}"
    for left, right in (("[", "]"), ("［", "］"), ("【", "】"), ("(", ")"), ("（", "）"))
))


def evidence_key(receipt):
    fragment, = receipt["fragments"]
    body = fragment["structure"]
    texts = {digest(row["clean_ref"]): row["text"] for row in fragment["texts"]}
    scope = fragment["scope"]
    context = [fragment["source_context"], fragment["parent_context"]]
    structural_context = None
    if scope == "chunk":
        parts = body["parts"]
    elif scope == "parent" and "structure_text_positions" in fragment:
        parts = [part for unit in body["units"] for part in unit["parts"]]
    elif scope in {"natural_parent", "graph"} and "structure_text_positions" in fragment:
        positions = fragment["structure_text_positions"]
        parts = [{k: fragment["texts"][pos][k] for k in ("clean_ref", "text")} for pos in positions]
        structural_context = body["group"] if scope == "graph" else body
    else:
        # Legacy receipts without verified extent cannot establish equivalence.
        return digest(["gc-unresolved-evidence-1", fragment["fragment_id"]])
    spans = []
    for part in parts:
        ref, text = part["clean_ref"], part["text"]
        require(texts.get(digest(ref)) == text, "Citation source range is unverified")
        source_path = {k: v for k, v in ref.items() if k not in {"char_start", "char_end"}}
        qualifiers = {k: v for k, v in part.items() if k not in {
            "clean_ref", "text", "display_prefix", "admission_reason", "optional_context_deferred"}}
        start, end = ref["char_start"], ref["char_end"]
        if spans and spans[-1][:2] == [source_path, qualifiers] and spans[-1][3] == start:
            spans[-1][3] = end
            spans[-1][4] += text
        else:
            spans.append([source_path, qualifiers, start, end, text])
    if scope == "chunk":
        # The row's part indices refer to this exact Chunk. Container scopes
        # derive their conditions from the full structure, independent of entry.
        for item in fragment["conditions"]:
            part = parts[item["part_index"]]
            require(part.get("condition_status") == item["status"] and part.get("condition_sources") == item["sources"],
                    "Citation condition source differs")
    return digest(["gc-source-evidence-1", fragment["source_item"], fragment["observation_id"],
                   receipt["source_snapshot"].get("raw_observations"), context, structural_context, spans])


def delivery_response(name, args, result, call_id):
    """The returned token refers to one particular response, even for a replay."""
    source = result.get("result", {}) if name == "request_status" else result
    projection = source.get("projection")
    if projection is None or not (source.get("packet_ref") or source.get("read_ref")):
        return result, None
    page_text = projection.get("partial_json_text")
    if page_text is None:
        page_text = encode(projection["body"])
    delivery = {"id": uuid4().hex, "tool": name, "call": call_id, "study": source["study"],
                "offset": projection["offset"], "end": projection["offset"] + len(page_text),
                "projection_sha256": projection["projection_sha256"], "page_sha256": digest(page_text)}
    for key in ("packet_ref", "read_ref"):
        if key in source:
            delivery[key] = source[key]
    if "citation" in args:
        delivery["citation"] = args["citation"]
    if "source_query" in source:
        delivery["query"] = source["source_query"]
    return {**result, "delivery_ref": delivery["id"]}, delivery


def _strings(value, start, *, quotable=False):
    """Yield decoded source strings and their encoded projection positions."""
    if isinstance(value, dict):
        offset = start + 1
        for key, child in value.items():
            offset += len(encode(key)) + 1
            yield from _strings(child, offset, quotable=key in {"text", "retrieval_text", "body_text"})
            offset += len(encode(child)) + 1
    elif isinstance(value, list):
        offset = start + 1
        for child in value:
            yield from _strings(child, offset, quotable=quotable)
            offset += len(encode(child)) + 1
    elif quotable and isinstance(value, str):
        yield value, start + 1


def quote_location(value, receipt, delivery, quote, *, citation=None):
    require(isinstance(quote, str) and quote.strip() and len(quote) <= 500, "Invalid trigger quotation")
    encoded = encode(value)
    start, end = delivery["offset"], delivery["end"]
    require(digest(value) == delivery["projection_sha256"]
            and 0 <= start < end <= len(encoded) and digest(encoded[start:end]) == delivery["page_sha256"],
            "Trigger delivery projection changed")
    body, base = value, 0
    if citation is not None:
        base = 1
        for entry in value:
            if entry["citation_id"] == citation:
                body = entry
                break
            base += len(encode(entry)) + 1
        else:
            raise ValueError("Trigger source was not delivered in this Packet")
    fragment, = receipt["fragments"]
    for text, offset in _strings(body, base):
        match = text.find(quote)
        while match != -1:
            left = offset + len(encode(text[:match])) - 2
            right = left + len(encode(quote)) - 2
            if start <= left < right <= end:
                spans = []
                for span in fragment["texts"]:
                    if quote not in span["text"]:
                        continue
                    ref = span["clean_ref"]
                    for occurrence in re.finditer(re.escape(span["text"]), text):
                        if occurrence.start() <= match and match + len(quote) <= occurrence.end():
                            source_start = ref["char_start"] + match - occurrence.start()
                            spans.append({**ref, "char_start": source_start, "char_end": source_start + len(quote)})
                if spans:
                    return {"projection_start": left, "projection_end": right, "source_ranges": spans[:16],
                            "source_range_matches": len(spans)}
            match = text.find(quote, match + 1)
    raise ValueError("Trigger quotation was not delivered on this page")
