"""Copy WebFetch/WebSearch tool-result text out of Claude Code transcripts (read only).

Writes data/real/raw/transcripts.jsonl (gitignored). Slack and every other tool are skipped.
Usage: python -I scripts/extract_transcripts.py ~/.claude/projects data/real/raw/transcripts.jsonl
"""
import hashlib
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

TOOLS = {"WebFetch", "WebSearch"}


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def main(root, out):
    root, out = Path(root).expanduser(), Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    seen, n = set(), 0
    with out.open("w") as f:
        for path in sorted(root.rglob("*.jsonl")):
            uses = {}
            try:
                lines = path.read_text(errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                msg = ev.get("message") or {}
                content = msg.get("content")
                if not isinstance(content, list):
                    continue
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use" and b.get("name") in TOOLS:
                        uses[b.get("id")] = (b["name"], b.get("input") or {})
                    elif b.get("type") == "tool_result" and b.get("tool_use_id") in uses:
                        name, inp = uses[b["tool_use_id"]]
                        if b.get("is_error"):
                            continue
                        text = text_of(b.get("content")).strip()
                        if len(text) < 40:
                            continue
                        h = hashlib.sha256(text.encode()).hexdigest()
                        if h in seen:
                            continue
                        seen.add(h)
                        url = inp.get("url", "")
                        f.write(json.dumps({
                            "tool": name, "ts": ev.get("timestamp"),
                            "domain": (urlparse(url).netloc.lower() if url else "search"),
                            "query": inp.get("query"), "url": url, "text": text,
                            "transcript": path.parent.name, "sha256": h}) + "\n")
                        n += 1
    print(f"wrote {n} unique results to {out}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
