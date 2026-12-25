"""Serve a fine-tuned version so the unchanged ``agent.ChatClient`` can call it.

Preferred path, Ollama: ``merge_gguf.py`` (run with the training Python) writes
the merged fp16 model as a GGUF, ``ollama create --quantize q4_K_M`` turns it
into ``cellgen-ft-<version>`` with the TEMPLATE and PARAMETERs of ``qwen3:8b``,
and the 16 GB intermediate file is deleted. Tool calls are then parsed by
Ollama exactly as for the base model. (Ollama 0.20.7 can neither import Qwen3
safetensors nor run a LoRA on top of qwen3; see merge_gguf.py.)

Fallback, ``hf``: ``hf_server.py`` (transformers + peft, nf4 base + adapter) in
the training environment, OpenAI-compatible on port 8011.

Either way ``verify_tool_call`` makes one real chat call and checks that the
reply carries a parsed tool call.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATE_FILE = HERE / "ollama_qwen3_template.txt"
# qwen3:8b's own PARAMETERs (``ollama show qwen3:8b --modelfile``).
PARAMETERS = [("stop", "<|im_start|>"), ("stop", "<|im_end|>"), ("temperature", "0.6"), ("top_k", "20"),
              ("top_p", "0.95"), ("repeat_penalty", "1")]


def ollama_name(version: str) -> str:
    return f"cellgen-ft-{version}".lower()


def modelfile_text(gguf: Path, template: str | None = None) -> str:
    template = template if template is not None else TEMPLATE_FILE.read_text(encoding="utf-8")
    lines = [f"FROM {gguf}", f'TEMPLATE """{template}"""']
    lines += [f"PARAMETER {k} {v}" for k, v in PARAMETERS]
    return "\n".join(lines) + "\n"


def free_gb(path: Path) -> float:
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(p).free / 2**30


def _run(run, cmd: list[str], log, what: str) -> str:
    log(f"$ {' '.join(cmd)}")
    r = run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    text = (r.stdout or "") + (r.stderr or "")
    if r.returncode != 0:
        raise RuntimeError(f"{what} 失敗：{text.strip()[-600:]}")
    log(text[-1500:])
    return r.stdout or ""


def base_blob(base_ollama: str, *, ollama: str = "ollama", run=None, log=lambda *_: None) -> Path:
    """The GGUF file behind an Ollama model (the FROM line of its Modelfile)."""
    text = _run(run or subprocess.run, [ollama, "show", base_ollama, "--modelfile"], log, f"ollama show {base_ollama}")
    for line in text.splitlines():
        if line.startswith("FROM ") and "blobs" in line:
            return Path(line[5:].strip())
    raise RuntimeError(f"找不到 {base_ollama} 的 GGUF 檔，請先執行 ollama pull {base_ollama}")


def drop_import_leftovers(blobs: Path, merged_sha: str | None, before: set[str]) -> list[str]:
    """``ollama create --quantize`` (0.20.7) keeps the 16 GB fp16 upload and a 5 GB temp file until the
    Ollama server restarts. Remove only what this import made: the blob with our merged file's sha256,
    if no model refers to it, and quantizer temp files that were not there before."""
    gone = []
    old = [p for p in blobs.glob("Q4_K_M*") if p.name[6:].isdigit() and p.name not in before]
    if merged_sha:
        manifests = blobs.parent / "manifests"
        used = any(merged_sha in f.read_text(encoding="utf-8", errors="replace")
                   for f in manifests.rglob("*") if f.is_file())
        if not used:
            old.append(blobs / f"sha256-{merged_sha}")
    for p in old:
        try:
            p.unlink()
            gone.append(p.name)
        except OSError:
            pass                                       # still open, or already gone
    return gone


def merged_sha256(output: str) -> str | None:
    """The sha256 on merge_gguf.py's last output line."""
    try:
        sha = json.loads(output.strip().splitlines()[-1])["sha256"]
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    return sha if isinstance(sha, str) and len(sha) == 64 else None


