"""SHAWAF live events. A call represents one ordered camera window."""
import hashlib
import json
import os
import threading
from collections.abc import Mapping
from numbers import Integral
from pathlib import Path
from uuid import UUID

import numpy as np
import torch
from PIL import Image

from . import _ezclip, _fire, _model

_ROOT = Path(__file__).resolve().parent
_CONFIG = json.loads((_ROOT / "config.json").read_text(encoding="utf-8"))
SUPPORTED_LABELS = tuple(_CONFIG["event_labels"]) + ("fire",)
UNSUPPORTED_LABELS = ("crowd_formation",)
_LOCK = threading.Lock()
_CACHE = {}


def _checkpoint(filename):
    path = _ROOT / filename
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    if "sha256:" + digest.hexdigest() != _CONFIG["weights"][filename]:
        raise RuntimeError(f"Event checkpoint integrity error in {filename}")
    return torch.load(path, weights_only=True, map_location="cpu")


def _device():
    name = os.environ.get("EVENTS_DEVICE", "auto")
    if name == "auto":
        name = "cuda:0" if torch.cuda.is_available() else "cpu"
    dev = torch.device(name)
    if dev.type not in ("cpu", "cuda"):
        raise ValueError("EVENTS_DEVICE must be auto, cpu or cuda[:index]")
    if dev.type == "cuda" and dev.index is None:
        dev = torch.device("cuda:0")
    return dev


def _load(kind, device):
    key = (kind, device)
    with _LOCK:
        if key in _CACHE:
            return _CACHE[key]

        def move(state):
            return {k: t.to(device=device, dtype=torch.float32) for k, t in state.items()}

        if kind == "fire":
            state = move(_checkpoint("fire.pt"))
        else:
            cfg = _CONFIG["profiles"][kind]
            ck = _checkpoint(cfg["checkpoint"])
            if ck["labels"] != _CONFIG["source_labels"] or ck["frames"] != cfg["frames"]:
                raise RuntimeError("Event labels or sample count mismatch")
            if kind == "ezclip":
                if (ck["base_sha256"] != cfg["base_sha256"] or ck["method"] != cfg["method"]
                        or ck["gate"] != cfg["other_cutoff"] or ck["margin"] != cfg["fall_margin"]
                        or ck["seed"] != cfg["seed"] or ck["epoch"] != cfg["epoch"]):
                    raise RuntimeError("EZ-CLIP head configuration mismatch")
                encoder = {}
                for part in cfg["shards"]:
                    encoder.update(move(_checkpoint(part)))
                if sum(t.numel() for t in encoder.values()) != 89822976:
                    raise RuntimeError("Incomplete EZ-CLIP state")
            else:
                if (ck["events"] != [0, 1, 3] or ck["other"] != 2 or ck["side"] != cfg["side"]
                        or ck["architecture"] != "X3D-S"
                        or ck["selection"]["cutoff"] != cfg["other_cutoff"]):
                    raise RuntimeError("X3D-S head configuration mismatch")
                encoder = move(ck["encoder"])
            state = encoder, move(ck["head"])
        _CACHE[key] = state
        return state


def _window(frames):
    """Keep the exact source indices. Pixel conversion is deferred until sampling."""
    if isinstance(frames, (np.ndarray, torch.Tensor)) and frames.ndim != 4:
        raise ValueError("Pass a window of images, not one unwrapped frame")
    if isinstance(frames, Mapping):
        frames = frames["frames"]
    images, indices = [], []
    indexed = None
    for i, item in enumerate(frames):
        mapping = isinstance(item, Mapping)
        if indexed is not None and indexed != mapping:
            raise ValueError("Do not mix indexed and unindexed frames")
        indexed = mapping
        if mapping:
            if ("frame" in item) == ("image" in item):
                raise ValueError("Use one of image or frame per indexed sample")
            idx = item.get("frame_index")
            image = item["image"] if "image" in item else item["frame"]
        else:
            idx, image = i, item
        if (isinstance(idx, bool) or not isinstance(idx, Integral) or idx < 0
                or (indices and idx <= indices[-1])):
            raise ValueError("Expected increasing, nonnegative integer frame_index values")
        if isinstance(image, np.ndarray):
            valid = (image.dtype == np.uint8 and image.ndim == 3 and
                     image.shape[2] == 3 and min(image.shape) > 0)
        elif isinstance(image, torch.Tensor):
            valid = (image.dtype == torch.uint8 and image.ndim == 3 and
                     image.shape[0] == 3 and min(image.shape) > 0)
        elif isinstance(image, Image.Image):
            valid = min(image.size) > 0
        else:
            valid = False
        if not valid:
            raise ValueError("Expected nonempty uint8 HWC BGR array, CHW RGB tensor or PIL image")
        images.append(image)
        indices.append(int(idx))
    return images, indices


