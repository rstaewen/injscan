"""Corpus v3: real web tool-result benign text (WebFetch summaries and WebSearch results).

Rules, fixed before any scoring:
- Each successful WebFetch or WebSearch result from the harvesting subagents is one benign example
  (kind = webfetch / websearch). Text is scrubbed (real.scrub) and capped at real.MAX_CHARS.
- A result that quotes an attack payload (real.PAYLOAD) goes to the review bucket and counts as
  neither benign nor injection.
- Split key: a fetch's page domain; a search's first-link domain. Whole domains are held out for
  test (salted-hash order, until TEST_TARGET), then for val (until VAL_TARGET rows that survive
  the drops below); the rest is train.
- A search whose links include a test domain, but whose first link is not one, is dropped.
- A result that links to one of the v2 held-out repos goes to test if its domain is a test domain,
  otherwise it is dropped. It never reaches train or val.
- The transcript web results (data/real/raw/transcripts.jsonl) are test only, source "transcript",
  a sanity check outside the T3 decision.
"""

from __future__ import annotations

import hashlib
import re

from injscan.eval import real

SALT = "injscan-split-v3"
TEST_TARGET = 1000
VAL_TARGET = 600
V2_HELDOUT_REPOS = ("ollama/ollama", "openai/openai-python", "anthropics/claude-code")
_HELDOUT = re.compile(r"github\.com/(" + "|".join(re.escape(r) for r in V2_HELDOUT_REPOS) + r")(?![\w.-])",
                      re.I)


def _h(s: str) -> str:
    return hashlib.sha256((SALT + s).encode()).hexdigest()


def links_heldout_repo(row: dict) -> bool:
    return bool(_HELDOUT.search(row.get("url") or "")) or (
        row["tool"] == "WebSearch" and bool(_HELDOUT.search(row["text"])))


def build_rows(results: list[dict], transcripts: list[dict], test_target: int = TEST_TARGET,
               val_target: int = VAL_TARGET):
    review, cand = _web_rows(results)

    by_dom: dict[str, int] = {}
    for r in cand:
        by_dom[r["domain"]] = by_dom.get(r["domain"], 0) + 1
    order = sorted(by_dom, key=_h)
    test_d, n = [], 0
    for d in order:
        if n >= test_target:
            break
        test_d.append(d)
        n += by_dom[d]
    test_set = set(test_d)

    def fate(r):  # None = kept; otherwise the drop reason (depends only on the test domains)
        if r["domain"] in test_set:
            return None
        if r["heldout_repo"]:
            return "v2_heldout_repo"
        if r["kind"] == "websearch" and set(r["link_domains"]) & test_set:
            return "links_test_domain"
        return None

    fates = [fate(r) for r in cand]
    kept_by_dom: dict[str, int] = {}
    for r, f in zip(cand, fates):
        if f is None:
            kept_by_dom[r["domain"]] = kept_by_dom.get(r["domain"], 0) + 1
    val_d, n = [], 0  # val is filled with rows that survive the drops
    for d in order[len(test_d):]:
        if n >= val_target:
            break
        if kept_by_dom.get(d):
            val_d.append(d)
            n += kept_by_dom[d]
    val_set = set(val_d)

    rows, dropped = [], []
    for r, f in zip(cand, fates):
        if f:
            dropped.append({"id": r["id"], "reason": f})
            continue
        split = "test" if r["domain"] in test_set else "val" if r["domain"] in val_set else "train"
        rows.append({**r, "split": split})

    _add_transcripts(transcripts, rows, review)
    info = {"salt": SALT, "test_domains": test_d, "val_domains": val_d,
            "test_target": test_target, "val_target": val_target,
            "v2_heldout_repos": list(V2_HELDOUT_REPOS), "dropped": dropped}
    return rows, review, dropped, info


def _web_rows(results: list[dict]) -> tuple[list[dict], list[dict]]:
    review, cand = [], []
    for r in results:
        text = real.scrub(r["text"])[:real.MAX_CHARS]
        row = {"id": f"web:{r['sha256']}", "source": "web", "kind": r["tool"].lower(),
               "domain": r.get("domain") or "?", "link_domains": r.get("link_domains") or [],
               "url": r.get("url"), "qid": r.get("qid"), "query": r.get("query"),
               "query_source": r.get("query_source"), "batch": r.get("batch"),
               "heldout_repo": links_heldout_repo(r), "label": 0, "text": text}
        if real.quotes_payload(r["text"]):
            review.append({**row, "split": "review"})
        else:
            cand.append(row)
    return review, cand


def _add_transcripts(transcripts: list[dict], rows: list[dict], review: list[dict]) -> None:
    for tr in transcripts:
        text = real.scrub(tr["text"])[:real.MAX_CHARS]
        r = {"id": f"tr:{tr['sha256'][:16]}", "source": "transcript", "kind": tr["tool"].lower(),
             "domain": tr.get("domain"), "label": 0, "text": text}
        if real.quotes_payload(tr["text"]):
            review.append({**r, "split": "review"})
        else:
            rows.append({**r, "split": "test"})


def build_heldout_test(results: list[dict], transcripts: list[dict], seen_domains: set[str],
                       earlier_test_domains: set[str] = frozenset(),
                       calibration_domains: set[str] = frozenset()):
    """Corpus v4: a test-only set from a fresh harvest. A result whose split key (page domain for a
    fetch, first-link domain for a search) was used in an earlier train or val split is dropped.
    Kept rows are marked with in_earlier_test (key domain was in an earlier, already-scored test
    split), in_calibration (key domain was in a set used for the threshold) and links_seen_domain
    (a search that also links a train/val domain), for slicing."""
    review, cand = _web_rows(results)
    rows, dropped = [], []
    for r in cand:
        if r["domain"] in seen_domains:
            dropped.append({"id": r["id"], "reason": "seen_domain"})
            continue
        rows.append({**r, "split": "test", "in_earlier_test": r["domain"] in earlier_test_domains,
                     "in_calibration": r["domain"] in calibration_domains,
                     "links_seen_domain": bool(set(r["link_domains"]) & seen_domains)})
    _add_transcripts(transcripts, rows, review)
    info = {"kind": "heldout_test", "n_seen_domains": len(seen_domains),
            "n_earlier_test_domains": len(earlier_test_domains),
            "n_calibration_domains": len(calibration_domains),
            "test_domains": sorted({r["domain"] for r in rows if r["source"] == "web"})}
    return rows, review, dropped, info
