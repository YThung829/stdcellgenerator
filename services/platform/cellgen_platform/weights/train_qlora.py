"""QLoRA fine-tuning of the local agent model on the per-turn SFT export.

Runs in the GPU environment (``CELLGEN_WEIGHTS_TRAIN_PYTHON``, by default
D:\\kns-core\\.venv-train), never in the platform's own venv:

    <train-python> train_qlora.py --data <export dir or data.jsonl> --out <models/weights/vN>
        [--base Qwen/Qwen3-8B] [--epochs 2] [--max-steps N] [--lr 2e-4] [--max-seq-len 6144]
        [--limit N] [--grad-accum 16] [--seed 1] [--dry-run]

Recipe (KNS, D:\\kns-core\\experiments\\ft_train.py): base in 4-bit nf4 with double
quantization and bf16 compute; LoRA r=16, alpha=32, dropout 0.05 on every linear
projection; AdamW, cosine schedule, 3% warmup, weight decay 0, gradient clip 1.0;
effective batch 16 (micro-batch 1 x 16 accumulation); 2 epochs; loss on the target
assistant turn only. The prompt is rendered with chat_format.render_prompt, the
same text Ollama's qwen3 template gives the served model.

Two changes for long agent prompts (system + 22 tool schemas alone are ~4.5k
tokens): logits are computed only at the target positions (a full 6k x 152k
logit matrix would not fit in 16 GB), and non-quantized weights stay in bf16
(no prepare_model_for_kbit_training fp32 upcast; gradient checkpointing is enabled
directly) and attention may use only the fused kernels: ~10 GB peak at 6k tokens. A prompt over --max-seq-len keeps
the system prompt and the task, drops the oldest turns in between, and then
shortens the longest remaining messages in the middle.

Writes <out>/adapter/, <out>/train_log.json (one row per optimizer step,
rewritten every step so the platform can show progress) and <out>/config.json.
Prints ``STEP i/N loss=...`` lines on stdout for the job registry.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chat_format import render_prompt, render_target  # noqa: E402

LORA_TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


def load_records(data: Path) -> tuple[list[dict], bytes]:
    path = data / "data.jsonl" if data.is_dir() else data
    raw = path.read_bytes()
    return [json.loads(x) for x in raw.decode("utf-8").splitlines() if x.strip()], raw


def _cut_middle(text: str, keep: int) -> str:
    if len(text) <= keep:
        return text
    half = max(1, keep // 2)
    return text[:half] + "\n...[truncated]...\n" + text[-half:]


def fit(tok, rec: dict, max_len: int) -> tuple[list[int], list[int], dict] | None:
    """Token ids and labels (-100 except on the target turn), shortened to max_len."""
    msgs = [dict(m) for m in rec["messages"]]
    tools = rec.get("tools")
    target = msgs.pop()
    t_ids = tok(render_target(target), add_special_tokens=False).input_ids
    if len(t_ids) > max_len // 2:
        return None
    info = {"dropped_messages": 0, "cut_messages": 0}

    def count(ms):
        return len(tok(render_prompt(ms, tools), add_special_tokens=False).input_ids)

    head = 0
    while head < len(msgs) and msgs[head]["role"] == "system":
        head += 1
    head = min(len(msgs), head + 1)                 # the system prompt(s) and the task message stay
    budget = max_len - len(t_ids)
    n = count(msgs)
    # Drop whole turns after the head, oldest first (an assistant turn with its tool results).
    while n > budget and len(msgs) > head + 1:
        j = head + 1
        while j < len(msgs) - 1 and msgs[j]["role"] == "tool":
            j += 1
        dropped = msgs[head:j] or [msgs[head]]
        del msgs[head:head + len(dropped)]
        info["dropped_messages"] += len(dropped)
        n = count(msgs)
    # Still too long: shorten the longest messages (not the system prompt).
    for _ in range(12):
        if n <= budget:
            break
        cands = [i for i, m in enumerate(msgs) if m["role"] != "system" and len(m.get("content") or "") > 400]
        if not cands:
            break
        i = max(cands, key=lambda k: len(msgs[k]["content"]))
        over = n - budget
        keep = max(300, len(msgs[i]["content"]) - int(over * 3.2) - 200)
        msgs[i] = {**msgs[i], "content": _cut_middle(msgs[i]["content"], keep)}
        info["cut_messages"] += 1
        n = count(msgs)
    if n > budget:
        return None
    p_ids = tok(render_prompt(msgs, tools), add_special_tokens=False).input_ids
    return p_ids + t_ids, [-100] * len(p_ids) + t_ids, info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--base", default="Qwen/Qwen3-8B")
    ap.add_argument("--epochs", type=float, default=2)
    ap.add_argument("--max-steps", type=int, default=0, help="0: as many as the epochs need")
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--max-seq-len", type=int, default=6144)
    ap.add_argument("--limit", type=int, default=0, help="use N records (seeded shuffle), 0: all")
    ap.add_argument("--grad-accum", type=int, default=16, help="effective batch (micro-batch is 1)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--lora-r", type=int, default=16)
    ap.add_argument("--lora-alpha", type=int, default=32)
    ap.add_argument("--lora-dropout", type=float, default=0.05)
    ap.add_argument("--dry-run", action="store_true", help="tokenize and report lengths; no GPU")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows, raw = load_records(Path(args.data))
    rng = random.Random(args.seed)
    order = list(range(len(rows)))
    rng.shuffle(order)
    if args.limit:
        order = order[:args.limit]
    rows = [rows[i] for i in order]

    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(args.base)
    enc, skipped, dropped, cut = [], 0, 0, 0
    for r in rows:
        got = fit(tok, r, args.max_seq_len)
        if got is None:
            skipped += 1
            continue
        ids, labels, info = got
        dropped += info["dropped_messages"]
        cut += info["cut_messages"]
        enc.append({"input_ids": ids, "labels": labels, "id": r.get("id")})
    lens = sorted(len(e["input_ids"]) for e in enc)
    data_info = {"records": len(rows), "used": len(enc), "skipped_too_long": skipped,
                 "messages_dropped": dropped, "messages_cut": cut,
                 "tokens": {"mean": round(sum(lens) / max(1, len(lens))), "max": lens[-1] if lens else 0,
                            "p50": lens[len(lens) // 2] if lens else 0},
                 "label_tokens": sum(sum(1 for x in e["labels"] if x != -100) for e in enc)}
    print("DATA " + json.dumps(data_info), flush=True)
    if args.dry_run or not enc:
        (out / "dry_run.json").write_text(json.dumps(data_info, indent=1), encoding="utf-8")
        return 0 if enc else 2

    import torch
    import torch.nn.functional as F
    from peft import LoraConfig, get_peft_model
    from torch.nn.attention import SDPBackend, sdpa_kernel
    from transformers import AutoModelForCausalLM, BitsAndBytesConfig, get_cosine_schedule_with_warmup, set_seed

    set_seed(args.seed)
    bf16 = torch.cuda.is_bf16_supported()
    cdt = torch.bfloat16 if bf16 else torch.float16
    q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                           bnb_4bit_compute_dtype=cdt)
    t_load = time.time()
    model = AutoModelForCausalLM.from_pretrained(args.base, quantization_config=q, dtype=cdt, device_map="cuda",
                                                 attn_implementation="sdpa")
    # Not prepare_model_for_kbit_training: it upcasts every non-quantized weight to fp32 (the
    # 152k-row embedding and LM head alone cost 2.4 GB more). Same gradient checkpointing.
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    lcfg = LoraConfig(r=args.lora_r, lora_alpha=args.lora_alpha, lora_dropout=args.lora_dropout,
                      task_type="CAUSAL_LM", target_modules=LORA_TARGETS)
    model = get_peft_model(model, lcfg)
    model.config.use_cache = False
    load_seconds = time.time() - t_load
    # transformers' loader warms the CUDA cache with one model-sized block; hand it back, or on
    # Windows the driver pages the training tensors out to shared system memory (10x slower).
    torch.cuda.empty_cache()
    print(f"LOADED in {load_seconds:.0f}s, allocated {torch.cuda.memory_allocated() / 2**30:.2f} GB, "
          f"reserved {torch.cuda.memory_reserved() / 2**30:.2f} GB", flush=True)
    core = model.get_base_model()
    params = [p for p in model.parameters() if p.requires_grad]
    n_train = sum(p.numel() for p in params)

    accum = max(1, args.grad_accum)
    steps_per_epoch = math.ceil(len(enc) / accum)
    total = args.max_steps or max(1, math.ceil(steps_per_epoch * args.epochs))
    warmup = max(1, round(0.03 * total))
    opt = torch.optim.AdamW(params, lr=args.lr, weight_decay=0.0)
    sched = get_cosine_schedule_with_warmup(opt, warmup, total)

    def stream():
        ep = 0
        while True:
            idx = list(range(len(enc)))
            random.Random(args.seed + ep).shuffle(idx)
            for i in idx:
                yield enc[i]
            ep += 1

    it = stream()
    memdebug = os.environ.get("CELLGEN_TRAIN_MEMDEBUG") == "1"
    log, t0, tokens_total = [], time.time(), 0
    torch.cuda.reset_peak_memory_stats()
    model.train()
    for step in range(1, total + 1):
        ts = time.time()
        batch = [next(it) for _ in range(accum)]
        n_lab = sum(sum(1 for x in b["labels"] if x != -100) for b in batch)
        loss_sum, toks = 0.0, 0
        # Fused attention only: PyTorch's math fallback builds the full T x T matrix (17 GB at 6k
        # tokens), which Windows would page to system memory instead of failing.
        with sdpa_kernel([SDPBackend.FLASH_ATTENTION, SDPBackend.EFFICIENT_ATTENTION,
                          SDPBackend.CUDNN_ATTENTION]):
            for b in batch:
                ids = torch.tensor([b["input_ids"]], device="cuda")
                lab = torch.tensor([b["labels"]], device="cuda")
                # one unpadded sequence: no mask, so attention is plain causal
                hid = core.model(input_ids=ids, use_cache=False).last_hidden_state
                tgt = lab[:, 1:]
                sel = tgt != -100
                head = core.lm_head
                logits = head(hid[:, :-1][sel].to(head.weight.dtype)).float()
                loss = F.cross_entropy(logits, tgt[sel], reduction="sum") / max(1, n_lab)
                if memdebug:
                    print(f"  fwd T={ids.shape[1]} alloc={torch.cuda.memory_allocated() / 2**30:.2f} "
                          f"peak={torch.cuda.max_memory_allocated() / 2**30:.2f} GB", flush=True)
                loss.backward()
                if memdebug:
                    print(f"  bwd alloc={torch.cuda.memory_allocated() / 2**30:.2f} "
                          f"peak={torch.cuda.max_memory_allocated() / 2**30:.2f} "
                          f"reserved={torch.cuda.memory_reserved() / 2**30:.2f} GB", flush=True)
                loss_sum += float(loss.detach())
                toks += ids.shape[1]
                del hid, logits, loss
        gnorm = float(torch.nn.utils.clip_grad_norm_(params, 1.0))
        opt.step()
        sched.step()
        opt.zero_grad(set_to_none=True)
        secs = time.time() - ts
        tokens_total += toks
        row = {"step": step, "loss": round(loss_sum, 5), "lr": sched.get_last_lr()[0], "grad_norm": round(gnorm, 4),
               "tokens": toks, "label_tokens": n_lab, "seconds": round(secs, 2),
               "tokens_per_sec": round(toks / max(secs, 1e-6), 1),
               "epoch": round(step * accum / len(enc), 3),
               "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2)}
        log.append(row)
        (out / "train_log.json").write_text(json.dumps(log, indent=0), encoding="utf-8")
        print(f"STEP {step}/{total} loss={row['loss']:.4f} lr={row['lr']:.2e} tok/s={row['tokens_per_sec']} "
              f"vram={row['peak_vram_gb']}GB", flush=True)
    train_seconds = time.time() - t0
    model.save_pretrained(out / "adapter")
    tok.save_pretrained(out / "adapter")
    cfg = {"base": args.base, "data": str(args.data), "data_sha256": hashlib.sha256(raw).hexdigest()[:16],
           "data_info": data_info, "seed": args.seed, "lr": args.lr, "epochs": args.epochs, "max_steps": args.max_steps,
           "steps": total, "warmup_steps": warmup, "max_seq_len": args.max_seq_len, "limit": args.limit,
           "batch": f"1x{accum}", "schedule": "cosine, warmup 3%", "optimizer": "AdamW, weight decay 0, clip 1.0",
           "lora": {"r": args.lora_r, "alpha": args.lora_alpha, "dropout": args.lora_dropout, "targets": LORA_TARGETS},
           "quant": f"nf4 double, {'bf16' if bf16 else 'fp16'} compute", "trainable_params": n_train,
           "loss": "target assistant turn only", "prompt_format": "ollama qwen3 template, think unset",
           "gpu": torch.cuda.get_device_name(), "load_seconds": round(load_seconds, 1),
           "train_seconds": round(train_seconds, 1), "tokens_trained": tokens_total,
           "tokens_per_sec": round(tokens_total / max(train_seconds, 1e-6), 1),
           "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2),
           "peak_vram_reserved_gb": round(torch.cuda.max_memory_reserved() / 2**30, 2),
           "first_loss": log[0]["loss"], "final_loss": log[-1]["loss"],
           "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (out / "config.json").write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    print("DONE " + json.dumps({k: cfg[k] for k in ("steps", "train_seconds", "tokens_per_sec", "peak_vram_gb",
                                                    "first_loss", "final_loss")}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
