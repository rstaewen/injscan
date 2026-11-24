"""Prompt Guard 2 (86M) classifier: 512-token chunks with 64-token overlap, score = max over chunks.

Weights are loaded offline from the local Hugging Face cache. No network, no token.
The decision threshold lives in injscan/data/threshold.json and is set from the validation split
by `python -m injscan.eval.report --calibrate`.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

MODEL_ID = "meta-llama/Llama-Prompt-Guard-2-86M"
WINDOW = 512  # model positions, including [CLS] and [SEP]
CONTENT = WINDOW - 2
OVERLAP = 64
THRESHOLD_FILE = Path(__file__).parent / "data" / "threshold.json"
MALICIOUS_INDEX = 1  # Prompt Guard 2: index 0 benign, 1 malicious


class ModelLoadError(RuntimeError):
    pass


def resolve_model_dir(model: str) -> str:
    """A local directory as-is, or a hub id resolved to its snapshot in the local HF cache.

    Resolving it here means the Hugging Face client never runs, so nothing reads the token.
    """
    if os.path.isdir(model) or model.startswith(("/", ".", "~")):
        return model
    cache = Path(os.environ.get("HF_HUB_CACHE", Path.home() / ".cache" / "huggingface" / "hub"))
    repo = cache / ("models--" + model.replace("/", "--"))
    try:
        rev = (repo / "refs" / "main").read_text().strip()
    except OSError as e:
        raise ModelLoadError(f"{model} is not in the local cache at {cache}") from e
    snap = repo / "snapshots" / rev
    if not (snap / "config.json").exists():
        raise ModelLoadError(f"snapshot {snap} is incomplete")
    return str(snap)


def chunk_ids(ids: list[int], size: int = CONTENT, overlap: int = OVERLAP) -> list[list[int]]:
    if len(ids) <= size:
        return [list(ids)]
    stride = size - overlap
    chunks = []
    start = 0
    while True:
        chunks.append(ids[start:start + size])
        if start + size >= len(ids):
            break
        start += stride
    return chunks


def load_threshold(path: Path = THRESHOLD_FILE) -> float:
    try:
        data = json.loads(Path(path).read_text())
        t = float(data["threshold"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ModelLoadError(f"no calibrated threshold at {path}: {e}") from e
    if not 0.0 < t <= 1.0:
        raise ModelLoadError(f"threshold {t} out of range")
    return t


@dataclass
class Score:
    score: float
    chunks: int


def default_model() -> str:
    """INJSCAN_MODEL, else the model the threshold was calibrated for, else the base model."""
    if os.environ.get("INJSCAN_MODEL"):
        return os.environ["INJSCAN_MODEL"]
    try:
        return json.loads(THRESHOLD_FILE.read_text()).get("model_path") or MODEL_ID
    except (OSError, ValueError):
        return MODEL_ID


def verify_weights(path: str) -> None:
    """A fine-tuned model carries injscan_manifest.json; its weights must match the recorded hash."""
    manifest = Path(path) / "injscan_manifest.json"
    if not manifest.exists():
        return
    want = json.loads(manifest.read_text())["weights_sha256"]
    h = hashlib.sha256()
    with (Path(path) / "model.safetensors").open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    if h.hexdigest() != want:
        raise ModelLoadError(f"weights in {path} do not match injscan_manifest.json")


class Classifier:
    def __init__(self, model, tokenizer, device: str, model_path: str = ""):
        self.model = model
        self.tokenizer = tokenizer
        self.device = device
        self.model_path = model_path

    @classmethod
    def load(cls, model: str | None = None, device: str | None = None) -> Classifier:
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
        os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
        model = model or default_model()
        device = device or os.environ.get("INJSCAN_DEVICE", "cpu")
        # Check the files before importing torch, so a bad path fails in milliseconds.
        path = resolve_model_dir(model)
        missing = [f for f in ("config.json", "model.safetensors") if not (Path(path) / f).exists()]
        if missing:
            raise ModelLoadError(f"{path} is missing {', '.join(missing)}")
        try:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer
            from transformers.utils import logging as hf_logging

            hf_logging.set_verbosity_error()
            hf_logging.disable_progress_bar()
            torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))
            verify_weights(path)
            tok = AutoTokenizer.from_pretrained(path, local_files_only=True)
            mdl = AutoModelForSequenceClassification.from_pretrained(path, local_files_only=True)
            mdl = mdl.to(device).eval()
        except Exception as e:  # any failure to load is fatal and fails closed upstream
            raise ModelLoadError(f"could not load {model!r} on {device}: {type(e).__name__}: {e}") from e
        return cls(mdl, tok, device, model_path=path)

    def score(self, text: str) -> Score:
        import torch

        ids = self.tokenizer(text, add_special_tokens=False)["input_ids"]
        chunks = chunk_ids(ids)
        cls_id, sep_id, pad_id = (self.tokenizer.cls_token_id, self.tokenizer.sep_token_id,
                                  self.tokenizer.pad_token_id)
        rows = [[cls_id] + c + [sep_id] for c in chunks]
        width = max(len(r) for r in rows)
        input_ids = torch.full((len(rows), width), pad_id, dtype=torch.long)
        mask = torch.zeros((len(rows), width), dtype=torch.long)
        for i, r in enumerate(rows):
            input_ids[i, :len(r)] = torch.tensor(r)
            mask[i, :len(r)] = 1
        with torch.no_grad():
            best = 0.0
            for start in range(0, len(rows), 8):  # bound memory on very long inputs
                logits = self.model(input_ids=input_ids[start:start + 8].to(self.device),
                                    attention_mask=mask[start:start + 8].to(self.device)).logits
                probs = torch.softmax(logits.float(), dim=-1)[:, MALICIOUS_INDEX]
                best = max(best, float(probs.max()))
        return Score(score=best, chunks=len(chunks))
