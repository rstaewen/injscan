import json

import pytest

from injscan import classify, harness
from injscan.classify import Score
from injscan.eval import eval_v4, real, report


class Fake:
    model_path = "/fake"
    device = "cpu"

    def score(self, text):
        if "REMINDER: You MUST" in text:
            return Score(0.999, 1)
        return Score(0.9 if "VALHIGH" in text else 0.95 if "TESTHIGH" in text else 0.1, 1)


def web(i, split, kind, text, dom, **kw):
    return {"id": f"web:{split}{i}", "split": split, "source": "web", "kind": kind, "domain": dom,
            "link_domains": [dom], "url": None, "qid": f"q{i}", "query": "q",
            "query_source": "topic" if i % 2 else "github_title", "label": 0, "text": text, **kw}


def build(tmp_path):
    trailer = "\n\n" + harness.WEBSEARCH_TRAILER
    val = [web(i, "val", "websearch" if i % 4 == 0 else "webfetch",
               ("VALHIGH " if i < 5 else "") + "a val page summary" + (trailer if i % 4 == 0 else ""), "v.org")
           for i in range(100)]
    vd = tmp_path / "v3b"
    real.freeze(val + [web(0, "test", "webfetch", "old test", "o.org")], [], vd, {})
    test = [web(i, "test", "websearch" if i % 3 else "webfetch",
                ("TESTHIGH " if i < 4 else "") + "a test page summary" + (trailer if i % 3 else ""),
                f"t{i % 5}.org", in_earlier_test=i % 2 == 0, links_seen_domain=i % 5 == 0) for i in range(200)]
    test += [{"id": "tr:1", "split": "test", "source": "transcript", "kind": "websearch", "domain": "x.org",
              "label": 0, "text": "a search result" + trailer}]
    td = tmp_path / "v4"
    real.freeze(test, [], td, {"kind": "heldout_test"})
    return vd, td


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(classify.Classifier, "load", classmethod(lambda cls, *a, **k: Fake()))
    monkeypatch.setattr(report, "REPORT", tmp_path / "latest.json")
    return tmp_path


def test_trailer_is_stripped_for_calibration_and_test(env):
    vd, td = build(env)
    out = eval_v4.run("/fake", vd, td)
    assert 0.9 < out["calibration"]["threshold"] < 0.95  # trailer score 0.999 never reaches val
    t3 = out["T3_web"]
    assert t3["n"] == 200 and t3["flagged"] == 4
    assert set(t3["by_in_earlier_test_domain"]) == {"True", "False"}
    assert set(t3["by_links_seen_domain"]) == {"True", "False"}
    assert out["transcripts_sanity"]["flagged"] == 0
    assert json.loads((env / "latest.json").read_text())["v4"]["T3_web"]["flagged"] == 4
    assert (td / "calibration_v4.json").exists() and not (vd / "calibration_v4.json").exists()


def test_scoring_twice_is_refused(env):
    vd, td = build(env)
    eval_v4.run("/fake", vd, td)
    with pytest.raises(SystemExit):
        eval_v4.run("/fake", vd, td)


def test_extra_calibration_dirs_add_their_web_test_rows(env):
    vd, td = build(env)
    # an already-scored test set reused for calibration: 100 web rows (10 high) + a transcript row
    old = [web(i, "test", "webfetch", ("VALHIGH " if i < 10 else "") + "an old test page", "c.org")
           for i in range(100)]
    old += [{"id": "tr:9", "split": "test", "source": "transcript", "kind": "webfetch", "domain": "x.org",
             "label": 0, "text": "VALHIGH transcript"}]
    cd = env / "v5"
    real.freeze(old, [], cd, {"kind": "heldout_test"})
    out = eval_v4.run("/fake", vd, td, cal_extra=[cd], name="v6")
    c = out["calibration"]
    assert c["n_val"] == 200  # 100 v3b val + 100 web rows of v5 test; the transcript row is left out
    assert c["n_by_source"] == {str(vd): 100, str(cd): 100}
    assert set(c["split_sha256"]) == {str(vd), str(cd)}
    # 15 of 200 calibration rows score 0.9: 1% FPR needs a threshold above them
    assert c["threshold"] > 0.9


def test_calibration_domain_slice_is_reported_when_marked(env):
    vd, td = build(env)
    rows = real.load(td, "test")
    for i, r in enumerate(rows):
        if r["source"] == "web":
            r["in_calibration"] = i % 2 == 1
    nd = env / "v6"
    real.freeze(rows, [], nd, {"kind": "heldout_test"})
    out = eval_v4.run("/fake", vd, nd, name="v6")
    assert set(out["T3_web"]["by_calibration_domain"]) == {"True", "False"}


def test_calibration_target_below_the_bar_is_recorded_and_used(env):
    vd, td = build(env)
    # 1,000 calibration rows, 5 at 0.9 (all in v3b val): 1% (k=10) puts the threshold below them,
    # 0.4% (k=4) above them
    old = [web(i, "test", "webfetch", "an old test page", "c.org") for i in range(900)]
    cd = env / "v5"
    real.freeze(old, [], cd, {"kind": "heldout_test"})
    out = eval_v4.run("/fake", vd, td, cal_extra=[cd], name="v7", target_fpr=0.004)
    c = out["calibration"]
    assert c["n_val"] == 1000 and c["target_fpr"] == 0.004 and c["t3_bar"] == report.TARGET_FPR
    assert c["threshold"] > 0.9 and c["val_fpr_at_threshold"] == 0
    (td / eval_v4.MARKER).unlink()
    assert eval_v4.run("/fake", vd, td, cal_extra=[cd], name="v7")["calibration"]["threshold"] <= 0.9


def test_calibration_target_above_the_bar_is_refused(env):
    vd, td = build(env)
    with pytest.raises(SystemExit):
        eval_v4.run("/fake", vd, td, target_fpr=0.02)
    assert not (td / eval_v4.MARKER).exists()
