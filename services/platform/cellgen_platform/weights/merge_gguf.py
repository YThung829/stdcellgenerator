"""Base model + LoRA adapter -> one merged fp16 GGUF that Ollama can quantize and serve.

    <train-python> merge_gguf.py --adapter <dir> --template <qwen3:8b GGUF blob> --out merged.gguf
        [--base Qwen/Qwen3-8B]

Why this file exists (Ollama 0.20.7): importing Qwen3 safetensors fails with
"unsupported architecture", and stacking a GGUF LoRA with ADAPTER is accepted by
``ollama create`` but fails at load ("loras are not yet implemented"). A complete
GGUF works. Ollama's own qwen3:8b blob already is one, with the architecture and
tokenizer metadata, so its header is copied byte for byte and only the tensor
data is replaced: the original weights from the Hugging Face cache (not the
blob's 4-bit ones) plus scale * B @ A, in fp16 (norms in fp32).

Every tensor name and shape is checked against the template; a tensor the
template has and the base lacks (or an adapter tensor left unused) is an error.
Streams one tensor at a time: ~2 GB of RAM, ~16 GB of disk for the output.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
from pathlib import Path

F32, F16 = 0, 1
FILE_TYPE_F16 = 1
_FIXED = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}   # GGUF scalar type -> bytes
_STRING, _ARRAY = 8, 9

BLOCK = {"attn_q": "self_attn.q_proj", "attn_k": "self_attn.k_proj", "attn_v": "self_attn.v_proj",
         "attn_output": "self_attn.o_proj", "attn_q_norm": "self_attn.q_norm", "attn_k_norm": "self_attn.k_norm",
         "ffn_gate": "mlp.gate_proj", "ffn_up": "mlp.up_proj", "ffn_down": "mlp.down_proj",
         "attn_norm": "input_layernorm", "ffn_norm": "post_attention_layernorm"}
TOP = {"token_embd.weight": "model.embed_tokens.weight", "output_norm.weight": "model.norm.weight",
       "output.weight": "lm_head.weight"}


def hf_name(gguf: str) -> str:
    """'blk.3.ffn_up.weight' -> 'model.layers.3.mlp.up_proj.weight'."""
    if gguf in TOP:
        return TOP[gguf]
    m = re.fullmatch(r"blk\.(\d+)\.([a-z_]+)\.weight", gguf)
    if not m or m.group(2) not in BLOCK:
        raise ValueError(f"unexpected tensor in the template GGUF: {gguf}")
    return f"model.layers.{m.group(1)}.{BLOCK[m.group(2)]}.weight"


def lora_key(hf: str, ab: str) -> str:
    return f"base_model.model.{hf[:-len('.weight')]}.lora_{ab}.weight"


def read_header(path: Path) -> dict:
    """Raw metadata entries (key -> bytes, copied as is) and the tensor list of a GGUF v3 file."""
    with open(path, "rb") as f:
        magic, version, n_tensors, n_kv = struct.unpack("<4sIQQ", f.read(24))
        if magic != b"GGUF" or version != 3:
            raise ValueError(f"not a GGUF v3 file: {path}")

        def string() -> bytes:
            return f.read(struct.unpack("<Q", f.read(8))[0])

        def skip(t: int) -> None:
            if t in _FIXED:
                f.seek(_FIXED[t], 1)
            elif t == _STRING:
                string()
            elif t == _ARRAY:
                et, n = struct.unpack("<IQ", f.read(12))
                if et in _FIXED:
                    f.seek(_FIXED[et] * n, 1)
                else:
                    for _ in range(n):
                        skip(et)
            else:
                raise ValueError(f"unknown GGUF value type {t}")

        kv = {}
        for _ in range(n_kv):
            start = f.tell()
            key = string().decode("utf-8")
            skip(struct.unpack("<I", f.read(4))[0])
            end = f.tell()
            f.seek(start)
            kv[key] = f.read(end - start)
        tensors = []
        for _ in range(n_tensors):
            name = string().decode("utf-8")
            nd = struct.unpack("<I", f.read(4))[0]
            dims = struct.unpack(f"<{nd}Q", f.read(8 * nd))
            f.seek(12, 1)
            tensors.append((name, dims))
    return {"kv": kv, "tensors": tensors}


def _string(text: str) -> bytes:
    b = text.encode("utf-8")
    return struct.pack("<Q", len(b)) + b


def write(out: Path, kv: dict[str, bytes], tensors: list[tuple[str, tuple]], get) -> str:
    """``get(name, dims)`` returns a numpy array for each tensor; matrices are fp16, vectors fp32.
    Returns the file's sha256, which is the name Ollama stores it under."""
    align = struct.unpack("<I", kv["general.alignment"][-4:])[0] if "general.alignment" in kv else 32
    kv = {**kv, "general.file_type": _string("general.file_type") + struct.pack("<II", 4, FILE_TYPE_F16)}
    infos, offset = [], 0
    for name, dims in tensors:
        n, t = 1, F16 if len(dims) > 1 else F32
        for d in dims:
            n *= d
        infos.append(_string(name) + struct.pack(f"<I{len(dims)}Q", len(dims), *dims) + struct.pack("<IQ", t, offset))
        offset += n * (2 if t == F16 else 4)
        offset += -offset % align
    head = struct.pack("<4sIQQ", b"GGUF", 3, len(tensors), len(kv)) + b"".join(kv.values()) + b"".join(infos)
    sha = hashlib.sha256()
    with open(out, "wb") as f:
        def put(b: bytes) -> None:
            f.write(b)
            sha.update(b)

        put(head + b"\0" * (-len(head) % align))
        for i, (name, dims) in enumerate(tensors):
            data = get(name, dims).astype("<f2" if len(dims) > 1 else "<f4").tobytes()
            put(data + b"\0" * (-len(data) % align))
            if i % 40 == 0:
                print(f"MERGE {i}/{len(tensors)} {name}", flush=True)
    return sha.hexdigest()


