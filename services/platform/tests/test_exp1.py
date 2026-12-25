"""Experiment 1 harness end to end on the fake solver and a scripted model."""

from __future__ import annotations

import json
from types import SimpleNamespace

from experiments import exp1_gate as X
from cellgen_platform.platform import Platform
from cellgen_platform.config import REPO_ROOT, Settings

from tests.conftest import FakeRunner
from tests.test_platform import FakeLLM
from tests.test_reflection import INSIGHT


class Model(FakeLLM):
    """Agent side: solve, try via cost 1, solve, finish. Reflector side: one insight."""

    def __init__(self):
        super().__init__([("solve_full", {}), ("set_objective_weights", {"via_cost": 1}), ("solve_full", {}),
                          ("finish", {"outcome": "success", "summary": "ok"})])

    def complete(self, prompt):
        if "You are the Curator" in prompt:
            return json.dumps({"reasoning": "r", "operations": [
                {"type": "ADD", "conditions": ["size:small"], "content": INSIGHT}]})
        return json.dumps({"reasoning": "r", "error_identification": "none", "root_cause": "-",
                           "correct_approach": "-", "key_insight": INSIGHT, "bullet_tags": []})


def test_exp1_pipeline(tmp_path, monkeypatch):
    src = tmp_path / "src"
    runs = tmp_path / "runs"

    def platform_at(path):
        s = Settings(data_dir=path, engine_src=REPO_ROOT / "engine")
        p = Platform(s, runner=FakeRunner(runs))
        p.chat_client = lambda *a, **k: Model()
        return p

    monkeypatch.setattr(X, "ROOT", tmp_path / "exp1")
    monkeypatch.setattr(X, "SOURCE", src)
    monkeypatch.setattr(X, "REPORT", tmp_path / "report.md")
    monkeypatch.setattr(X, "platform_at", platform_at)
    monkeypatch.setattr(X, "TEST_CELLS", ("INV_X2",))
    monkeypatch.setattr(X, "PRESETS", ("FinFET_4T_SH",))

    # A train episode on another cell gives the reflector something to read.
    p = platform_at(src)
    eid = p.service.create_episode(task="t", config={"cell": "INV_X1"}, operator="cloud_model")["id"]
    p.service.execute(eid, "solve_full", {}, "cloud_model")
    p.service.execute(eid, "finish", {"outcome": "success"}, "cloud_model")

    X.snapshot(None)
    X.screen(SimpleNamespace(tries=2))
    tasks = json.loads((X.ROOT / "tasks.json").read_text())
    assert tasks == [{"preset": "FinFET_4T_SH", "cell": "INV_X2"}]    # scripted beat the default: headroom

    X.build(SimpleNamespace(epochs=1))
    st = {v: {r["status"] for r in platform_at(X.ROOT / v).db.query(
        "SELECT status FROM playbook WHERE action IS NULL")} for v in X.VARIANTS}
    assert st == {"v0": set(), "v1": {"candidate"}, "v2": {"active"}}

    X.run(SimpleNamespace(seeds=1, limit=0))
    X.run(SimpleNamespace(seeds=1, limit=0))                           # resumable: nothing twice
    lines = (X.ROOT / "runs.jsonl").read_text().splitlines()
    assert sorted(json.loads(x)["variant"] for x in lines) == ["v0", "v1", "v2"]
    # Test episodes never reach any variant's knowledge.
    for v in X.VARIANTS:
        assert not platform_at(X.ROOT / v).db.query("SELECT * FROM cases c JOIN episodes e "
                                                    "ON e.id=c.episode_id WHERE e.split='test'")

    X.report(None)
    text = X.REPORT.read_text(encoding="utf-8")
    assert "V1 把關" in text and "| FinFET_4T_SH | INV_X2 |" in text


def test_citations_are_read_from_tool_calls_and_notes(platform):
    # qwen3 answers with empty text and acts through tool calls: a scan of the
    # reply text alone reported 0% citations in every variant.
    svc = platform.service
    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]
    svc.record_message(eid, "user", "Playbook:\n  [pb-0001] VERIFIED, DO x\n  [in-0002] UNPROVEN insight: y")
    svc.record_message(eid, "assistant", "", tool_calls=[{"function": {"name": "enable_dummy_slots",
                                                                     "arguments": {"count": 2, "note": "per pb-0001"}}}])
    svc.execute(eid, "solve_full", {}, note="trying in-0002")
    m = X._episode_metrics(platform, eid)
    assert m["shown"] == 2 and m["cited"] == 2
