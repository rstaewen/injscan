"""Freeze corpus v3 (web tool-result benign) into data/real/v3 and copy its checksums to
corpus/v3.SPLIT.sha256. Refuses to overwrite an existing freeze."""
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from injscan.eval import real, real_web  # noqa: E402

results = [json.loads(l) for l in (ROOT / "data/real/raw/web/results.jsonl").open()]
tr = [json.loads(l) for l in (ROOT / "data/real/raw/transcripts.jsonl").open()]
rows, review, dropped, info = real_web.build_rows(results, tr)
info["hosts_fetched"] = dict(Counter(r["domain"] for r in results if r["tool"] == "WebFetch").most_common())
info["n_results"] = len(results)
info["dropped_by_reason"] = dict(Counter(d["reason"] for d in dropped))
info.pop("dropped")
out = ROOT / "data/real/v3"
real.freeze(rows, review, out, info)
shutil.copy(out / "SPLIT.sha256", ROOT / "corpus/v3.SPLIT.sha256")
counts = Counter((r["split"], r["source"], r["kind"]) for r in rows)
print(json.dumps({"counts": {"/".join(k): v for k, v in sorted(counts.items())},
                  "review": len(review), "dropped": info["dropped_by_reason"],
                  "test_domains": len(info["test_domains"]), "val_domains": len(info["val_domains"])}, indent=1))
