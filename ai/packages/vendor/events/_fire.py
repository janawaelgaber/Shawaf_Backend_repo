"""YOLOv5s (2020) Fire/Smoke. Pure tensor inference, no upstream imports."""
import numpy as np
import torch
from PIL import Image
from torch.nn import functional as F


def letterbox(image, size):
    """Preserve the entire field of view and pad to a square."""
    w, h = image.size
    scale = size / max(w, h)
    nw, nh = max(1, round(w*scale)), max(1, round(h*scale))
    img = image.resize((nw, nh), Image.Resampling.BILINEAR)
    padded = Image.new("RGB", (size, size), (114, 114, 114))
    padded.paste(img, ((size-nw)//2, (size-nh)//2))
    return torch.from_numpy(np.array(padded)).permute(2, 0, 1)


def _scores(x, state):
    """Compute maximum objectness times class probability over anchors."""
    def conv(z, name, stride=1):
        kernel = state[name + ".weight"]
        return F.conv2d(z, kernel, state.get(name + ".bias"), stride, kernel.size(-1)//2)

    def norm(z, k):
        return F.leaky_relu(F.batch_norm(
            z, state[k+".running_mean"], state[k+".running_var"],
            state[k+".weight"], state[k+".bias"], training=False, eps=0.001), 0.1)

    def block(z, k, stride=1):
        return norm(conv(z, k+".conv", stride), k+".bn")

    def csp(z, i, depth=1):
        k = f"model.{i}."
        left = block(z, k+"cv1")
        for j in range(depth):
            p = k+f"m.{j}."
            delta = block(block(left, p+"cv1"), p+"cv2")
            left = left + delta if i in (2, 4, 6) else delta
        y = torch.cat((conv(left, k+"cv3"), conv(z, k+"cv2")), dim=1)
        return block(norm(y, k+"bn"), k+"cv4")

    def up(z, skip):
        return torch.cat((F.interpolate(z, scale_factor=2, mode="nearest"), skip), 1)

    def down(z, skip, index):
        return torch.cat((block(z, f"model.{index}", 2), skip), 1)

    x = torch.cat([x[:, :, y::2, u::2] for u in (0, 1) for y in (0, 1)], dim=1)
    x = block(x, "model.0.conv")
    x = csp(block(x, "model.1", 2), 2)
    p3 = csp(block(x, "model.3", 2), 4, 3)
    p4 = csp(block(p3, "model.5", 2), 6, 3)
    x = block(block(p4, "model.7", 2), "model.8.cv1")
    x = torch.cat([x] + [F.max_pool2d(x, k, 1, k//2) for k in (5, 9, 13)], 1)
    p5 = block(csp(block(x, "model.8.cv2"), 9), "model.10")
    mid = block(csp(up(p5, p4), 13), "model.14")
    small = csp(up(mid, p3), 17)
    medium = csp(down(small, mid, 18), 20)
    large = csp(down(medium, p5, 21), 23)
    scores = []
    for i, f in enumerate((small, medium, large)):
        # The highest confidence survives NMS. Neither class returns boxes.
        y = conv(f, f"model.24.m.{i}").reshape(len(x), 3, 7, -1)
        v = y[:, :, 4:].float().sigmoid()
        scores.append((v[:, :, 0:1] * v[:, :, 1:3]).amax(dim=(1, 3)))
    return torch.stack(scores).amax(0)


def best_fire(images, positions, state, device, cfg):
    """Return highest observed fire or smoke score and its source position."""
    best = (-1., None)
    for offset in range(0, len(positions), cfg["batch"]):
        ids = positions[offset:offset+cfg["batch"]]
        batch = torch.stack([letterbox(images[i], cfg["side"]) for i in ids])
        x = batch.to(device=device, dtype=torch.float32).div_(255.)
        # This 2020 checkpoint can overflow FP16 on CUDA. Explicitly disable
        # autocast even when the caller wraps the entire worker in AMP.
        with torch.autocast(device.type, enabled=False):
            scores = _scores(x, state).amax(1).tolist()
        for i, prob in zip(ids, scores):
            if not 0 <= prob <= 1:
                raise RuntimeError("Non-finite YOLO score")
            if prob > best[0]:
                best = prob, i
    return best if best[0] > cfg["candidate_confidence"] else None
