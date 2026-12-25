"""Fallback server: the nf4 base + LoRA adapter behind an OpenAI-compatible endpoint (port 8011).

    <train-python> hf_server.py --base Qwen/Qwen3-8B --adapter <models/weights/vN/adapter>
        [--name cellgen-ft-vN] [--port 8011] [--max-new-tokens 512] [--num-ctx 16384]

Only for when the Ollama path (serve.serve_ollama) is unavailable. Stdlib HTTP
(no FastAPI in the GPU env); one request at a time; greedy decoding. Prompts are
rendered with chat_format.render_prompt -- the text the model was trained on --
and ``<tool_call>`` blocks in the reply are returned as OpenAI ``tool_calls``,
so ``agent.ChatClient`` (OpenAI path, since the URL is not :11434) works as is.

    GET  /v1/models            -> {"data": [{"id": name}]}
    POST /v1/chat/completions  -> {"choices": [{"message": {...}}], "usage": {...}}
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chat_format import parse_tool_calls, render_prompt  # noqa: E402


class Model:
    def __init__(self, base: str, adapter: str | None, num_ctx: int, max_new: int):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
        self.torch = torch
        self.tok = AutoTokenizer.from_pretrained(adapter or base)
        q = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                               bnb_4bit_compute_dtype=torch.bfloat16)
        m = AutoModelForCausalLM.from_pretrained(base, quantization_config=q, dtype=torch.bfloat16, device_map="cuda")
        if adapter:
            from peft import PeftModel
            m = PeftModel.from_pretrained(m, adapter)
        self.net = m.eval()
        torch.cuda.empty_cache()
        self.num_ctx, self.max_new = num_ctx, max_new
        self.lock = threading.Lock()

    def chat(self, messages: list[dict], tools: list[dict] | None, max_new: int | None = None) -> tuple[dict, dict]:
        torch = self.torch
        prompt = render_prompt(messages, tools)
        ids = self.tok(prompt, return_tensors="pt", add_special_tokens=False).input_ids[:, -self.num_ctx:].to("cuda")
        stop = [self.tok.convert_tokens_to_ids(t) for t in ("<|im_end|>", "<|im_start|>")]
        with self.lock, torch.no_grad():
            out = self.net.generate(ids, max_new_tokens=max_new or self.max_new, do_sample=False,
                                    eos_token_id=stop, pad_token_id=self.tok.eos_token_id)
        text = self.tok.decode(out[0, ids.shape[1]:], skip_special_tokens=False)
        msg = parse_tool_calls(text.split("<|im_end|>")[0])
        return msg, {"prompt_tokens": int(ids.shape[1]), "completion_tokens": int(out.shape[1] - ids.shape[1])}


def make_handler(model: Model, name: str):
    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, obj: dict):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.rstrip("/") in ("/v1/models", "/models"):
                return self._send(200, {"object": "list", "data": [{"id": name, "object": "model"}]})
            if self.path.rstrip("/") in ("", "/health"):
                return self._send(200, {"ok": True, "model": name})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path.rstrip("/") not in ("/v1/chat/completions", "/chat/completions"):
                return self._send(404, {"error": "not found"})
            try:
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                t = time.time()
                msg, usage = model.chat(req.get("messages") or [], req.get("tools"), req.get("max_tokens"))
                usage["seconds"] = round(time.time() - t, 2)
                finish = "tool_calls" if msg.get("tool_calls") else "stop"
                self._send(200, {"id": f"chatcmpl-{int(t * 1000)}", "object": "chat.completion", "model": name,
                                 "choices": [{"index": 0, "message": msg, "finish_reason": finish}], "usage": usage})
            except Exception as exc:  # a bad request must not kill the server
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    return H


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="Qwen/Qwen3-8B")
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--name", default="cellgen-ft")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8011)
    ap.add_argument("--num-ctx", type=int, default=16384)
    ap.add_argument("--max-new-tokens", type=int, default=512)
    a = ap.parse_args()
    model = Model(a.base, a.adapter, a.num_ctx, a.max_new_tokens)
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(model, a.name))
    print(f"READY http://{a.host}:{a.port}/v1 model={a.name}", flush=True)
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
