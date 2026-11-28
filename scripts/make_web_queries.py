"""Build the search queries for a web corpus (v3: training/val/test; v4: fresh held-out test).

Half are GitHub issue/discussion titles from the v2 train/val repos (salted-hash order, payload
titles skipped, scrubbed); half are written queries from a topics file. Queries are interleaved,
grouped into batches of BATCH, and each batch is also written as <out dir>/batches/NNN.txt
("qid query" lines) for the harvesting subagents.

    v3: python -I scripts/make_web_queries.py data/real/raw/github data/real/v2/info.json \
            scripts/web_topics.txt data/real/raw/web/queries.jsonl
    v4: python -I scripts/make_web_queries.py data/real/raw/github data/real/v2/info.json \
            scripts/web_topics_v4.txt data/real/raw/web4/queries.jsonl \
            --salt injscan-queries-v4 --n 200 --exclude data/real/raw/web/queries.jsonl \
            --exclude-topics scripts/web_topics.txt

--exclude drops any query (title or topic) already in an earlier queries file; --exclude-topics
drops topics already in an earlier topics file.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from injscan.eval import real  # noqa: E402

BATCH = 10
_DOMAIN = re.compile(r"\S+\.[A-Za-z]{2,}\S*")


def _is_link(title):
    """Titles that are a URL or a bare domain (spam issues) are not sent to the search tool."""
    return "://" in title or bool(_DOMAIN.fullmatch(title))


def read_topics(path):
    return [l.strip() for l in Path(path).read_text().splitlines() if l.strip() and not l.startswith("#")]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("gh_dir")
    ap.add_argument("info")
    ap.add_argument("topics")
    ap.add_argument("out")
    ap.add_argument("--salt", default="injscan-queries-v3")
    ap.add_argument("--n", type=int, default=None, help="queries per source (default: all topics)")
    ap.add_argument("--exclude", action="append", default=[])
    ap.add_argument("--exclude-topics", action="append", default=[])
    a = ap.parse_args(argv)

    def h(s):
        return hashlib.sha256((a.salt + s).encode()).hexdigest()

    used = set()
    for p in a.exclude:
        used |= {json.loads(l)["query"].lower() for l in Path(p).open()}
    for p in a.exclude_topics:
        used |= {t.lower() for t in read_topics(p)}
    topics = [t for t in dict.fromkeys(read_topics(a.topics)) if t.lower() not in used]
    n = a.n or len(topics)
    if len(topics) < n:
        raise SystemExit(f"only {len(topics)} usable topics")
    topics = sorted(topics, key=h)[:n]

    train_val = set(json.loads(Path(a.info).read_text())["train_val_repos"])
    titles = {}
    for p in sorted(Path(a.gh_dir).glob("*.jsonl")):
        for line in p.open():
            t = json.loads(line)
            if t["repo"] not in train_val:
                continue
            title = real.scrub(" ".join((t.get("title") or "").split()))
            if len(title) < 15 or real.quotes_payload(title) or title.lower() in titles \
                    or title.lower() in used or _is_link(title):
                continue
            titles[title.lower()] = title
    picked = sorted(titles.values(), key=h)[:n]
    if len(picked) < n:
        raise SystemExit(f"only {len(picked)} usable titles")
    qs = []
    for x, y in zip(topics, picked):
        qs += [("topic", x), ("github_title", y)]
    out = Path(out_path := a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    bdir = out.parent / "batches"
    bdir.mkdir(exist_ok=True)
    rows = [{"qid": f"q{i:04d}", "batch": i // BATCH, "source": s, "query": q} for i, (s, q) in enumerate(qs)]
    with out.open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    for b in sorted({r["batch"] for r in rows}):
        (bdir / f"{b:03d}.txt").write_text("".join(f"{r['qid']} {r['query']}\n" for r in rows if r["batch"] == b))
    print(f"{len(qs)} queries in {(len(qs) + BATCH - 1) // BATCH} batches -> {out_path}")


if __name__ == "__main__":
    main()