def serve_ollama(version: str, version_dir: Path, *, train_python: str, base: str = "Qwen/Qwen3-8B",
                 base_ollama: str = "qwen3:8b", ollama: str = "ollama", run=None, log=print) -> dict:
    """adapter/ -> merged fp16 GGUF -> ``ollama create --quantize q4_K_M``; the merged file is deleted."""
    run = run or subprocess.run
    version_dir = Path(version_dir)
    adapter = version_dir / "adapter"
    if not (adapter / "adapter_model.safetensors").is_file():
        raise FileNotFoundError(f"{version} 沒有訓練好的 adapter：{adapter}")
    blob = base_blob(base_ollama, ollama=ollama, run=run, log=log)
    # The merged file here, then Ollama's copy of it plus the quantized model next to its blobs.
    for path, need in ((version_dir, 18), (blob.parent, 23)):
        if (free := free_gb(path)) < need:
            raise RuntimeError(f"磁碟空間不足：{path} 剩 {free:.0f} GB，需要 {need} GB")
    merged, modelfile = version_dir / "merged-f16.gguf", version_dir / "Modelfile"
    name = ollama_name(version)
    before, sha = {p.name for p in blob.parent.glob("Q4_K_M*")}, None
    try:
        text = _run(run, [train_python, "-I", str(HERE / "merge_gguf.py"), "--adapter", str(adapter), "--template", str(blob),
                   "--out", str(merged), "--base", base], log, "合併 adapter")
        sha = merged_sha256(text)
        modelfile.write_text(modelfile_text(merged), encoding="utf-8")
        _run(run, [ollama, "create", name, "--quantize", "q4_K_M", "-f", str(modelfile)], log, "ollama create")
    finally:
        merged.unlink(missing_ok=True)
        merged.with_suffix(".part").unlink(missing_ok=True)
        drop_import_leftovers(blob.parent, sha, before)
    return {"method": "ollama", "ollama_model": name, "modelfile": str(modelfile), "serve_url": None}


def start_hf_server(version: str, version_dir: Path, *, train_python: str, base: str, port: int = 8011,
                    popen=None) -> dict:
    """Fallback: start hf_server.py in the training env; returns once it answers /v1/models."""
    import httpx

    log = open(Path(version_dir) / "hf_server.log", "a", encoding="utf-8")
    name = ollama_name(version)
    proc = (popen or subprocess.Popen)([train_python, "-I", str(HERE / "hf_server.py"), "--base", base,
                  "--adapter", str(Path(version_dir) / "adapter"), "--name", name, "--port", str(port)],
                 stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}/v1"
    for _ in range(180):
        if proc.poll() is not None:
            raise RuntimeError(f"hf_server 結束了（exit {proc.returncode}），請看 hf_server.log")
        try:
            if httpx.get(f"{url}/models", timeout=2).status_code == 200:
                return {"method": "hf", "ollama_model": name, "serve_url": url, "pid": proc.pid}
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError("hf_server 沒有在 6 分鐘內就緒")


def verify_tool_call(client, task: str = "Reach a verified layout of INV_X1 on FinFET_4T_SH with the lowest objective.",
                     situation: str = "Cell INV_X1 on FinFET_4T_SH\nNot solved yet.") -> dict:
    """One real chat call with the agent's system prompt and tools; did a tool call come back parsed?"""
    from cellgen_platform import actions as A
    from cellgen_platform.agent import SYSTEM_PROMPT

    msgs = [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Task: {task}\n\nCurrent situation:\n{situation}"}]
    t = time.time()
    reply = client.chat(msgs, A.tool_schemas())
    calls = reply.get("tool_calls") or []
    names = [c["function"]["name"] for c in calls]
    args_ok = True
    for c in calls:
        try:
            a = c["function"].get("arguments")
            json.loads(a) if isinstance(a, str) else a
        except Exception:
            args_ok = False
    return {"tool_calls_parsed": bool(calls) and args_ok, "tools_called": names,
            "content": (reply.get("content") or "")[:300], "seconds": round(time.time() - t, 1),
            "usage": getattr(client, "last_usage", {}) or {}}

