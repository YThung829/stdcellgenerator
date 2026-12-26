"""Weight tier (F7): SFT export, registry, endpoints, chat_client routing -- no GPU, no training env.

Subprocesses (train_qlora.py, merge_gguf.py, ollama) are replaced by fakes;
the training script's prompt fitting is tested with a toy tokenizer.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cellgen_platform import datasets as D
from cellgen_platform.weights import chat_format as CF
from cellgen_platform.weights import registry
from cellgen_platform.weights import merge_gguf as MG

PRESET = "FinFET_4T_SH"


class ScriptLLM:
    model = "fake"

    def __init__(self, calls):
        self.calls = list(calls)

    def chat(self, messages, tools=None, temperature=0.3, **kw):
        if not self.calls:
            return {"content": "done", "tool_calls": None}
        name, args = self.calls.pop(0)
        return {"content": "", "tool_calls": [{"id": f"c{len(self.calls)}", "type": "function",
                                               "function": {"name": name, "arguments": json.dumps(args)}}]}


GOOD = [("solve_full", {}), ("set_objective_weights", {"via_cost": 1}), ("solve_full", {}),
        ("finish", {"outcome": "success", "summary": "via cost 1 helps"})]
# a call the service rejects, a step that loses feasibility, then the fix: two recovery targets
RECOVER = [("solve_full", {}), ("no_such_tool", {}), ("set_objective_weights", {"via_cost": 1}),
           ("solve_full", {}), ("set_objective_weights", {"metal_cost": 9}), ("solve_full", {}),
           ("set_objective_weights", {"metal_cost": 1}), ("solve_full", {}),
           ("finish", {"outcome": "success", "summary": "ok"})]


def run_agent(p, calls, *, split="train", confidential=False, tags=None):
    from cellgen_platform.agent import LocalAgent

    eid = p.service.create_episode(task="improve INV_X1", operator="local_model",
                                   config={"cell": "INV_X1", "preset": PRESET},
                                   split=split, confidential=confidential, tags=tags)["id"]
    LocalAgent(p.service, p.knowledge, p.predictor, ScriptLLM(calls), max_steps=20).run(eid, "improve INV_X1")
    return eid


@pytest.fixture(autouse=True)
def no_real_ollama(monkeypatch):
    """train() unloads the platform's models from Ollama first; tests must not touch the real one."""
    monkeypatch.setattr("cellgen_platform.weights.WeightsTier.free_vram", lambda self: [])


@pytest.fixture
def client(platform):
    from cellgen_platform.router import root_router, router

    app = FastAPI()
    app.include_router(router)
    app.include_router(root_router)
    app.state.platform = platform
    return TestClient(app)


