"""AI response contract: JSON schema and local validation (no Qt).

Coordinates are never repaired.  A box that breaks the rules keeps its text but
loses its location, and the reason is shown next to the finding.
"""
import json
import math
from dataclasses import dataclass, field

SCHEMA_VERSION = "1.0"
MAX_FINDINGS = 100


def _nullable(schema):
    return {"anyOf": [schema, {"type": "null"}]}


# Ranges are checked in parse_response(), not declared here, so the contract does
# not depend on which JSON-schema keywords a provider supports.
RESPONSE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["schema_version", "request_id", "series_id", "review_scope",
                 "report_draft", "limitations", "findings"],
    "properties": {
        "schema_version": {"type": "string", "enum": [SCHEMA_VERSION]},
        "request_id": {"type": "string"},
        "series_id": {"type": "string"},
        "review_scope": {"type": "string", "enum": ["selected", "sampled", "full"]},
        "report_draft": {"type": "string"},
        "limitations": {"type": "array", "items": {"type": "string"}},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "label", "priority", "frame_1based",
                             "frame_range_1based", "bbox_xywh"],
                "properties": {
                    "id": {"type": "string"},
                    "label": {"type": "string"},
                    "priority": {"type": "integer"},
                    "frame_1based": _nullable({"type": "integer"}),
                    "frame_range_1based": _nullable(
                        {"type": "array", "items": {"type": "integer"}}),
                    "bbox_xywh": _nullable(
                        {"type": "array", "items": {"type": "number"}}),
                },
            },
        },
    },
}


class SchemaError(ValueError):
    """The response as a whole cannot be used."""


@dataclass
class Finding:
    id: str
    label: str
    priority: int = None          # 1-4 review order, not a probability
    frame: int = None             # 1-based, in the transmitted stack
    frame_range: tuple = None
    bbox: tuple = None            # (x, y, w, h) pixel edges of the sent image
    errors: list = field(default_factory=list)


@dataclass
class AiResponse:
    request_id: str
    review_scope: str
    report_draft: str
    limitations: list
    findings: list


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v):
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v))


def _parse_finding(raw, pos, seen, n_frames, width, height):
    if not isinstance(raw, dict):
        raise SchemaError(f"findings[{pos}] is not an object")
    errors = []

    fid = raw.get("id")
    if not isinstance(fid, str) or not fid.strip():
        errors.append("missing id")
        fid = f"#{pos + 1}"
    base, k = fid, 2
    while fid in seen:
        fid = f"{base}-{k}"
        k += 1
    if fid != base:
        errors.append(f"duplicate id {base}")
    seen.add(fid)

    label = raw.get("label")
    if not isinstance(label, str) or not label.strip():
        errors.append("missing label")
        label = "?"
    f = Finding(fid, label.strip(), errors=errors)

    prio = raw.get("priority")
    if _is_int(prio) and 1 <= prio <= 4:
        f.priority = prio
    else:
        errors.append(f"priority {prio!r} is not 1-4")

    frame = raw.get("frame_1based")
    if frame is not None:
        if _is_int(frame) and 1 <= frame <= n_frames:
            f.frame = frame
        else:
            errors.append(f"frame {frame!r} is outside 1-{n_frames}")

    rng = raw.get("frame_range_1based")
    if rng is not None:
        if (isinstance(rng, list) and len(rng) == 2 and all(map(_is_int, rng))
                and 1 <= rng[0] <= rng[1] <= n_frames
                and (f.frame is None or rng[0] <= f.frame <= rng[1])):
            f.frame_range = tuple(rng)
        else:
            errors.append(f"frame range {rng!r} is invalid")

    box = raw.get("bbox_xywh")
    if box is not None:
        ok = isinstance(box, list) and len(box) == 4 and all(map(_is_num, box))
        if ok:
            x, y, w, h = box
            ok = (x >= 0 and y >= 0 and w > 0 and h > 0
                  and x + w <= width and y + h <= height)
        if not ok:
            errors.append(f"box {box!r} does not fit {width}x{height}")
        elif f.frame is None:
            errors.append("box without a valid frame")
        else:
            f.bbox = tuple(box)
    return f


def parse_response(text, request_id, series_id, n_frames, width, height):
    """JSON text -> AiResponse.  Raises SchemaError when it is unusable or
    belongs to another request."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise SchemaError(f"not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise SchemaError("top level is not an object")
    missing = [k for k in RESPONSE_SCHEMA["required"] if k not in data]
    if missing:
        raise SchemaError("missing " + ", ".join(missing))
    for key, want in (("schema_version", SCHEMA_VERSION),
                      ("request_id", request_id), ("series_id", series_id)):
        if data[key] != want:
            raise SchemaError(f"{key} is {data[key]!r}, expected {want!r}")
    scopes = RESPONSE_SCHEMA["properties"]["review_scope"]["enum"]
    if data["review_scope"] not in scopes:
        raise SchemaError(f"review_scope is {data['review_scope']!r}")
    if not isinstance(data["report_draft"], str):
        raise SchemaError("report_draft is not text")
    limits = data["limitations"]
    if not isinstance(limits, list) or not all(isinstance(s, str) for s in limits):
        raise SchemaError("limitations is not a list of text")
    raw = data["findings"]
    if not isinstance(raw, list) or len(raw) > MAX_FINDINGS:
        raise SchemaError(f"findings is not a list of at most {MAX_FINDINGS}")

    seen = set()
    findings = [_parse_finding(r, i, seen, n_frames, width, height)
                for i, r in enumerate(raw)]
    return AiResponse(request_id, data["review_scope"],
                      data["report_draft"].strip(), limits, findings)
