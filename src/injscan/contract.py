"""The one response shape every caller gets. The scanned text is never part of it."""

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
