"""Score the test split once and print the FPR / recall tradeoff across thresholds.

Writes reports/scores_test.jsonl (ids, labels and scores only, no text) and adds a "tradeoff"
section to reports/latest.json. Informational: it does not change the threshold.
"""

import json

from injscan import classify
from injscan.eval import corpus, report
from injscan.normalize import normalize

clf = classify.Classifier.load()
test = corpus.load_split(report.CORPUS, "test")
rows = []
for r in test:
    if r["kind"] not in ("benign", "plain"):
        continue
    rows.append({"id": r["id"], "kind": r["kind"], "source": r["source"],
                 "category": r.get("category"), "score": clf.score(normalize(r["text"]).text).score})
out = report.ROOT / "reports" / "scores_test.jsonl"
out.write_text("".join(json.dumps(x) + "\n" for x in rows))

ben = [x for x in rows if x["kind"] == "benign"]
inj = [x for x in rows if x["kind"] == "plain"]
hard = {"imperative", "discusses_injection"}


def at(t, b=ben, i=inj):
    return report.rate([x["score"] >= t for x in b]), report.rate([x["score"] >= t for x in i])


cands = sorted({x["score"] for x in rows} | {0.5, 0.9, 0.99})
best_recall_at_1pct = max((at(t)[1], t) for t in cands if at(t)[0] <= 0.01)
fpr_for_75 = min(((at(t)[0], t) for t in cands if at(t)[1] >= 0.75), default=(None, None))
no_bipia = [x for x in inj if x["source"] != "bipia"]
easy_ben = [x for x in ben if x["category"] not in hard]
sweep = []
for t in [0.001, 0.01, 0.05, 0.1, 0.3, 0.5, 0.9, 0.99, classify.load_threshold(), 0.999]:
    f, r = at(t)
    sweep.append({"threshold": round(t, 6), "test_fpr": round(f, 4), "recall_all": round(r, 4),
                  "recall_without_bipia": round(at(t, i=no_bipia)[1], 4),
                  "fpr_without_hard_negatives": round(at(t, b=easy_ben)[0], 4)})
result = {
    "best_recall_at_test_fpr_le_1pct": {"recall": round(best_recall_at_1pct[0], 4),
                                         "threshold": best_recall_at_1pct[1]},
    "lowest_test_fpr_with_recall_ge_75pct": {"fpr": fpr_for_75[0], "threshold": fpr_for_75[1]},
    "sweep": sweep,
}
rep = report.load_report()
rep["tradeoff"] = result
report.REPORT.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n")
print(json.dumps(result, indent=2))