def merge(adapter: Path, template: Path, out: Path, base: str) -> dict:
    import torch
    from huggingface_hub import snapshot_download
    from safetensors import safe_open

    cfg = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
    if cfg.get("use_rslora") or cfg.get("use_dora"):
        raise ValueError("rsLoRA / DoRA adapters are not supported")
    scale = cfg["lora_alpha"] / cfg["r"]
    root = Path(base) if Path(base).is_dir() else Path(snapshot_download(base, allow_patterns=["*.safetensors", "*.json"]))
    index = json.loads((root / "model.safetensors.index.json").read_text(encoding="utf-8"))["weight_map"]
    shards = {s: safe_open(str(root / s), framework="pt") for s in set(index.values())}
    lora = safe_open(str(adapter / "adapter_model.safetensors"), framework="pt")
    unused = set(lora.keys())
    head = read_header(template)
    dev = "cuda" if torch.cuda.is_available() and torch.cuda.mem_get_info()[0] > 2 * 2**30 else "cpu"

    def get(name, dims):
        hf = hf_name(name)
        w = shards[index[hf]].get_tensor(hf).float()
        if tuple(reversed(w.shape)) != tuple(dims):
            raise ValueError(f"{name}: template {dims}, base model {tuple(w.shape)}")
        a, b = lora_key(hf, "A"), lora_key(hf, "B")
        if a in unused:
            w = w.to(dev) + scale * (lora.get_tensor(b).float().to(dev) @ lora.get_tensor(a).float().to(dev))
            unused.difference_update((a, b))
            w = w.cpu()
        return w.numpy()

    tmp = out.with_suffix(".part")
    digest = write(tmp, head["kv"], head["tensors"], get)
    if unused:
        tmp.unlink()
        raise ValueError(f"{len(unused)} adapter tensors were not merged, e.g. {sorted(unused)[0]}")
    os.replace(tmp, out)
    return {"path": str(out), "tensors": len(head["tensors"]), "merged": len(lora.keys()) // 2, "scale": scale,
            "sha256": digest, "gb": round(out.stat().st_size / 2**30, 2)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--adapter", type=Path, required=True)
    ap.add_argument("--template", type=Path, required=True, help="a GGUF of the same architecture (Ollama's blob)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--base", default="Qwen/Qwen3-8B")
    a = ap.parse_args()
    print(json.dumps(merge(a.adapter, a.template, a.out, a.base)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