# ------------------------------------------------------------------ export
def test_export_filters_and_structure(platform, tmp_path):
    p = platform
    good = run_agent(p, GOOD)
    rec = run_agent(p, RECOVER)
    test_ep = run_agent(p, GOOD, split="test")
    secret = run_agent(p, GOOD, confidential=True)
    probe = run_agent(p, GOOD, tags=["probe", "precision"])
    # A briefing that quotes the confidential and the test episode by id must be scrubbed.
    first_user = p.db.one("SELECT id, content FROM messages WHERE episode_id=? AND role='user' ORDER BY seq", (good,))
    p.db.execute("UPDATE messages SET content=? WHERE id=?", (
        first_user["content"] + f"\nSimilar case {secret} (INV_X1, success): solve_full\n"
        f"Similar case {test_ep} (INV_X1, success): solve_full\nkeep this line", first_user["id"]))

    man = D.export_sft(p.service, tmp_path / "sft", name="t1", include_recovery=True)
    rows = [json.loads(x) for x in Path(man["path"]).read_text(encoding="utf-8").splitlines()]
    text = Path(man["path"]).read_text(encoding="utf-8")
    assert man["records"] == len(rows) > 0
    eps = {r["episode_id"] for r in rows}
    assert good in eps and rec in eps
    for bad in (test_ep, secret, probe):
        assert bad not in eps and bad not in text
    assert "keep this line" in text and man["scrubbed"]["messages_redacted"] >= 1
    # loss-on-last-turn structure: context + exactly one target assistant turn with a tool call
    for r in rows:
        assert r["messages"][0]["role"] == "system" and r["messages"][-1]["role"] == "assistant"
        assert r["messages"][-1]["tool_calls"] and r["tools"] and r["kind"] in ("action", "finish", "query", "recovery")
        assert r["messages"][-2]["role"] in ("user", "tool")
    kinds = {r["kind"] for r in rows if r["episode_id"] == good}
    assert {"action", "finish"} <= kinds
    # recovery: the target right after the rejected call / the INFEASIBLE step, with the mistake in context
    recs = [r for r in rows if r["kind"] == "recovery"]
    assert len(recs) >= 2 and all(r["episode_id"] == rec for r in recs)
    assert any("error" in r["messages"][-2]["content"] for r in recs)
    assert any('"status": "INFEASIBLE"' in r["messages"][-2]["content"] for r in recs)
    # the harmful step (metal_cost 9 + its INFEASIBLE solve) is never a target
    targets = [json.loads(r["messages"][-1]["tool_calls"][0]["function"]["arguments"]) for r in rows]
    assert {"metal_cost": 9} not in targets
    manifest = json.loads((tmp_path / "sft" / "t1" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["episodes"]["skipped"].get("confidential") == 1
    assert manifest["episodes"]["skipped"].get("split:test") == 1
    assert manifest["episodes"]["skipped"].get("probe_or_replay") == 1
    assert len(manifest["episode_ids_sha256"]) == 64 and manifest["filters"]["include_recovery"] is True

    no_rec = D.export_sft(p.service, tmp_path / "sft", name="t2", include_recovery=False)
    assert no_rec["records"] == man["records"] - len(recs)
    assert no_rec["counts"]["by_kind"].get("recovery") is None


def test_synthesized_dialogue_for_episodes_without_chat(platform, tmp_path):
    svc = platform.service
    eid = svc.create_episode(task="t", operator="cloud_model", config={"cell": "INV_X1", "preset": PRESET})["id"]
    svc.execute(eid, "solve_full", {}, "cloud_model", note="baseline")
    svc.execute(eid, "finish", {"outcome": "success", "summary": "s"}, "cloud_model")
    rows, stats = D.sft_turn_records(svc)
    mine = [r for r in rows if r["episode_id"] == eid]
    assert [r["kind"] for r in mine] == ["action", "finish"] and all(r["source"] == "synth" for r in mine)
    assert mine[1]["messages"][-2]["role"] == "tool" and "OPTIMAL" in mine[1]["messages"][-2]["content"]


# ------------------------------------------------------------------ prompt format
def test_render_prompt_matches_ollama_qwen3_template():
    msgs = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": "a", "type": "function", "function": {"name": "solve_full", "arguments": '{"seed": 1}'}}]},
            {"role": "tool", "tool_call_id": "a", "name": "solve_full", "content": "{\"ok\": true}"}]
    tools = [{"type": "function", "function": {"name": "f", "description": "d <x>",
                                               "parameters": {"type": "object", "properties": {
                                                   "a": {"type": "integer", "title": "A", "default": 1}},
                                                   "required": ["a"]}}}]
    out = CF.render_prompt(msgs, tools)
    assert out == (
        "<|im_start|>system\n\nSYS\n\n# Tools\n\nYou may call one or more functions to assist with the user query."
        "\n\nYou are provided with function signatures within <tools></tools> XML tags:\n<tools>\n"
        '{"type": "function", "function": {"name":"f","description":"d \\u003cx\\u003e","parameters":'
        '{"type":"object","required":["a"],"properties":{"a":{"type":"integer"}}}}}\n</tools>\n\n'
        "For each function call, return a json object with function name and arguments within "
        "<tool_call></tool_call> XML tags:\n<tool_call>\n{\"name\": <function-name>, \"arguments\": "
        "<args-json-object>}\n</tool_call><|im_end|>\n"
        "<|im_start|>user\nhi<|im_end|>\n"
        "<|im_start|>assistant\n<tool_call>\n{\"name\": \"solve_full\", \"arguments\": {\"seed\":1}}\n</tool_call>"
        "<|im_end|>\n<|im_start|>user\n<tool_response>\n{\"ok\": true}\n</tool_response><|im_end|>\n"
        "<|im_start|>assistant\n")
    target = CF.render_target({"role": "assistant", "content": "", "tool_calls": msgs[2]["tool_calls"]})
    assert target == ('<think>\n\n</think>\n\n<tool_call>\n{"name": "solve_full", "arguments": {"seed": 1}}\n'
                      "</tool_call><|im_end|>")
    parsed = CF.parse_tool_calls(target)
    assert parsed["tool_calls"][0]["function"]["name"] == "solve_full"
    assert json.loads(parsed["tool_calls"][0]["function"]["arguments"]) == {"seed": 1} and parsed["content"] == ""


def _load_train_script():
    path = Path(CF.__file__).with_name("train_qlora.py")
    spec = importlib.util.spec_from_file_location("train_qlora_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    spec.loader.exec_module(mod)
    return mod


class ToyTok:
    """One token per character: enough to test length budgeting."""

    def __call__(self, text, add_special_tokens=False):
        return type("E", (), {"input_ids": [ord(c) % 1000 for c in text]})()


def test_train_fit_keeps_system_and_task_and_masks_the_prompt():
    T = _load_train_script()
    msgs = [{"role": "system", "content": "S" * 200}, {"role": "user", "content": "TASK"}]
    for i in range(12):
        msgs += [{"role": "assistant", "content": "", "tool_calls": [
                    {"id": f"c{i}", "type": "function", "function": {"name": "solve_full", "arguments": "{}"}}]},
                 {"role": "tool", "tool_call_id": f"c{i}", "name": "solve_full", "content": f"R{i}" + "x" * 300}]
    msgs.append({"role": "assistant", "content": "", "tool_calls": [
        {"id": "z", "type": "function", "function": {"name": "finish", "arguments": '{"outcome": "success"}'}}]})
    ids, labels, info = T.fit(ToyTok(), {"messages": msgs, "tools": []}, 1500)
    assert len(ids) <= 1500 and info["dropped_messages"] > 0
    text = "".join(chr(i) for i in ids)
    assert "S" * 200 in text and "TASK" in text and "R11" in text and "R0x" not in text
    n_target = len(CF.render_target(msgs[-1]))
    assert labels[-n_target:] == ids[-n_target:] and all(x == -100 for x in labels[:-n_target])


def test_merged_gguf_keeps_the_template_header_and_replaces_the_tensors(tmp_path):
    np = pytest.importorskip("numpy")
    assert MG.hf_name("blk.3.ffn_up.weight") == "model.layers.3.mlp.up_proj.weight"
    assert MG.hf_name("output.weight") == "lm_head.weight"
    assert MG.lora_key("model.layers.0.self_attn.o_proj.weight", "B") == \
        "base_model.model.model.layers.0.self_attn.o_proj.lora_B.weight"
    with pytest.raises(ValueError):
        MG.hf_name("blk.0.mystery.weight")
    s = MG._string
    kv = {"general.architecture": s("general.architecture") + b"\x08\0\0\0" + s("qwen3"),
          "general.file_type": s("general.file_type") + b"\x04\0\0\0\x0f\0\0\0",
          "tokenizer.ggml.tokens": s("tokenizer.ggml.tokens") + b"\x09\0\0\0\x08\0\0\0"
          + (2).to_bytes(8, "little") + s("a") + s("字")}
    tensors = [("blk.0.attn_q.weight", (3, 2)), ("output_norm.weight", (3,))]
    data = {"blk.0.attn_q.weight": np.arange(6).reshape(2, 3) / 4, "output_norm.weight": np.array([1.0, 2.0, 0.1])}
    out = tmp_path / "m.gguf"
    MG.write(out, kv, tensors, lambda n, d: data[n])
    got = MG.read_header(out)
    assert got["tensors"] == tensors and got["kv"]["tokenizer.ggml.tokens"] == kv["tokenizer.ggml.tokens"]
    assert got["kv"]["general.file_type"][-4:] == b"\x01\0\0\0"          # fp16, so Ollama will quantize it
    raw = out.read_bytes()
    assert len(raw) % 32 == 0
    assert np.frombuffer(raw[-64:-52], "<f2").reshape(2, 3).tolist() == data["blk.0.attn_q.weight"].tolist()
    assert np.allclose(np.frombuffer(raw[-32:-20], "<f4"), data["output_norm.weight"])


def test_import_leftovers_go_but_only_our_own(tmp_path):
    from cellgen_platform.weights import serve as S

    blobs, man = tmp_path / "blobs", tmp_path / "manifests" / "library"
    blobs.mkdir(), man.mkdir(parents=True)
    ours, used, other = "a" * 64, "b" * 64, "c" * 64
    for n in (f"sha256-{ours}", f"sha256-{used}", f"sha256-{other}", "Q4_K_M11", "Q4_K_M22"):
        (blobs / n).write_bytes(b"x")
    (man / "latest").write_text(json.dumps({"layers": [{"digest": "sha256:" + used}]}), encoding="utf-8")
    assert sorted(S.drop_import_leftovers(blobs, ours, {"Q4_K_M11"})) == ["Q4_K_M22", f"sha256-{ours}"]
    assert S.drop_import_leftovers(blobs, used, {"Q4_K_M11"}) == []       # a model still refers to it
    assert sorted(p.name for p in blobs.iterdir()) == ["Q4_K_M11", f"sha256-{used}", f"sha256-{other}"]
    assert S.merged_sha256("MERGE 0/3 x\n" + json.dumps({"sha256": ours})) == ours
    assert S.merged_sha256("ok") is None


# ------------------------------------------------------------------ registry + routing
def test_registry_lifecycle_and_chat_client_routing(platform):
    w = registry(platform)
    assert registry(platform) is w and platform.weights is w
    assert w.list() == [] and w.active_model() is None
    v1 = w.create(name="a", base="Qwen/Qwen3-8B")["version"]
    v2 = w.create(name="b", base="Qwen/Qwen3-8B")["version"]
    assert (v1, v2) == ("v1", "v2")
    with pytest.raises(ValueError):
        w.activate(v1)                                   # not served yet
    w.update(v1, status="candidate", ollama_model="cellgen-ft-v1")
    assert platform.chat_client().model == platform.settings.llm_model
    w.activate(v1)
    assert w.active_model() == "cellgen-ft-v1" and w.get(v1)["status"] == "active"
    assert [r["active"] for r in w.list() if r["version"] == v1] == [True]
    c = platform.chat_client()
    assert c.model == "cellgen-ft-v1" and c.base_url == platform.settings.llm_base_url
    assert platform.chat_client("qwen3:8b").model == "qwen3:8b"     # an explicit model wins
    # a version on the fallback HF server routes to its URL
    w.update(v2, status="candidate", ollama_model="cellgen-ft-v2", serve_url="http://127.0.0.1:8011/v1")
    w.activate(v2)
    c = platform.chat_client()
    assert (c.model, c.base_url, c.ollama_root) == ("cellgen-ft-v2", "http://127.0.0.1:8011/v1", None)
    assert w.get(v1)["status"] == "promoted"
    assert w.deactivate() == v2 and w.active_model() is None
    assert platform.chat_client().model == platform.settings.llm_model


def test_evaluate_records_gate_decision(platform):
    from cellgen_platform import promotions
    from cellgen_platform.weights import evaluate

    run_agent(platform, GOOD, split="test")              # a held-out task to evaluate on
    w = registry(platform)
    v = w.create(name="c", base="b")["version"]
    w.update(v, status="candidate", ollama_model="cellgen-ft-" + v)
    out = evaluate(platform, v, n=1, client_factory=lambda model: ScriptLLM(GOOD))
    assert out["decision"] == "promoted" and out["metrics"]["success"] == {"base": 1, "candidate": 1}
    row = promotions.recent(platform.db, kind="weights")[0]
    assert row["subject"] == v and row["decision"] == "promoted"
    assert w.get(v)["status"] == "promoted" and w.get(v)["eval"]["n"] == 1
    bad = w.create(name="d", base="b")["version"]
    w.update(bad, status="candidate", ollama_model="cellgen-ft-" + bad)
    out = evaluate(platform, bad, n=1, client_factory=lambda m: ScriptLLM(GOOD if m == platform.settings.llm_model
                                                                          else [("solve_full", {"time_limit": 0})]))
    assert out["decision"] == "rejected" and w.get(bad)["status"] == "rejected"
    # nobody solves anything: "no worse than the base" must not promote it
    none = w.create(name="e", base="b")["version"]
    w.update(none, status="candidate", ollama_model="cellgen-ft-" + none)
    out = evaluate(platform, none, n=1, client_factory=lambda m: ScriptLLM([]))
    assert out["metrics"]["success"] == {"base": 0, "candidate": 0} and out["decision"] == "rejected"


def test_evaluate_counts_a_verified_layout_the_model_gave_up_on(platform):
    """v2 was promoted because its own 17287 and the base's 5049 were both scored as failures."""
    from cellgen_platform.weights import evaluate

    run_agent(platform, GOOD, split="test")
    w = registry(platform)
    v = w.create(name="g", base="b")["version"]
    w.update(v, status="candidate", ollama_model="cellgen-ft-" + v)
    gave_up = [("set_objective_weights", {"via_cost": 1}), ("solve_full", {}), ("finish", {"outcome": "abandoned"})]
    worse = [("solve_full", {}), ("finish", {"outcome": "success"})]
    out = evaluate(platform, v, n=1, client_factory=lambda m: ScriptLLM(
        gave_up if m == platform.settings.llm_model else worse))
    assert out["metrics"]["success"] == {"base": 1, "candidate": 1}
    assert out["metrics"]["paired"]["losses"] == 1 and out["decision"] == "rejected"

    # The server failing after a verified layout does not lose the layout either.
    class Dies(ScriptLLM):
        def chat(self, *a, **kw):
            if not self.calls:
                raise RuntimeError("server down")
            return super().chat(*a, **kw)
    out = evaluate(platform, v, n=1, client_factory=lambda m: Dies([("solve_full", {})]))
    assert out["metrics"]["success"] == {"base": 1, "candidate": 1}


def test_evaluate_skips_cells_the_version_was_trained_on(platform):
    from cellgen_platform.weights import evaluate

    run_agent(platform, GOOD)                            # trained on INV_X1 ...
    run_agent(platform, GOOD, split="test")              # ... and the only test task is INV_X1 too
    w = registry(platform)
    man = w.export(name="seen")
    v = w.create(name="f", base="b", data_manifest={"path": man["path"]})["version"]
    w.update(v, status="candidate", ollama_model="cellgen-ft-" + v)
    with pytest.raises(ValueError):
        evaluate(platform, v, n=1, client_factory=lambda m: ScriptLLM(GOOD))


# ------------------------------------------------------------------ endpoints (mocked subprocesses)
class FakeProc:
    """Stands in for train_qlora.py: prints STEP lines, writes adapter/ and config.json."""

    def __init__(self, cmd, stdout=None, **kw):
        out = Path(cmd[cmd.index("--out") + 1])
        (out / "adapter").mkdir(parents=True, exist_ok=True)
        (out / "adapter" / "adapter_model.safetensors").write_bytes(b"x")
        (out / "config.json").write_text(json.dumps({"steps": 2, "first_loss": 1.0, "final_loss": 0.5,
                                                     "data_info": {"used": 3}}), encoding="utf-8")
        stdout.write("STEP 1/2 loss=1.0000\nSTEP 2/2 loss=0.5000\nDONE {}\n")
        stdout.flush()
        self.cmd, self.returncode = cmd, 0

    def wait(self):
        return 0

    def poll(self):
        return 0


def _wait_job(client, jid):
    for _ in range(100):
        j = client.get(f"/api/platform/weights/jobs/{jid}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.05)
    return j


def test_endpoints_export_train_serve_activate(platform, client, monkeypatch):
    run_agent(platform, GOOD)
    w = registry(platform)
    monkeypatch.setattr(w, "train_python", sys.executable)
    monkeypatch.setattr("cellgen_platform.weights.jobs.subprocess.Popen", FakeProc)

    st = client.get("/api/platform/weights").json()
    assert {"versions", "active_model", "train_env", "latest_export"} <= set(st)
    assert st["active_model"] is None and st["latest_export"] is None

    out = client.post("/api/platform/weights/export", json={"include_recovery": True}).json()
    assert out["records"] > 0 and Path(out["path"]).is_file() and out["manifest"]["records"] == out["records"]
    assert client.get("/api/platform/weights").json()["latest_export"]["records"] == out["records"]

    tr = client.post("/api/platform/weights/train", json={"name": "smoke", "max_steps": 2, "limit": 4}).json()
    assert tr["version"] == "v1"
    job = _wait_job(client, tr["job_id"])
    assert job["status"] == "done" and (job["step"], job["total"]) == (2, 2) and job["loss"] == 0.5
    assert any("STEP 2/2" in ln for ln in job["log_tail"])
    cmd = " ".join(job["log_tail"][0:1])
    assert "--max-steps 2" in cmd and "--limit 4" in cmd and "train_qlora.py" in cmd
    row = w.get("v1")
    assert row["status"] == "trained" and row["train"]["final_loss"] == 0.5 and row["data_manifest"]["records"] > 0

    # serve: merge_gguf + ollama create are subprocess.run calls; the tool-call check is a chat call
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "--out" in cmd:
            Path(cmd[cmd.index("--out") + 1]).write_bytes(b"GGUF")
        text = f"FROM {platform.settings.data_dir / 'blobs' / 'sha256-x'}\n" if "show" in cmd else "ok"
        return type("R", (), {"returncode": 0, "stdout": text, "stderr": ""})()

    monkeypatch.setattr("cellgen_platform.weights.serve.subprocess.run", fake_run)
    monkeypatch.setattr("cellgen_platform.weights.serve.free_gb", lambda p: 100.0)
    monkeypatch.setattr("cellgen_platform.weights.serve.verify_tool_call",
                        lambda c: {"tool_calls_parsed": True, "tools_called": ["solve_full"], "model": c.model})
    sv = client.post("/api/platform/weights/v1/serve", json={}).json()
    job = _wait_job(client, sv["job_id"])
    assert job["status"] == "done", job
    assert [c[1] for c in calls] == ["show", "-I", "create"]
    assert calls[2][:5] == ["ollama", "create", "cellgen-ft-v1", "--quantize", "q4_K_M"]
    modelfile = Path(calls[2][-1]).read_text(encoding="utf-8")
    merged = Path(modelfile.splitlines()[0].removeprefix("FROM "))
    assert merged.name == "merged-f16.gguf" and not merged.exists()      # the 16 GB file does not stay
    assert 'TEMPLATE """' in modelfile and "<tool_call>" in modelfile and "PARAMETER stop <|im_end|>" in modelfile
    row = w.get("v1")
    assert row["status"] == "candidate" and row["ollama_model"] == "cellgen-ft-v1"
    assert row["serve_check"]["tool_calls_parsed"] is True and row["serve_check"]["model"] == "cellgen-ft-v1"

    act = client.post("/api/platform/weights/v1/activate").json()
    assert act["active_model"] == "cellgen-ft-v1"
    assert client.get("/api/platform/weights").json()["active_model"] == "cellgen-ft-v1"
    assert platform.chat_client().model == "cellgen-ft-v1"
    assert client.post("/api/platform/weights/deactivate").json()["deactivated"] == "v1"
    assert client.get("/api/platform/weights").json()["active_model"] is None
    assert client.post("/api/platform/weights/v9/activate").status_code == 404
    assert client.get("/api/platform/weights/jobs/nope").status_code == 404


def test_train_failure_marks_version_failed(platform, client, monkeypatch):
    run_agent(platform, GOOD)
    w = registry(platform)
    monkeypatch.setattr(w, "train_python", sys.executable)

    class Boom(FakeProc):
        def __init__(self, cmd, stdout=None, **kw):
            stdout.write("CUDA out of memory\n")
            stdout.flush()
            self.returncode = 1

        def wait(self):
            return 1

    monkeypatch.setattr("cellgen_platform.weights.jobs.subprocess.Popen", Boom)
    tr = client.post("/api/platform/weights/train", json={"name": "boom"}).json()
    job = _wait_job(client, tr["job_id"])
    assert job["status"] == "failed" and job["returncode"] == 1
    row = w.get(tr["version"])
    assert row["status"] == "failed" and "out of memory" in row["note"]


@pytest.mark.parametrize("decision,active", [("promoted", "cellgen-ft-v1"), ("rejected", None)])
def test_night_activates_only_when_the_gate_passes(platform, monkeypatch, capsys, decision, active):
    from cellgen_platform.weights import __main__ as cli

    run_agent(platform, GOOD)
    w = registry(platform)
    monkeypatch.setattr(w, "train_python", sys.executable)
    monkeypatch.setattr(cli, "_platform", lambda: platform)
    monkeypatch.setattr(cli, "POLL_S", 0.05)
    monkeypatch.setattr("cellgen_platform.weights.jobs.subprocess.Popen", FakeProc)
    monkeypatch.setattr("cellgen_platform.weights.serve.serve_ollama",
                        lambda v, d, **kw: {"ollama_model": f"cellgen-ft-{v}"})
    monkeypatch.setattr("cellgen_platform.weights.serve.verify_tool_call", lambda c: {"tool_calls_parsed": True})
    seen = {}
    monkeypatch.setattr("cellgen_platform.weights.evaluate", lambda p, v, n, **kw: seen.update(n=n, **kw) or {
        "decision": decision, "reason": "r", "metrics": {}})
    assert cli.main(["night", "--n", "7"]) == 0
    text = capsys.readouterr().out
    last = json.loads(text.strip().splitlines()[-1])
    assert last["decision"] == decision and last["activated"] == active and last["records"] > 0
    assert "STEP 2/2" in text and seen["n"] == 7 and seen["budget_s"] == 2700
    assert w.active_model() == active


def test_other_exports_leave_confidential_episodes_out(platform, tmp_path):
    pq = pytest.importorskip("pyarrow.parquet")
    good, secret = run_agent(platform, GOOD), run_agent(platform, GOOD, confidential=True)
    m = platform.db.one("SELECT id, content FROM messages WHERE episode_id=? AND role='user' ORDER BY seq", (good,))
    platform.db.execute("UPDATE messages SET content=? WHERE id=?",
                        (m["content"] + f"\nSimilar case {secret}: solve_full", m["id"]))
    assert secret not in json.dumps(D.sft_records(platform.service))
    D.export_parquet(platform.db, tmp_path / "pq")
    files = list((tmp_path / "pq").glob("*.parquet"))
    assert files
    for f in files:
        assert secret not in json.dumps(pq.read_table(f).to_pylist(), default=str), f.name
    assert good in json.dumps(pq.read_table(tmp_path / "pq" / "episodes.parquet").to_pylist(), default=str)
