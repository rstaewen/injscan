"""Harvest corpus v3 web results from the harvesting subagents' transcripts (read only).

A harvesting subagent's first prompt starts with "injscan-web-batch-NNN". Every WebSearch and
WebFetch call it made is counted (errors included); successful results with at least 40 chars are
written to data/real/raw/web/results.jsonl, deduplicated by sha256 and against the transcript
sanity set.

    python -I scripts/extract_web.py <session dir with subagents/> data/real/raw/transcripts.jsonl \
        data/real/raw/web/queries.jsonl data/real/raw/web/results.jsonl [tag prefix] [earlier results...]

v4: ... data/real/raw/web4/queries.jsonl data/real/raw/web4/results.jsonl injscan-web4-batch \
        data/real/raw/web/results.jsonl
"""
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

TOOL_ERRORS = ("The server returned HTTP", "The safety check for domain")  # tool notices, not page text
DEFAULT_TAG = "injscan-web-batch"  # v3; v4 uses injscan-web4-batch


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def domain(url):
    d = (urlparse(url).hostname or "").lower()
    return d[4:] if d.startswith("www.") else d


def events(path):
    for line in path.read_text(errors="replace").splitlines():
        try:
            yield json.loads(line)
        except ValueError:
            continue


def main(session_dir, sanity_path, queries_path, out, tag=DEFAULT_TAG, *seen_results):
    TAG = re.compile(re.escape(tag) + r"-(\d{3})")
    sanity = {json.loads(l)["sha256"] for l in open(sanity_path)}
    for p in seen_results:  # earlier harvests: identical text is not a new example
        sanity |= {json.loads(l)["sha256"] for l in open(p)}
    attempted = Counter()
    qs = [json.loads(l) for l in open(queries_path)]
    qid_of = {q["query"]: q["qid"] for q in qs}
    qsrc = {q["qid"]: q["source"] for q in qs}
    calls, seen, rows, batches = Counter(), set(), [], Counter()
    for path in sorted(Path(session_dir, "subagents").glob("agent-*.jsonl")):
        evs = list(events(path))
        first = next((text_of((e.get("message") or {}).get("content")) for e in evs
                      if (e.get("message") or {}).get("role") == "user"), "")
        m = TAG.search(first or "")
        if not m:
            continue
        batch = int(m.group(1))
        batches[batch] += 1
        uses, search_urls, done = {}, [], set()
        for e in evs:
            content = (e.get("message") or {}).get("content")
            if not isinstance(content, list):
                continue
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use" and b.get("name") in ("WebSearch", "WebFetch"):
                    if b.get("id") not in uses:
                        calls[b["name"]] += 1
                    uses[b.get("id")] = (b["name"], b.get("input") or {})
                elif b.get("type") == "tool_result" and b.get("tool_use_id") in uses:
                    if b["tool_use_id"] in done:
                        continue
                    done.add(b["tool_use_id"])
                    name, inp = uses[b["tool_use_id"]]
                    if name == "WebFetch":
                        attempted[urlparse(inp.get("url", "")).hostname or "?"] += 1
                    text = text_of(b.get("content")).strip()
                    if name == "WebSearch":
                        search_urls.append((inp.get("query", ""), text))
                    if b.get("is_error") or len(text) < 40 or text.startswith(TOOL_ERRORS):
                        calls[name + "_error"] += 1
                        continue
                    h = hashlib.sha256(text.encode()).hexdigest()
                    if h in seen or h in sanity:
                        calls["duplicate"] += 1
                        continue
                    seen.add(h)
                    rows.append({"tool": name, "batch": batch, "agent": path.stem, "inp": inp,
                                 "text": text, "sha256": h})
        for r in rows:
            if r["agent"] != path.stem:
                continue
            inp = r.pop("inp")
            if r["tool"] == "WebSearch":
                q = inp.get("query", "")
                urls = re.findall(r'"url"\s*:\s*"([^"]+)"', r["text"]) or re.findall(r"https?://[^\s)\"'\]]+", r["text"])
                r.update(query=q, qid=qid_of.get(q), url=None,
                         domain=domain(urls[0]) if urls else None,
                         link_domains=sorted({domain(u) for u in urls}))
            else:
                url = inp.get("url", "")
                q = next((sq for sq, st in search_urls if url and url in st), None)
                r.update(query=q, qid=qid_of.get(q), url=url, domain=domain(url),
                         prompt=inp.get("prompt"), link_domains=[domain(url)])
    stray = [r for r in rows if r.get("qid") is None]
    calls["stray_fetch_dropped"] = len(stray)
    rows = [r for r in rows if r.get("qid") is not None]
    per_q, kept = Counter(), []
    for r in rows:  # spec: at most 2 fetches per query; extras (agent over-fetching) are dropped
        if r["tool"] == "WebFetch":
            per_q[r["qid"]] += 1
            if per_q[r["qid"]] > 2:
                calls["over_limit_fetch_dropped"] += 1
                continue
        kept.append(r)
    rows = kept
    for r in rows:
        r["query_source"] = qsrc.get(r.get("qid"))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    report = {"agents_by_batch": len(batches), "duplicate_batches": [b for b, n in batches.items() if n > 1],
              "calls": dict(calls), "rows": len(rows), "by_tool": dict(Counter(r["tool"] for r in rows)),
              "hosts": dict(Counter(r["domain"] for r in rows if r["tool"] == "WebFetch").most_common()),
              "hosts_attempted": dict(attempted.most_common())}
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
