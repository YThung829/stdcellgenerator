"""The prompt the model is trained on = the prompt Ollama serves it with.

Dependency-free on purpose: the training script (``train_qlora.py``, run in
the GPU environment), the fallback HF server and the platform's tests all
import this one file.

``render_prompt`` mirrors Ollama's ``qwen3`` chat template (the TEMPLATE of
``qwen3:8b``, copied to ``ollama_qwen3_template.txt``) with ``think`` unset,
which is how ``agent.ChatClient`` calls Ollama: no ``/no_think`` suffix, and
history rendered the way Ollama renders it (an assistant turn with content
shows only the content; each tool result is its own user turn).

``render_target`` is the one trained turn: an empty think block, optional
content, then Qwen3's native ``<tool_call>`` blocks, then ``<|im_end|>``.
Loss is on this turn only.
"""

from __future__ import annotations

import json
import re
import uuid

IM_START, IM_END = "<|im_start|>", "<|im_end|>"

TOOLS_HEADER = (
    "\n\n# Tools\n\nYou may call one or more functions to assist with the user query.\n\n"
    "You are provided with function signatures within <tools></tools> XML tags:\n<tools>")
TOOLS_FOOTER = (
    "\n</tools>\n\nFor each function call, return a json object with function name and arguments within "
    "<tool_call></tool_call> XML tags:\n<tool_call>\n{\"name\": <function-name>, \"arguments\": "
    "<args-json-object>}\n</tool_call>")

# Ollama parses a tool's JSON schema into Go structs and prints it back: keys
# it has no field for are dropped, the rest come out in struct order.
_PARAM_KEYS = ("type", "$defs", "items", "required", "properties")
_PROP_KEYS = ("anyOf", "type", "items", "description", "enum", "properties")


def go_json(value) -> str:
    """json.Marshal: compact, UTF-8 kept, and <, >, & escaped as Go does."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _prop(p):
    if not isinstance(p, dict):
        return p
    out = {}
    for k in _PROP_KEYS:
        if k not in p or p[k] in (None, "", []):
            continue
        v = p[k]
        if k == "anyOf":
            v = [_prop(x) for x in v]
        elif k == "items":
            v = _prop(v)
        elif k == "properties":
            v = {name: _prop(x) for name, x in v.items()}
        out[k] = v
    return out


def ollama_function_json(fn: dict) -> str:
    params = fn.get("parameters") or {}
    p = {}
    for k in _PARAM_KEYS:
        if k == "properties":
            p[k] = {name: _prop(x) for name, x in (params.get("properties") or {}).items()}
        elif k == "type":
            p[k] = params.get("type", "object")
        elif params.get(k):
            p[k] = params[k]
    return go_json({"name": fn.get("name", ""), "description": fn.get("description", ""), "parameters": p})


def _arguments(call: dict):
    args = (call.get("function") or {}).get("arguments")
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError:
            return args
    return args or {}


def _collate(messages: list[dict]) -> tuple[str, list[dict]]:
    """Ollama's collate(): system texts joined; consecutive same-role turns merged (not tool)."""
    system, out = [], []
    for m in messages:
        m = dict(m)
        if m["role"] == "system":
            system.append(m.get("content") or "")
        if out and out[-1]["role"] == m["role"] and m["role"] != "tool":
            out[-1] = {**out[-1], "content": (out[-1].get("content") or "") + "\n\n" + (m.get("content") or "")}
        else:
            out.append(m)
    return "\n\n".join(system), out


def render_prompt(messages: list[dict], tools: list[dict] | None = None) -> str:
    """The text Ollama's qwen3 template produces for these messages (think unset)."""
    system, msgs = _collate(messages)
    parts = []
    if system or tools:
        parts.append(f"{IM_START}system\n")
        if system:
            parts.append("\n" + system)
        if tools:
            parts.append(TOOLS_HEADER)
            for t in tools:
                fn = t.get("function", t)
                parts.append('\n{"type": "function", "function": ' + ollama_function_json(fn) + "}")
            parts.append(TOOLS_FOOTER)
        parts.append(f"{IM_END}\n")
    n = len(msgs)
    for i, m in enumerate(msgs):
        last = i == n - 1
        role = m["role"]
        content = m.get("content") or ""
        if role == "user":
            parts.append(f"{IM_START}user\n{content}{IM_END}\n")
        elif role == "assistant":
            parts.append(f"{IM_START}assistant\n")
            if content:
                parts.append(content)
            elif m.get("tool_calls"):
                parts.append("<tool_call>\n")
                for c in m["tool_calls"]:
                    name = (c.get("function") or {}).get("name", "")
                    args = _arguments(c)
                    parts.append('{"name": "' + name + '", "arguments": '
                                 + (go_json(args) if not isinstance(args, str) else args) + "}\n")
                parts.append("</tool_call>")
            if not last:
                parts.append(f"{IM_END}\n")
        elif role == "tool":
            parts.append(f"{IM_START}user\n<tool_response>\n{content}\n</tool_response>{IM_END}\n")
        if role != "assistant" and last:
            parts.append(f"{IM_START}assistant\n")
    return "".join(parts)


def render_target(message: dict, max_content: int = 400) -> str:
    """The trained assistant turn, in Qwen3's own output format, ending with <|im_end|>."""
    content = strip_think(message.get("content") or "")[:max_content].strip()
    out = "<think>\n\n</think>\n\n"
    if content:
        out += content
    blocks = []
    for c in message.get("tool_calls") or []:
        name = (c.get("function") or {}).get("name", "")
        args = _arguments(c)
        args_text = json.dumps(args, ensure_ascii=False) if not isinstance(args, str) else args
        blocks.append('<tool_call>\n{"name": "' + name + '", "arguments": ' + args_text + "}\n</tool_call>")
    if blocks:
        out += ("\n" if content else "") + "\n".join(blocks)
    return out + IM_END


def strip_think(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    if "</think>" in text:                       # an unterminated opening tag was cut off
        text = text.split("</think>")[-1]
    return text.strip()


_CALL = re.compile(r"<tool_call>\s*(.*?)\s*(?:</tool_call>|$)", re.DOTALL)


def parse_tool_calls(text: str) -> dict:
    """A generated reply -> an OpenAI-shaped assistant message (content + tool_calls)."""
    body = strip_think(text).replace(IM_END, "")
    calls = []
    for raw in _CALL.findall(body):
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or "name" not in obj:
            continue
        args = obj.get("arguments") or {}
        calls.append({"id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                      "function": {"name": obj["name"],
                                   "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)}})
    content = _CALL.sub("", body).strip()
    out = {"role": "assistant", "content": content}
    if calls:
        out["tool_calls"] = calls
    return out