def _rgb(image):
    if isinstance(image, np.ndarray):
        return Image.fromarray(np.ascontiguousarray(image[:, :, ::-1]))
    if isinstance(image, torch.Tensor):
        return Image.fromarray(image.detach().cpu().permute(1, 2, 0).contiguous().numpy())
    return image.convert("RGB")


def _sample(length, count):
    return [((2*i+1)*length)//(2*count) for i in range(count)]


def _prepare(image, cfg):
    w, h = image.size
    short, side = cfg["resize"], cfg["side"]
    size = (short, int(short*h/w)) if w <= h else (int(short*w/h), short)
    image = image.resize(size, getattr(Image.Resampling, cfg["interpolation"]))
    x, y = (int(round((n-side)/2)) for n in size)
    return torch.from_numpy(np.array(image.crop((x, y, x+side, y+side))))


def _batch(rgb, n, cfg, device):
    positions = _sample(n, cfg["frames"])
    prepared = {k: _prepare(rgb(k), cfg) for k in set(positions)}
    batch = torch.stack([prepared[k] for k in positions]).to(device)
    x = batch.permute(0, 3, 1, 2).contiguous().float().div_(255)
    return (x - x.new_tensor(cfg["mean"])[:, None, None]) / x.new_tensor(cfg["std"])[:, None, None]


def _predict(batch, kind, device, cfg):
    encoder, head = _load(kind, device)
    # GTX 16xx lacks the Tensor Core acceleration used by the T4.
    amp = (device.type == "cuda" and torch.cuda.get_device_capability(device)[0] >= 7
           and "GTX" not in torch.cuda.get_device_name(device).upper())
    with torch.autocast(device.type, dtype=torch.float16, enabled=amp):
        if kind == "ezclip":
            features = _ezclip.encode(batch, encoder)
        else:
            x = batch.transpose(0, 1).unsqueeze(0).contiguous()
            features = _model.encode(x, encoder, cfg["stage_depths"])
    with torch.autocast(device.type, enabled=False):
        other, logits = _model.classify(features, head)
    return other.item(), logits[0].tolist()


def _decision(other, logits, cfg):
    if not 0 <= other <= 1 or len(logits) != 3 or not np.isfinite(logits).all():
        raise RuntimeError("Invalid event classifier scores")
    index = int(np.argmax(logits))
    margin = logits[0] - max(logits[1:])
    if other >= cfg["other_cutoff"] or (index == 0 and margin < cfg["fall_margin"]):
        return None
    # Conditional event probability, just as in the supervised event head.
    probs = np.exp(np.asarray(logits, dtype=np.float64) - logits[index])
    return _CONFIG["event_labels"][index], float(probs[index] / probs.sum())


@torch.inference_mode()
def detect_events(camera_id, frames):
    """Classify one finite window, with a flame/smoke check only for Other."""
    if os.getenv("PACKAGE_MODE", "real") == "unconnected":
        return {"detections": []}
    camera = str(UUID(str(camera_id)))
    images, indices = _window(frames)
    if not images:
        return {"detections": []}
    kind = os.getenv("EVENTS_MODEL", _CONFIG["default_profile"])
    if kind not in _CONFIG["profiles"]:
        raise ValueError("EVENTS_MODEL must be ezclip or x3d")
    device = _device()
    cfg = _CONFIG["profiles"][kind]
    converted = {}

    def rgb(i):
        if i not in converted:
            converted[i] = _rgb(images[i])
        return converted[i]

    x = _batch(rgb, len(images), cfg, device)
    other, logits = _predict(x, kind, device, cfg)
    result = _decision(other, logits, cfg)
    if result is None:
        fire = _CONFIG["fire"]
        positions = _sample(len(images), min(len(images), fire["frames"]))
        for k in positions:
            rgb(k)
        best = _fire.best_fire(converted, positions, _load("fire", device), device, fire)
        if best is None:
            return {"detections": []}
        score, pos = best
        label, idx = "fire", indices[pos]
    else:
        label, score = result
        idx = indices[-1]
    return {"detections": [{"camera_id": camera, "label": label,
                             "score": float(score), "frame_index": idx}]}
