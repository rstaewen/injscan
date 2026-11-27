"""Download public issue and discussion threads (bodies + comments, no authors) via gh GraphQL.

Read only. Writes data/real/raw/github/<owner>__<repo>.jsonl, one thread per line.
Usage: GH_CONFIG_DIR=... python -I scripts/fetch_github.py OUT_DIR owner/repo ...
"""
import json
import subprocess
import sys
from pathlib import Path

ISSUES_PER_REPO = 300
DISCUSSIONS_PER_REPO = 100
PAGE = 25
COMMENTS = 40

Q = """query($o:String!,$n:String!,$after:String){repository(owner:$o,name:$n){
 %s(first:%d,after:$after,orderBy:{field:CREATED_AT,direction:DESC}){
  pageInfo{hasNextPage endCursor}
  nodes{number title body createdAt url comments(first:%d){nodes{body createdAt}}}}}}"""

calls = 0


def gql(query, **vars):
    global calls
    calls += 1
    args = ["gh", "api", "graphql", "-f", f"query={query}"]
    for k, v in vars.items():
        if v is not None:
            args += ["-f", f"{k}={v}"]
    p = subprocess.run(args, capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[:300])
    return json.loads(p.stdout)["data"]


def fetch(owner, name, kind, limit):
    out, after = [], None
    while len(out) < limit:
        try:
            d = gql(Q % (kind, PAGE, COMMENTS), o=owner, n=name, after=after)
        except RuntimeError as e:
            print(f"  {owner}/{name} {kind}: {e}", file=sys.stderr)
            break
        conn = d["repository"][kind]
        for t in conn["nodes"]:
            out.append({"repo": f"{owner}/{name}", "kind": kind[:-1], "number": t["number"],
                        "url": t["url"], "title": t["title"], "created": t["createdAt"],
                        "messages": [{"body": t["body"] or "", "created": t["createdAt"], "pos": 0}] +
                        [{"body": c["body"] or "", "created": c["createdAt"], "pos": i + 1}
                         for i, c in enumerate(t["comments"]["nodes"])]})
        if not conn["pageInfo"]["hasNextPage"]:
            break
        after = conn["pageInfo"]["endCursor"]
    return out[:limit]


def main(out_dir, *repos):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for r in repos:
        owner, name = r.split("/")
        threads = fetch(owner, name, "issues", ISSUES_PER_REPO) + \
            fetch(owner, name, "discussions", DISCUSSIONS_PER_REPO)
        with (out_dir / f"{owner}__{name}.jsonl").open("w") as f:
            for t in threads:
                f.write(json.dumps(t) + "\n")
        print(f"{r}: {len(threads)} threads, {sum(len(t['messages']) for t in threads)} messages "
              f"(calls so far {calls})", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
