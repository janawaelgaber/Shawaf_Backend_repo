"""Two towers of one pinned SHAWAF PE-B checkpoint. Fully offline inference."""
import hashlib
import json
import os
import threading
from pathlib import Path

import numpy as np

from .errors import IndexFailure

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf8"))
DIM = CONFIG["model_cfg"]["embed_dim"]
SPACE = CONFIG["space"]
_LOCK = threading.Lock()
_ENCODER = None


def _checked(file, expected):
    path = ROOT / file
    with path.open("rb") as source:
        actual = hashlib.file_digest(source, "sha256").hexdigest()
    if "sha256:" + actual != expected:
        raise IndexFailure("MODEL_INTEGRITY_ERROR")
    return path


def _restore(model):
    """Copy verified shards into existing parameters. No pickle or network."""
    from safetensors import safe_open
    state = model.state_dict()
    # Restore the three contiguous row slices of the token embedding.
    embedding = state.pop("text.token_embedding.weight")
    for i, tensor in enumerate(embedding.chunk(3, dim=0)):
        state[f"text.token_embedding.weight__slice{i}"] = tensor
    seen = set()
    for spec in CONFIG["shards"]:
        path = _checked(spec["file"], spec["sha256"])
        with safe_open(str(path), framework="pt", device="cpu") as shard:
            for key in shard.keys():
                if key in seen or key not in state:
                    raise IndexFailure("MODEL_INTEGRITY_ERROR")
                tensor = shard.get_tensor(key)
                if state[key].shape != tensor.shape:
                    raise IndexFailure("MODEL_INTEGRITY_ERROR")
                state[key].copy_(tensor)
                seen.add(key)
    if seen != set(state):
        raise IndexFailure("MODEL_INTEGRITY_ERROR")


def normalized(rows):
    x = np.asarray(rows, dtype=np.float32)
    norms = np.linalg.norm(x, axis=-1, keepdims=True)
    if x.shape[-1] != DIM or not np.isfinite(norms).all() or (norms < 1e-9).any():
        raise IndexFailure("INVALID_EMBEDDING")
    return x / norms


class Encoder:
    def __init__(self):
        import torch
        from open_clip.model import CustomTextCLIP
        from open_clip.tokenizer import SimpleTokenizer

        name = os.environ.get("SHAWAF_NLP_DEVICE", "auto")
        if name == "auto":
            name = "cuda:0" if torch.cuda.is_available() else "cpu"
        device = torch.device(name)
        if device.type not in ("cpu", "cuda"):
            raise ValueError("SHAWAF_NLP_DEVICE must be auto, cpu or cuda[:index]")
        self.device = device
        self.dtype = torch.float16 if device.type == "cuda" else torch.float32
        cfg = dict(CONFIG["model_cfg"])
        if not cfg.pop("custom_text"):
            raise IndexFailure("MODEL_INTEGRITY_ERROR")
        tokenizer = CONFIG["tokenizer"]
        bpe = _checked(tokenizer["file"], tokenizer["sha256"])
        self.tokenizer = SimpleTokenizer(bpe_path=str(bpe),
                                         context_length=cfg["text_cfg"]["context_length"])
        model = CustomTextCLIP(**cfg)
        _restore(model)
        self.model = model.requires_grad_(False).eval().to(device=device, dtype=self.dtype)
        self.lock = threading.Lock()
        self.vocabulary = tuple(CONFIG["vocabulary"])
        self._labels = None

    def text(self, texts):
        import torch
        with self.lock, torch.inference_mode():
            tokens = self.tokenizer(texts).to(self.device)
            features = self.model.encode_text(tokens)
            return normalized(features.float().cpu().numpy())

    def images(self, pixels):
        import torch
        with self.lock, torch.inference_mode():
            rgb = torch.from_numpy(np.stack(pixels)).permute(0, 3, 1, 2)
            x = rgb.to(device=self.device, dtype=torch.float32).div_(127.5).sub_(1.)
            features = self.model.encode_image(x.to(dtype=self.dtype))
            return normalized(features.float().cpu().numpy())

    def captions(self, vector):
        """Optional internal vocabulary matches. Never add these to search hits."""
        if not self.vocabulary:
            return []
        if self._labels is None:
            self._labels = self.text(list(self.vocabulary))
        scores = self._labels @ vector
        return [self.vocabulary[i] for i in np.argsort(-scores)[:3]
                if scores[i] >= CONFIG["caption_threshold"]]


def get_encoder():
    global _ENCODER
    with _LOCK:
        if _ENCODER is None:
            try:
                _ENCODER = Encoder()
            except FileNotFoundError as exc:
                raise IndexFailure("MODEL_ARTIFACT_MISSING") from exc
        return _ENCODER
