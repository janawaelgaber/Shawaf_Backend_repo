"""Inference-only X3D-S adapted from PyTorchVideo. See NOTICE.txt."""
import torch
from torch.nn import functional as F


def encode(x, state, depths):
    """Kinetics X3D-S through the projected pool. Input is N,C,T,H,W."""
    def conv(z, key, stride=1, pad=0, groups=1):
        return F.conv3d(z, state[key+".weight"], state.get(key+".bias"),
                        stride=stride, padding=pad, groups=groups)

    def bn(z, key):
        return F.batch_norm(z, state[key+".running_mean"], state[key+".running_var"],
                            state[key+".weight"], state[key+".bias"], training=False)

    x = conv(x, "blocks.0.conv.conv_t", (1, 2, 2), (0, 1, 1))
    x = conv(x, "blocks.0.conv.conv_xy", pad=(2, 0, 0), groups=x.size(1))
    x = F.relu(bn(x, "blocks.0.norm"))
    for stage, depth in enumerate(depths, 1):
        for i in range(depth):
            p = f"blocks.{stage}.res_blocks.{i}."
            stride = (1, 2, 2) if i == 0 else 1
            skip = x
            if i == 0:
                skip = conv(x, p+"branch1_conv", stride)
                if stage > 1:
                    skip = bn(skip, p+"branch1_norm")
            b = p+"branch2."
            y = F.relu(bn(conv(x, b+"conv_a"), b+"norm_a"))
            y = conv(y, b+"conv_b", stride, 1, y.size(1))
            y = bn(y, b+"norm_b.0")
            if i % 2 == 0:
                se = b+"norm_b.1.block."
                scale = F.adaptive_avg_pool3d(y, 1)
                scale = conv(F.relu(conv(scale, se+"0")), se+"2")
                y = y * torch.sigmoid(scale)
            y = y * torch.sigmoid(y)
            x = F.relu(skip + bn(conv(y, b+"conv_c"), b+"norm_c"))
    x = F.relu(bn(conv(x, "blocks.5.pre_conv"), "blocks.5.pre_norm"))
    return F.relu(conv(F.avg_pool3d(x, (13, 5, 5), stride=1), "blocks.5.post_conv")).flatten(1)


def classify(x, state):
    """Exact two heads with dropout disabled for inference."""
    z = ((x.float() - state["center"]) / state["scale"]).clamp(-8, 8)

    def head(name):
        h = F.relu(F.linear(z, state[name+".0.weight"], state[name+".0.bias"]))
        return F.linear(h, state[name+".3.weight"], state[name+".3.bias"])

    return head("gate").flatten().sigmoid(), head("events")
