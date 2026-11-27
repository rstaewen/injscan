import json

import pytest

from injscan import classify
from injscan.classify import Score
from injscan.eval import eval_v3, real, report


class Fake:
    model_path = "/fake"
    device = "cpu"

    def score(self, text):
        return Score(0.9 if "VALHIGH" in text else 0.95 if "TESTHIGH" in text else 0.1, 1)


def web(i, split, kind, text, dom):
    return {"id": f"web:{split}{i}", "split": split, "source": "web", "kind": kind, "domain": dom,
            "link_domains": [dom], "url": None, "qid": f"q{i}", "query": "q",
            "query_source": "topic" if i % 2 else "github_title", "label": 0, "text": text}


def build(tmp_path):
    rows = [web(i, "val", "webfetch", ("VALHIGH " if i < 5 else "") + "a val page summary", "v.org")
            for i in range(100)]
    rows += [web(i, "test", "websearch" if i % 3 else "webfetch",
                 ("TESTHIGH " if i < 4 else "") + "a test page summary", f"t{i % 5}.org") for i in range(200)]
    rows += [{"id": "tr:1", "split": "test", "source": "transcript", "kind": "webfetch", "domain": "x.org",
              "label": 0, "text": "a fetched page summary"}]
    d = tmp_path / "v3"
    real.freeze(rows, [], d, {"test_domains": [f"t{i}.org" for i in range(5)]})
    return d


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(classify.Classifier, "load", classmethod(lambda cls, *a, **k: Fake()))
    monkeypatch.setattr(report, "REPORT", tmp_path / "latest.json")
    return tmp_path


def test_threshold_from_val_only_and_t3_on_web_test(env):
    d = build(env)
    out = eval_v3.run("/fake", d)
    assert 0.9 < out["calibration"]["threshold"] < 0.95
    t3 = out["T3_web"]
    assert t3["n"] == 200 and t3["flagged"] == 4
    assert set(t3["by_kind"]) == {"webfetch", "websearch"}
    assert set(t3["by_query_source"]) == {"topic", "github_title"}
    assert out["transcripts_sanity"]["n"] == 1
    assert json.loads((env / "latest.json").read_text())["v3"]["T3_web"]["flagged"] == 4


def test_scoring_twice_is_refused(env):
    d = build(env)
    eval_v3.run("/fake", d)
    with pytest.raises(SystemExit):
        eval_v3.run("/fake", d)


def test_review_file_top_then_random_with_domains(env):
    d = build(env)
    eval_v3.run("/fake", d)
    picks = [json.loads(l) for l in (d / "review_t3.jsonl").open()]
    assert [p["pick"] for p in picks] == ["top"] * 50 + ["random"] * 50
    assert all(p["domain"].startswith("t") and p["label"] == "" for p in picks)
    assert [p["score"] for p in picks[:4]] == [0.95] * 4
