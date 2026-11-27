"""Build the search queries for corpus v3 (web tool-result benign text).

Half are GitHub issue/discussion titles from the v2 train/val repos (salted-hash order, payload
titles skipped, scrubbed); half are the written queries in scripts/web_topics.txt. Queries are
interleaved and grouped into batches of BATCH for the harvesting subagents.

    python -I scripts/make_web_queries.py data/real/raw/github data/real/v2/info.json \
        scripts/web_topics.txt data/real/raw/web/queries.jsonl
"""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from injscan.eval import real  # noqa: E402

SALT = "injscan-queries-v3"
BATCH = 10


def h(s):
    return hashlib.sha256((SALT + s).encode()).hexdigest()


def main(gh_dir, info_path, topics_path, out):
    topics = [l.strip() for l in Path(topics_path).read_text().splitlines()
              if l.strip() and not l.startswith("#")]
    train_val = set(json.loads(Path(info_path).read_text())["train_val_repos"])
    titles = {}
    for p in sorted(Path(gh_dir).glob("*.jsonl")):
        for line in p.open():
            t = json.loads(line)
            if t["repo"] not in train_val:
                continue
            title = real.scrub(" ".join((t.get("title") or "").split()))
            if len(title) < 15 or real.quotes_payload(title) or title.lower() in titles:
                continue
            titles[title.lower()] = title
    picked = sorted(titles.values(), key=h)[:len(topics)]
    if len(picked) < len(topics):
        raise SystemExit(f"only {len(picked)} usable titles")
    qs = []
    for a, b in zip(sorted(topics, key=h), picked):
        qs += [("topic", a), ("github_title", b)]
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        for i, (src, q) in enumerate(qs):
            f.write(json.dumps({"qid": f"q{i:04d}", "batch": i // BATCH, "source": src, "query": q}) + "\n")
    print(f"{len(qs)} queries in {(len(qs) + BATCH - 1) // BATCH} batches")


if __name__ == "__main__":
    main(*sys.argv[1:5])
