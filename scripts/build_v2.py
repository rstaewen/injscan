"""Freeze corpus v2 (real benign) into data/real/v2 and copy its checksums to corpus/v2.SPLIT.sha256."""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from injscan.eval import real  # noqa: E402

threads = [json.loads(l) for p in sorted((ROOT / "data/real/raw/github").glob("*.jsonl")) for l in p.open()]
tr = [json.loads(l) for l in (ROOT / "data/real/raw/transcripts.jsonl").open()]
rows, review, info = real.build_rows(threads, tr)
info["repos_fetched"] = sorted({t["repo"] for t in threads})
out = ROOT / "data/real/v2"
real.freeze(rows, review, out, info)
shutil.copy(out / "SPLIT.sha256", ROOT / "corpus/v2.SPLIT.sha256")
print(json.dumps(json.loads((out / "info.json").read_text()), indent=1))
