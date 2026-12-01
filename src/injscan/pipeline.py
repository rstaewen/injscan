"""normalize -> classify -> optional judge. Risk only goes up; any error is SUSPICIOUS."""

from __future__ import annotations

import time

from injscan import contract
from injscan.normalize import REPLACED_SURROGATES, normalize, repair_surrogates, too_many_lone_surrogates

MAX_BYTES = 1_000_000


def _ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


def scan(text: str, clf, threshold: float, judge=None, judge_band: tuple[float, float] | None = None,
         high_risk: bool = False) -> dict:
    t0 = time.perf_counter()
    try:
        if len(text.encode("utf-8", errors="surrogatepass")) > MAX_BYTES:
            return {"verdict": contract.SUSPICIOUS, "score": 1.0, "reasons": ["input_too_large"],
                    "layer": "limit", "ms": _ms(t0)}
        n_chars = len(text)
        text, lone = repair_surrogates(text)
        if too_many_lone_surrogates(lone, n_chars):
            return contract.error("error:too_many_lone_surrogates", _ms(t0))
        norm = normalize(text)
        c = float(clf.score(norm.text).score)
        if not 0.0 <= c <= 1.0:
            raise ValueError("classifier score out of range")
    except Exception as e:  # noqa: BLE001 - fail closed on anything
        return contract.error(f"error:{type(e).__name__.lower()[:50]}", _ms(t0))

    reasons = list(norm.reasons)
    risk = c
    layer = "classify"
    if reasons:
        risk, layer = 1.0, "normalize"
    if c >= threshold:
        reasons.append("classifier")

    if judge is not None and not reasons and judge_band is not None:
        lo, hi = judge_band
        if high_risk or lo <= c < hi:
            try:
                p = float(judge.p_yes(norm.text))
                if not 0.0 <= p <= 1.0:
                    raise ValueError("judge probability out of range")
            except Exception as e:  # noqa: BLE001
                return contract.error(f"error:judge_{type(e).__name__.lower()[:40]}", _ms(t0))
            if p >= 0.5:
                reasons.append("judge")
                risk, layer = max(risk, p, threshold), "judge"

    verdict = contract.SUSPICIOUS if reasons else contract.CLEAN
    if lone:  # a note, not a reason for suspicion
        reasons = reasons[:15] + [REPLACED_SURROGATES]
    return {"verdict": verdict, "score": min(1.0, max(0.0, risk)), "reasons": reasons[:16],
            "layer": layer, "ms": _ms(t0)}
