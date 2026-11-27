import json

import pytest

from injscan import classify
from injscan.eval import corpus, finetune, report


@pytest.fixture(scope="module")
def train_rows():
    return corpus.load_split(report.CORPUS, "train")


def test_training_set_comes_only_from_the_train_split(train_rows):
    ex = finetune.build_examples(train_rows, seed=1)
    val_test_ids = {r["id"] for s in ("val", "test") for r in corpus.load_split(report.CORPUS, s)}
    assert not ({e["id"] for e in ex} & val_test_ids)
    assert all(e["base_id"] in {r["id"] for r in train_rows} for e in ex)


def test_training_set_has_both_labels_and_no_obfuscated_raw_text(train_rows):
    ex = finetune.build_examples(train_rows, seed=1)
    assert {e["label"] for e in ex} == {0, 1}
    assert all(e["kind"] in ("benign", "plain", "benign_wrapped") for e in ex)


def test_benign_is_wrapped_in_the_injection_wrappers_so_wrappers_are_not_a_label_cue(train_rows):
    ex = finetune.build_examples(train_rows, seed=1)
    wrapped = [e for e in ex if e["kind"] == "benign_wrapped"]
    assert wrapped and all(e["label"] == 0 for e in wrapped)
    styles = {e["technique"] for e in wrapped}
    assert styles == {"wrap_slack", "wrap_web"}


def test_excluding_a_source_removes_it(train_rows):
    ex = finetune.build_examples(train_rows, seed=1, exclude_sources={"bipia"})
    assert not any(e["source"] == "bipia" for e in ex)
    assert any(e["source"] == "deepset" for e in ex)


def test_excluding_a_benign_category_removes_it_and_its_wrapped_copies(train_rows):
    ex = finetune.build_examples(train_rows, seed=1, exclude_categories={"imperative"})
    assert not any(e.get("category") == "imperative" for e in ex)


def test_build_is_deterministic(train_rows):
    assert finetune.build_examples(train_rows, seed=3) == finetune.build_examples(train_rows, seed=3)


def test_smoke_train_saves_a_loadable_model_with_manifest(tmp_path, train_rows):
    out = tmp_path / "m"
    finetune.train(train_rows[:24], out, epochs=1, max_steps=2, seed=0)
    manifest = json.loads((out / "injscan_manifest.json").read_text())
    assert manifest["base_model"] == classify.MODEL_ID and manifest["weights_sha256"]
    clf = classify.Classifier.load(str(out))
    assert 0.0 <= clf.score("hello team").score <= 1.0


def test_tampered_weights_fail_to_load(tmp_path, train_rows):
    out = tmp_path / "m"
    finetune.train(train_rows[:24], out, epochs=1, max_steps=1, seed=0)
    with (out / "model.safetensors").open("r+b") as f:
        f.seek(-16, 2)
        f.write(b"\x00" * 16)
    with pytest.raises(classify.ModelLoadError):
        classify.Classifier.load(str(out))


def test_real_train_rows_are_benign_train_records_only(tmp_path):
    from injscan.eval import finetune, real

    rows = [{"id": "gh:1", "split": "train", "source": "github", "kind": "code", "text": "x" * 30},
            {"id": "gh:2", "split": "test", "source": "github", "kind": "prose", "text": "y" * 30}]
    real.freeze(rows, [], tmp_path, {"test_repos": []})
    out = finetune.real_train_rows(tmp_path)
    assert [r["id"] for r in out] == ["gh:1"]
    assert out[0]["kind"] == "benign" and out[0]["category"] == "gh_code"
    ex = finetune.build_examples(out, seed=0, wrap_fraction=1.0)
    assert {e["kind"] for e in ex} == {"benign", "benign_wrapped"} and all(e["label"] == 0 for e in ex)
