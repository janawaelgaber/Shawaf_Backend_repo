"""Inference-only EZ-CLIP K400 ViT-B/16, eight ordered frames, recorded run 32."""
import torch
from torch.nn import functional as F


def encode(frames, state):
    """Faithful single-window visual forward. T x 3 x 224 x 224 -> 1 x 1024."""
    s = state

    def norm(z, k):
        return F.layer_norm(z.float(), (768,), s[k+".weight"], s[k+".bias"]).to(z.dtype)

    def linear(z, k):
        return F.linear(z, s[k+".weight"], s[k+".bias"])

    def attend(z, prefix):
        x = norm(z, prefix+"ln_1")
        k = prefix+"attn."
        return F.multi_head_attention_forward(
            x, x, x, 768, 12, s[k+"in_proj_weight"], s[k+"in_proj_bias"],
            None, None, False, 0., s[k+"out_proj.weight"], s[k+"out_proj.bias"],
            training=False, need_weights=False)[0]

    x = F.conv2d(frames, s["conv1.weight"], stride=16).flatten(2).transpose(1, 2)
    cls = s["class_embedding"].to(x.dtype).expand(8, 1, -1)
    x = torch.cat([cls, x], 1) + s["positional_embedding"].to(x.dtype)
    x = x + s["temporal_embedding"].to(x.dtype).transpose(0, 1)
    x = norm(x, "ln_pre").transpose(0, 1)
    prompts = s["transformer.T_prompt_embeddings"]
    for i in range(12):
        k = f"transformer.resblocks.{i}."
        temporal = prompts[i].to(x.dtype) + x.mean(0)
        token = attend(temporal.unsqueeze(1), k).transpose(0, 1)
        joined = torch.cat((x, token), dim=0)
        x = (joined + attend(joined, k))[:-1]
        hidden = F.gelu(linear(x, k+"Adapter.D_fc1"))
        x = x + linear(hidden, k+"Adapter.D_fc2")
        y = linear(norm(x, k+"ln_2"), k+"mlp.c_fc")
        x = x + linear(y * torch.sigmoid(1.702*y), k+"mlp.c_proj")
    t = (norm(x[0], "ln_post") @ s["proj"]).float()
    first, last = [F.normalize(u.mean(0), dim=0) for u in t.chunk(2)]
    return torch.cat([F.normalize(t.mean(0), dim=0), last-first]).unsqueeze(0)
