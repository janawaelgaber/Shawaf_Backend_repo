"""Live inference adapted from Testing/event_model.py.

Keep the verified 2.0.0 tensors and forward functions in one place. The
desktop Stream policy samples the last two seconds, runs both heads, and
counts only new fire observations. Votes and camera rules live in RuleGate.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np


@dataclass
class FireSamples:
    scores: dict[int, float] = field(default_factory=dict)
    last: int = -1

    def fresh(self, scores):
        new = [(i, p) for i, p in scores.items() if i > self.last]
        self.scores = scores
        self.last = max(self.last, max(scores, default=-1))
        return max(new, key=lambda item: item[1], default=None)


def blank_window(images):
    for img in images[::-max(1, len(images) // 5)]:
        patch = img[::max(1, img.shape[0] // 48), ::max(1, img.shape[1] // 64)]
        if np.max(patch.std(axis=(0, 1))) > 2:
            return False
    return True


@dataclass
class LiveWindow:
    """A per-camera decision with monotonically numbered BGR frames."""

    images: list
    begin: int
    fire: FireSamples
    pool: ThreadPoolExecutor

    def fire_scores(self, model):
        import torch

        cpu = torch.device("cpu")
        cfg = model._CONFIG["fire"]
        count = min(len(self.images), cfg["frames"])
        ids = [self.begin + p for p in model._sample(len(self.images), count)]
        scores = {i: self.fire.scores[i] for i in ids if i in self.fire.scores}
        missing = [i for i in ids if i not in scores]
        if missing:
            with torch.inference_mode():
                batch = torch.stack([
                    model._fire.letterbox(model._rgb(self.images[i - self.begin]), cfg["side"])
                    for i in missing
                ]).to(dtype=torch.float32, memory_format=torch.channels_last).div_(255)
                values = model._fire._scores(batch, model._load("fire", cpu)).amax(1).tolist()
                if any(not 0 <= p <= 1 for p in values):
                    raise ValueError("Invalid fire score")
                scores.update(zip(missing, values))
        return scores

    def candidates(self, model, camera_id):
        import torch

        # Model loading is guarded by the same verified manifest as detect_events.
        if model._CONFIG["version"] != "2.0.0":
            raise ValueError("Recheck the live adapter for this event package version")
        future = self.pool.submit(self.fire_scores, model)
        device = model._device()
        cfg = model._CONFIG["profiles"]["ezclip"]
        with torch.inference_mode():
            x = model._batch(lambda i: model._rgb(self.images[i]), len(self.images), cfg, device)
            encoder, head = model._load("ezclip", device)
            with torch.autocast(device.type, dtype=torch.float16, enabled=device.type == "cuda"):
                features = model._ezclip.encode(x, encoder)
            gate, logits = model._model.classify(features.float(), head)
            action = model._decision(float(gate.item()), logits[0].tolist(), cfg)

        rows = []
        fresh = self.fire.fresh(future.result())
        if fresh and fresh[1] > model._CONFIG["fire"]["candidate_confidence"]:
            rows.append(dict(camera_id=camera_id, label="fire", score=fresh[1],
                             frame_index=fresh[0] - self.begin))
        if action:
            label, score = action
            rows.append(dict(camera_id=camera_id, label=label, score=score,
                             frame_index=len(self.images) - 1))
        return rows
