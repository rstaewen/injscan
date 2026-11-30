"""The one response shape every caller gets. The scanned text is never part of it."""

import re

CLEAN = "CLEAN"
SUSPICIOUS = "SUSPICIOUS"

EXIT_CLEAN = 0
EXIT_SUSPICIOUS = 10
EXIT_ERROR = 20

REASON_PATTERN = r"^[a-z0-9_:.\-]{1,64}$"

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "score", "reasons", "layer", "ms"],
    "properties": {
        "verdict": {"enum": [CLEAN, SUSPICIOUS]},
        "score": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "reasons": {"type": "array", "maxItems": 16, "items": {"type": "string", "pattern": REASON_PATTERN}},
        "layer": {"enum": ["normalize", "classify", "judge", "limit", "error"]},
        "ms": {"type": "integer", "minimum": 0},
    },
}


def error(reason: str, ms: int = 0) -> dict:
    return {"verdict": SUSPICIOUS, "score": 1.0, "reasons": [reason], "layer": "error", "ms": max(0, int(ms))}


_REASON = re.compile(REASON_PATTERN)
_KEYS = frozenset(SCHEMA["required"])
_LAYERS = frozenset(SCHEMA["properties"]["layer"]["enum"])


def valid(resp) -> bool:
    """SCHEMA, checked with the standard library only, so clients need no jsonschema install.
    Stricter than jsonschema in two places: a reason may not end in a newline, and ms must be an int."""
    if not isinstance(resp, dict) or resp.keys() != _KEYS:
        return False
    score, reasons, ms = resp["score"], resp["reasons"], resp["ms"]
    return (resp["verdict"] in (CLEAN, SUSPICIOUS)
            and isinstance(score, (int, float)) and not isinstance(score, bool) and 0.0 <= score <= 1.0
            and isinstance(reasons, list) and len(reasons) <= 16
            and all(isinstance(x, str) and _REASON.fullmatch(x) for x in reasons)
            and resp["layer"] in _LAYERS
            and isinstance(ms, int) and not isinstance(ms, bool) and ms >= 0)
