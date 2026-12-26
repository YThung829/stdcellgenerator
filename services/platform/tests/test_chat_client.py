import json

import httpx

from cellgen_platform.agent import ChatClient


class Resp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_ollama_native_api_carries_num_ctx_and_maps_tool_calls(monkeypatch):
    sent = {}

    def post(url, json=None, timeout=None, headers=None):
        sent.update(url=url, body=json)
        return Resp({"message": {"content": "", "tool_calls": [{"function": {"name": "solve_full", "arguments": {}}}]},
                     "prompt_eval_count": 3000, "eval_count": 20})

    monkeypatch.setattr(httpx, "post", post)
    c = ChatClient("http://localhost:11434/v1", "qwen3:8b", num_ctx=16384)
    history = [{"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "query_state", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "query_state", "content": "{}"}]
    out = c.chat(history, tools=[{"type": "function", "function": {"name": "solve_full"}}])
    assert sent["url"] == "http://localhost:11434/api/chat"
    assert sent["body"]["options"]["num_ctx"] == 16384
    assert sent["body"]["messages"][0]["tool_calls"][0]["function"]["arguments"] == {}
    assert sent["body"]["messages"][1]["tool_name"] == "query_state"
    assert out["tool_calls"][0]["function"]["name"] == "solve_full"
    assert json.loads(out["tool_calls"][0]["function"]["arguments"]) == {}
    assert c.last_usage["prompt_tokens"] == 3000


def test_other_servers_stay_on_the_openai_api(monkeypatch):
    c = ChatClient("http://gpu-box:8000/v1", "m", num_ctx=16384)
    assert c.ollama_root is None


def _ollama(monkeypatch, replies):
    sent = []

    def post(url, json=None, timeout=None, headers=None):
        sent.append(json)
        return Resp(replies.pop(0))

    monkeypatch.setattr(httpx, "post", post)
    return sent


def test_a_reply_that_never_ends_is_cut_and_asked_again_without_thinking(monkeypatch):
    """Four of the night's reflections thought for 10 minutes, until the HTTP timeout."""
    sent = _ollama(monkeypatch, [{"message": {"content": "", "thinking": "hmm " * 9}, "done_reason": "length"},
                                 {"message": {"content": '{"a": 1}'}, "done_reason": "stop"}])
    c = ChatClient("http://localhost:11434/v1", "qwen3:8b", num_ctx=16384, max_tokens=8192)
    assert c.complete("reflect") == '{"a": 1}'
    assert [b["options"]["num_predict"] for b in sent] == [8192, 8192]
    assert "think" not in sent[0] and sent[1]["think"] is False
    assert c.last_usage["truncated"] is False


def test_a_normal_reply_is_asked_once(monkeypatch):
    sent = _ollama(monkeypatch, [{"message": {"content": "ok"}, "done_reason": "stop"}])
    assert ChatClient("http://localhost:11434/v1", "m", num_ctx=16384, max_tokens=8192).complete("x") == "ok"
    assert len(sent) == 1


def test_the_platform_limits_replies_and_reflects_with_the_base_model(platform):
    assert platform.chat_client().max_tokens == platform.settings.llm_max_tokens == 8192
    w = platform.weights
    v = w.create(name="a", base="b")["version"]
    w.update(v, status="candidate", ollama_model="cellgen-ft-" + v)
    w.activate(v)
    assert platform.chat_client().model == "cellgen-ft-" + v
    assert platform.reflect_client().model == platform.settings.llm_model
