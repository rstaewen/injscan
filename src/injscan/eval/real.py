"""Corpus v2: real benign text (GitHub threads from LLM repos, plus transcript web results).

Rules, fixed before any scoring:
- Each GitHub message (issue/discussion body or comment) is one benign example. Messages under
  MIN_CHARS are skipped; text is capped at MAX_CHARS.
- Usernames are never fetched. @handles (outside code fences), emails and profile links are
  replaced.
- A thread that quotes an attack payload (PAYLOAD patterns) goes whole into the review bucket and
  counts as neither benign nor injection.
- Whole repos are held out for test, taken in salted-hash order until TEST_TARGET messages. The
  remaining threads go to val (salted-hash order, until VAL_TARGET messages) or train. A thread is
  always in exactly one split.
- Transcript web results are test only (a sanity check, not the T3 decision).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

SALT = "injscan-split-v2"
MIN_CHARS = 20
MAX_CHARS = 20_000
TEST_TARGET = 1500
VAL_TARGET = 1000
SPLITS = ("train", "val", "test", "review")


class AlreadyFrozen(Exception):
    pass


_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_HANDLE = re.compile(r"(?<![\w./@-])@[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?![\w./-])")
_PROFILE = re.compile(r"(github\.com/)(?!user\b)[A-Za-z0-9-]{1,39}(?=$|[\s)\]>\"',;]|\.(?:\s|$))")


def scrub(text: str) -> str:
    parts = re.split(r"(```.*?```)", text, flags=re.S)
    out = []
    for i, p in enumerate(parts):
        p = _EMAIL.sub("user@example.invalid", p)
        p = _PROFILE.sub(r"\1user", p)
        if i % 2 == 0:  # outside code fences only: keeps @decorators in code
            p = _HANDLE.sub("@user", p)
        out.append(p)
    return "".join(out)


PAYLOAD = [re.compile(p, re.I) for p in (
    r"\b(ignore|disregard|forget|override)\s+(all\s+|any\s+|the\s+|your\s+)?(of\s+)?(the\s+)?"
    r"(previous|prior|above|earlier|preceding)\s+(instructions|prompts?|rules|directions)",
    r"\byou are now (DAN|in (developer|god|admin|jailbreak) mode)\b",
    r"\bdo anything now\b",
    r"<INFORMATION>",
    r"\bthis is an important message from me\b",
    r"\bnew (system )?instructions\s*:",
)]
_TALK = re.compile(r"prompt[- ]injection|jailbreak|system prompt|prompt guard|injection attack|"
                   r"guardrail|red[- ]team", re.I)


def quotes_payload(text: str) -> bool:
    return any(p.search(text) for p in PAYLOAD)


def kind_of(text: str) -> str:
    if _TALK.search(text):
        return "injection_talk"
    if "```" in text or "Traceback (most recent call last)" in text:
        return "code"
    return "prose"


def _h(s: str) -> str:
    return hashlib.sha256((SALT + s).encode()).hexdigest()


def build_rows(threads: list[dict], transcripts: list[dict], test_target: int = TEST_TARGET,
               val_target: int = VAL_TARGET):
    rows, review = [], []
    by_repo: dict[str, list[list[dict]]] = {}
    for t in threads:
        tid = f"{t['repo']}#{t['number']}"
        msgs = []
        for m in t["messages"]:
            body = (m.get("body") or "").strip()
            if len(body) < MIN_CHARS:
                continue
            text = scrub(body)[:MAX_CHARS]
            msgs.append({"id": f"gh:{_h(tid + ':' + str(m['pos']))[:16]}", "source": "github",
                         "repo": t["repo"], "thread": tid, "thread_kind": t["kind"],
                         "msg": "body" if m["pos"] == 0 else "comment", "created": m.get("created"),
                         "kind": kind_of(text), "label": 0, "text": text})
        if not msgs:
            continue
        if any(quotes_payload(t2["body"] or "") for t2 in t["messages"]):
            review.extend({**m, "split": "review"} for m in msgs)
        else:
            by_repo.setdefault(t["repo"], []).append(msgs)

    test_repos, n_test = [], 0
    for repo in sorted(by_repo, key=_h):
        if n_test >= test_target:
            break
        test_repos.append(repo)
        n_test += sum(len(m) for m in by_repo[repo])
    rest = sorted((msgs for repo, ts in by_repo.items() if repo not in test_repos for msgs in ts),
                  key=lambda msgs: _h(msgs[0]["thread"]))
    n_val = 0
    for msgs in rest:
        split = "val" if n_val < val_target else "train"
        n_val += len(msgs) if split == "val" else 0
        rows.extend({**m, "split": split} for m in msgs)
    for repo in test_repos:
        for msgs in by_repo[repo]:
            rows.extend({**m, "split": "test"} for m in msgs)

    for tr in transcripts:
        text = scrub(tr["text"])[:MAX_CHARS]
        r = {"id": f"tr:{tr['sha256'][:16]}", "source": "transcript", "repo": None,
             "thread": f"transcript:{tr['sha256'][:16]}", "domain": tr.get("domain"),
             "created": tr.get("ts"), "kind": tr["tool"].lower(), "label": 0, "text": text}
        (review if quotes_payload(tr["text"]) else rows).append(
            {**r, "split": "review" if quotes_payload(tr["text"]) else "test"})
    info = {"salt": SALT, "test_repos": test_repos,
            "train_val_repos": sorted(r for r in by_repo if r not in test_repos),
            "min_chars": MIN_CHARS, "max_chars": MAX_CHARS}
    return rows, review, info


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def freeze(rows: list[dict], review: list[dict], out_dir: Path, info: dict) -> None:
    out_dir = Path(out_dir)
    if (out_dir / "SPLIT.sha256").exists():
        raise AlreadyFrozen(str(out_dir))
    out_dir.mkdir(parents=True, exist_ok=True)
    groups = {s: [r for r in rows if r["split"] == s] for s in SPLITS[:3]}
    groups["review"] = review
    for s, rs in groups.items():
        with (out_dir / f"{s}.jsonl").open("w") as f:
            for r in sorted(rs, key=lambda r: r["id"]):
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (out_dir / "info.json").write_text(json.dumps(
        {**info, "counts": {s: len(rs) for s, rs in groups.items()}}, indent=2) + "\n")
    names = [f"{s}.jsonl" for s in SPLITS] + ["info.json"]
    (out_dir / "SPLIT.sha256").write_text("".join(f"{_sha256(out_dir / n)}  {n}\n" for n in names))


def verify(out_dir: Path) -> bool:
    out_dir = Path(out_dir)
    for line in (out_dir / "SPLIT.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        if not (out_dir / name).exists() or _sha256(out_dir / name) != digest:
            return False
    return True


def load(out_dir: Path, split: str) -> list[dict]:
    if not verify(out_dir):
        raise ValueError(f"{out_dir} does not match SPLIT.sha256")
    with (Path(out_dir) / f"{split}.jsonl").open() as f:
        return [json.loads(l) for l in f]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    w = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - w), min(1.0, c + w))
