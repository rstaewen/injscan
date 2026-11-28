"""Freeze corpus v4 (fresh held-out web test set) into data/real/v4 and copy its checksums to
corpus/v4.SPLIT.sha256. Domains used in v3b train or val are held out of it. Refuses to overwrite.

    python -I scripts/build_v4.py
"""
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from injscan.eval import real, real_web  # noqa: E402


def load(p):
    return [json.loads(l) for l in (ROOT / p).open()]


v3b = ROOT / "data/real/v3b"
seen = {r["domain"] for sp in ("train", "val") for r in real.load(v3b, sp) if r["source"] == "web"}
earlier_test = set(json.loads((v3b / "info.json").read_text())["test_domains"])
results = load("data/real/raw/web4/results.jsonl")
rows, review, dropped, info = real_web.build_heldout_test(results, load("data/real/raw/transcripts.jsonl"),
                                                          seen, earlier_test)
harvest = json.loads((ROOT / "data/real/raw/web4/harvest_report.json").read_text())
info.update(n_results=len(results), dropped_by_reason=dict(Counter(d["reason"] for d in dropped)),
            hosts_attempted=harvest["hosts_attempted"], calls=harvest["calls"])
out = ROOT / "data/real/v4"
real.freeze(rows, review, out, info)
shutil.copy(out / "SPLIT.sha256", ROOT / "corpus/v4.SPLIT.sha256")
web = [r for r in rows if r["source"] == "web"]
print(json.dumps({"counts": dict(Counter(f"{r['source']}/{r['kind']}" for r in rows)),
                  "by_query_source": dict(Counter(f"{r['kind']}/{r['query_source']}" for r in web)),
                  "in_earlier_test": sum(r["in_earlier_test"] for r in web),
                  "links_seen_domain": sum(r["links_seen_domain"] for r in web),
                  "review": len(review), "dropped": info["dropped_by_reason"],
                  "test_domains": len(info["test_domains"])}, indent=1))
