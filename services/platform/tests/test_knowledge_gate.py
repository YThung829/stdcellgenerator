"""The explicit tier's precision gate (KNS P7), probes, attribution (P6) and data class (F12).

Fake solver: objective = 1000 + 10*via_cost - 100*insert_num_db; INFEASIBLE if metal_cost > 5.
The fixture's playbook threshold is 2; the gate defaults are support 5, bound 0.8.
"""

from __future__ import annotations

import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cellgen_platform import precision as PR
from cellgen_platform.knowledge import action_key, wilson_lower
from tests.test_reflection import ScriptedModel, _reflection

DUMMY2 = 'enable_dummy_slots{"count": 2}'


def new(svc, **kw):
    return svc.create_episode(task="t", config={"cell": "INV_X1", **kw.pop("config", {})}, **kw)["id"]


def improve(svc, n=1, **kw):
    """Episodes in which via_cost 1 lowers the score (1030 -> 1010): helpful each time."""
    out = []
    for _ in range(n):
        eid = new(svc, **kw)
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "set_objective_weights", {"via_cost": 1})
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "finish", {"outcome": "success"})
        out.append(eid)
    return out


def plain(svc, n=1, **kw):
    """Episodes that only solve once: recorded states a probe can replay on."""
    out = []
    for _ in range(n):
        eid = new(svc, **kw)
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "finish", {"outcome": "success"})
        out.append(eid)
    return out


def entry(k, needle):
    return next(e for e in k.playbook() if e["action"] and needle in e["action"])


def brief(platform, **kw):
    svc = platform.service
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    return eid, platform.knowledge.context_for_agent(svc.state(eid), **kw)


@pytest.fixture
def client(platform):
    from cellgen_platform.router import root_router, router

    app = FastAPI()
    app.include_router(router)
    app.include_router(root_router)
    app.state.platform = platform
    return TestClient(app)


# ------------------------------------------------------------------ math
def test_wilson_lower_bound():
    assert wilson_lower(0, 0) == 0.0 and wilson_lower(0, 5) == 0.0
    assert wilson_lower(5, 5) == pytest.approx(0.5655, abs=1e-4)
    assert wilson_lower(8, 10) == pytest.approx(0.4902, abs=1e-4)
    # KNS: about 16 consistent successes are needed to clear a 0.8 lower bound.
    assert wilson_lower(15, 15) < 0.8 <= wilson_lower(16, 16)
    assert wilson_lower(9, 10) < wilson_lower(90, 100) < 0.9
    assert all(wilson_lower(k, 20) < wilson_lower(k + 1, 20) for k in range(20))


# ------------------------------------------------------------------ gate
def test_verified_needs_support_and_the_bound(svc, platform):
    from cellgen_platform import promotions

    k = platform.knowledge
    k.min_precision = 0.5
    improve(svc, 4)
    e = entry(k, "via_cost")
    assert (e["fired"], e["correct"], e["helpful"]) == (4, 4, 4)
    assert e["status"] == "candidate" and e["verified"] is False       # 4 < support 5
    assert e["id"] not in brief(platform)[1]                          # unverified actions are not shown

    improve(svc, 1)
    e = entry(k, "via_cost")
    assert e["verified"] is True and e["status"] == "active"
    assert e["precision_lb"] == pytest.approx(0.566, abs=1e-3)
    text = brief(platform)[1]
    assert f"[{e['id']}] VERIFIED, DO" in text and "precision ≥ 0.57 over 5 trials" in text

    # A stricter bar (the default 0.8): 5 of 5 is not enough any more.
    k.min_precision = 0.8
    k.recompute_precision()
    e = entry(k, "via_cost")
    assert e["verified"] is False and e["status"] == "candidate"
    assert "VERIFIED" not in brief(platform)[1]
    decisions = [r["decision"] for r in promotions.recent(platform.db, kind="knowledge", subject=e["id"])]
    assert decisions[:2] == ["demoted", "promoted"]


def test_harmful_and_neutral_trials_lower_precision(svc, platform):
    k = platform.knowledge
    k.min_precision = 0.5
    improve(svc, 5)
    pid = entry(k, "via_cost")["id"]
    platform.db.execute("UPDATE playbook SET neutral=3, harmful=1 WHERE id=?", (pid,))
    r = k._refresh(pid)
    assert (r["fired"], r["correct"]) == (9, 5)
    assert r["precision_lb"] == pytest.approx(wilson_lower(5, 9), abs=1e-4) and not r["verified"]


def _insert(db, pid, action, helpful, harmful=0, conditions="[]"):
    db.execute("INSERT INTO playbook (id, created_at, updated_at, condition, advice, action, conditions, helpful,"
               " harmful, evidence, applies_to) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (pid, 1.0, 1.0, "", "x", action, conditions, helpful, harmful, "[]", "{}"))


def test_briefing_ranks_by_precision_not_support(svc, platform):
    k = platform.knowledge
    k.min_precision = 0.5
    _insert(platform.db, "pb-0101", 'enable_dummy_slots{"count": 1}', 30, 10)   # support 40, bound 0.60
    _insert(platform.db, "pb-0102", DUMMY2, 8, 0)                               # support 8, bound 0.68
    _insert(platform.db, "pb-0103", 'enable_dummy_slots{"count": 4}', 3, 0)     # support 3: not verified
    k.recompute_precision()
    eid, text = brief(platform)
    assert text.index("[pb-0102]") < text.index("[pb-0101]") and "[pb-0103]" not in text
    ranked = [e["id"] for e in k.matching_playbook([], 10, include_candidates=True)]
    assert ranked == ["pb-0102", "pb-0101", "pb-0103"]


def test_ungated_store_is_unchanged(svc, platform):
    """Experiment 1's ablation: no precision gate, VERIFIED from counts as before."""
    k = platform.knowledge
    k.gated = False
    improve(svc, 2)                                                   # threshold 2 in the fixture
    e = entry(k, "via_cost")
    assert e["status"] == "active" and e["verified"] is True and e["fired"] == 2
    text = brief(platform)[1]
    assert f"[{e['id']}] VERIFIED, DO" in text and "helped 2x, hurt 0x" in text and "precision" not in text


# ---------------------------------------------------------------- probes
def test_action_keys_parse_back_and_reduced_keys_are_not_probeable():
    assert PR.parse_action_key(DUMMY2) == [("enable_dummy_slots", {"count": 2})]
    seq = action_key("set_objective_weights", {"via_cost": 1, "reset_others": False}) + " + " + DUMMY2
    assert PR.parse_action_key(seq) == [("set_objective_weights", {"reset_others": False, "via_cost": 1}),
                                        ("enable_dummy_slots", {"count": 2})]
    assert PR.parse_action_key("solve_full") == [("solve_full", {})]
    assert PR.probeable(DUMMY2)[0] and PR.probeable("unfix_instances")[0]
    reduced = action_key("fix_instances", {"names": ["MM0S0", "MM1S0"]})
    ok, reason, _ = PR.probeable(reduced)
    assert reduced == 'fix_instances{"names": 2}' and not ok and "哪幾顆" in reason
    assert not PR.probeable(None)[0] and not PR.probeable("finish")[0] and not PR.probeable("nope{")[0]


def test_probe_replays_the_action_and_updates_the_counts(svc, platform):
    k = platform.knowledge
    src = new(svc)                                                    # one observation: 1030 -> 830
    svc.execute(src, "solve_full", {})
    svc.execute(src, "enable_dummy_slots", {"count": 2})
    svc.execute(src, "solve_full", {})
    svc.execute(src, "finish", {"outcome": "success"})
    e = entry(k, "enable_dummy_slots")
    assert e["action"] == DUMMY2 and (e["fired"], e["correct"]) == (1, 1)
    plain(svc, 3)                                                     # three states with insert_num_db 0

    out = PR.probe(platform, e["id"])
    # The source's own states are skipped: one is already counted, on the other the action is a no-op.
    assert out["trials"] == 3 and out["correct"] == 3, out
    assert {r["outcome"] for r in out["results"]} == {"helpful"}
    assert all(r["score_before"] == 1030 and r["score_after"] == 830 for r in out["results"])
    e = entry(k, "enable_dummy_slots")
    assert (e["fired"], e["correct"], e["helpful"]) == (4, 4, 1) and e["probed_at"]
    assert e["precision_lb"] == pytest.approx(wilson_lower(4, 4), abs=1e-3)

    # Probe episodes are closed, tagged, and never ingested as observations.
    probes = platform.db.query("SELECT * FROM episodes WHERE tags LIKE '%\"probe\"%'")
    assert len(probes) == 3 and all(p["status"] == "success" and p["split"] == "train" for p in probes)
    assert all(f"probe:{e['id']}" in json.loads(p["tags"]) for p in probes)
    ids = {p["id"] for p in probes}
    assert not ids & {r["episode_id"] for r in platform.db.query("SELECT episode_id FROM cases")}
    assert not ids & {r["episode_id"] for r in platform.db.query(
        "SELECT episode_id FROM playbook_log WHERE op='COUNT'")}
    assert k.ingest(next(iter(ids)), svc) == {"skipped": "probe"}
    assert PR.probe(platform, e["id"])["trials"] == 0                 # every state already probed


def test_a_probe_that_loses_feasibility_is_harmful(svc, platform):
    k = platform.knowledge
    plain(svc, 2)
    _insert(platform.db, "pb-0201", 'set_objective_weights{"metal_cost": 9, "reset_others": false}', 2)
    k.recompute_precision()
    out = PR.probe(platform, "pb-0201", max_states=2)
    assert [r["outcome"] for r in out["results"]] == ["harmful", "harmful"]
    r = platform.db.one("SELECT fired, correct FROM playbook WHERE id='pb-0201'")
    assert (r["fired"], r["correct"]) == (4, 2)


def test_probe_due_and_not_probeable_entries(svc, platform):
    plain(svc, 2)
    _insert(platform.db, "pb-0301", DUMMY2, 2)
    _insert(platform.db, "pb-0302", 'set_hint{"pins": 2}', 5)
    _insert(platform.db, "pb-0303", 'enable_dummy_slots{"count": 1}', 1)     # support 1: not due
    platform.knowledge.recompute_precision()
    assert [e["id"] for e in PR.due_entries(platform)] == ["pb-0301"]
    out = PR.probe_due(platform)
    assert out["due"] == 1 and out["trials"] == 2 and not out["errors"]
    assert PR.due_entries(platform) == []                                   # probed today
    view = PR.entry_precision(platform, "pb-0302")
    assert view["probeable"] is False and view["reason"]
    assert PR.probe(platform, "pb-0302")["probeable"] is False


def test_an_action_that_needs_a_placement_is_probed_on_the_recorded_one(svc, platform):
    """route_with_placement failed all 55 night probes: a fresh probe episode had no placement to route."""
    from cellgen_platform import actions as A
    from cellgen_platform.modelconfig import ModelConfig
    route = 'route_with_placement{"keep_flip": true}'
    for name in PR.NEEDS_LAYOUT:                            # the list is exactly the actions that read a placement
        assert name in A.REGISTRY
    with pytest.raises(A.ActionError):
        A.get("route_with_placement").apply(ModelConfig(cell="INV_X1", preset="FinFET_4T_SH"),
                                            A.get("route_with_placement").params(), A.Context())
    assert PR.needs_layout([("route_with_placement", {})])
    assert not PR.needs_layout([("solve_placement_only", {}), ("route_with_placement", {})])
    assert not PR.needs_layout([("enable_dummy_slots", {"count": 2}), ("solve_full", {})])

    routed = plain(svc, 1)[0]                               # already routed: routing it again changes nothing
    placed = new(svc)                                       # a placement with no wires yet
    svc.execute(placed, "solve_placement_only", {})
    svc.execute(placed, "finish", {"outcome": "abandoned"})
    stuck = new(svc, config={"overrides": {"metal_cost": 9}})   # never had a layout: not a state for this action
    svc.execute(stuck, "solve_full", {})
    svc.execute(stuck, "finish", {"outcome": "abandoned"})
    _insert(platform.db, "pb-0601", route, 2)
    platform.db.execute("INSERT INTO precision_probes (entry_id, episode_id, state_seq, outcome, run_at)"
                        " VALUES ('pb-0601', ?, 1, 'error', 1.0)", (routed,))   # last night's broken probe
    platform.knowledge.recompute_precision()

    platform.db.execute("UPDATE results SET metrics=json_remove(metrics, '$.solver_objective')")   # an old record
    score = svc.layout_at(placed, 1)["objective"]

    before = len(platform.service.runner.calls)
    out = PR.probe(platform, "pb-0601")
    assert {r["episode_id"]: r["outcome"] for r in out["results"]} == {routed: "neutral", placed: "helpful"}, out
    calls = platform.service.runner.calls[before:]
    assert len(calls) == 2 and all(c.pinned for c in calls)     # one solve per probe, on the recorded placement
    pe = next(r["probe_episode"] for r in out["results"] if r["episode_id"] == placed)
    evs = svc.events(pe)
    assert [e["action"] for e in evs] == ["solve_placement_only", "route_with_placement", "finish"]
    assert f"layout taken from {placed} step 1" in evs[0]["note"]
    assert evs[0]["result"]["objective"] == score
    assert svc.episode(pe)["status"] == "success"
    assert PR.probe(platform, "pb-0601")["results"] == []       # both probed now; the stuck one never applies
    from cellgen_platform.predictor import build_samples, count_samples
    assert count_samples(platform.db) == len(build_samples(svc)) == 0   # probes are not training samples


def test_many_probes_do_not_hide_the_recorded_episodes(svc, platform, monkeypatch):
    """After one night the newest 396 episodes were probes: every rule found no state to be tried on."""
    eid = plain(svc, 1)[0]
    monkeypatch.setattr(PR, "SCAN_EPISODES", 3)
    for i in range(4):
        p = new(svc, tags=["probe", "probe:pb-0001"] if i % 2 else ["replay"])
        svc.execute(p, "solve_full", {})
        svc.execute(p, "finish", {"outcome": "success"})
    entry = {"id": "pb-0001", "conditions": "[]", "evidence": "[]", "action": DUMMY2}
    assert [s["episode_id"] for s in PR.candidate_states(platform, entry)] == [eid]


def test_a_placement_alone_is_not_replayed():
    ok, reason, _ = PR.probeable("solve_placement_only")
    assert not ok and "還沒接線" in reason
    assert PR.probeable('solve_placement_only + route_with_placement{"keep_flip": true}')[0]


def test_confidential_states_are_probed_locally_and_mark_the_entry(svc, platform):
    plain(svc, 1, confidential=True)
    _insert(platform.db, "pb-0401", DUMMY2, 2)
    platform.knowledge.recompute_precision()
    out = PR.probe(platform, "pb-0401")
    assert out["trials"] == 1
    pe = out["results"][0]["probe_episode"]
    assert svc.episode(pe)["confidential"] and svc.episode(pe)["operator"] in ("script", "auto_explore")
    assert platform.db.one("SELECT data_class FROM playbook WHERE id='pb-0401'")["data_class"] == "confidential"


# --------------------------------------------------------------- curator
def test_curator_action_creates_a_pb_entry(svc, platform):
    k = platform.knowledge
    lesson = "When a small cell is solved, allow 2 dummy slots and re-solve: the score drops by about 200."
    k.llm = ScriptedModel(_reflection(), [
        {"type": "ADD", "conditions": ["size:small"], "content": lesson,
         "action": {"name": "enable_dummy_slots", "params": {"count": 2}}},
        {"type": "ADD", "conditions": ["size:small"], "content": "A lesson naming no real action at all.",
         "action": {"name": "teleport", "params": {}}}])
    eid = plain(svc, 1)[0]
    pb = next(e for e in k.playbook() if e["action"] == DUMMY2)
    assert pb["id"].startswith("pb-") and pb["source"] == "curator" and pb["status"] == "candidate"
    assert pb["advice"] == lesson and pb["condition"] == "size:small" and pb["fired"] == 0
    insights = [e for e in k.playbook() if e["kind"] == "insight"]
    assert [e["advice"] for e in insights] == ["A lesson naming no real action at all."]  # invalid: stays in-*
    log = platform.db.one("SELECT detail FROM playbook_log WHERE op='REFLECTED' AND episode_id=?", (eid,))
    assert json.loads(log["detail"])["actions"] == [pb["id"]]
    assert "enable_dummy_slots {count: integer}" in next(p for p in k.llm.prompts if "You are the Curator" in p)
    # It is due for a first probe though it has no support yet, and earns its counts there.
    k.llm = None
    plain(svc, 2)
    assert pb["id"] in [e["id"] for e in PR.due_entries(platform)]
    assert PR.probe(platform, pb["id"])["trials"] >= 2
    again = next(e for e in k.playbook() if e["id"] == pb["id"])
    assert again["fired"] >= 2 and again["correct"] == again["fired"]


def test_reflect_pending(svc, platform):
    k = platform.knowledge
    assert k.reflect_pending(None)["reflected"] == 0
    done = plain(svc, 2)
    new_test = plain(svc, 1, split="test")
    model = ScriptedModel(_reflection(), [])
    out = k.reflect_pending(model, limit=10)
    assert out["reflected"] == 2 and out["pending"] == 0
    reflected = {r["episode_id"] for r in platform.db.query("SELECT episode_id FROM playbook_log WHERE op='REFLECTED'")}
    assert reflected == set(done) and not reflected & set(new_test)
    assert k.reflect_pending(model)["reflected"] == 0
    assert k.llm is None                                               # restored


# ----------------------------------------------------------- attribution
def test_brief_log_records_what_was_shown_and_cited(svc, platform, client):
    k = platform.knowledge
    k.min_support, k.min_precision = 2, 0.3
    improve(svc, 2)
    pid = entry(k, "via_cost")["id"]
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    text = k.context_for_agent(svc.state(eid), episode_id=eid, turn=1)
    k.context_for_agent(svc.state(eid), episode_id=eid, turn=1)       # same turn again: no duplicate rows
    assert f"[{pid}] VERIFIED" in text
    rows = platform.db.query("SELECT * FROM brief_log WHERE episode_id=?", (eid,))
    kinds = {(r["entry_id"], r["kind"]) for r in rows}
    assert (pid, "verified") in kinds and any(kind == "case" for _, kind in kinds)
    assert len(rows) == len(kinds) and not any(r["cited"] for r in rows)

    # The operator names the id only inside a tool call's arguments (qwen3 style).
    svc.record_message(eid, "assistant", "", tool_calls=[{"function": {
        "name": "set_objective_weights", "arguments": json.dumps({"via_cost": 1, "why": f"per {pid}"})}}])
    svc.execute(eid, "set_objective_weights", {"via_cost": 1})
    svc.execute(eid, "solve_full", {}, note="in-0042 does not exist")
    svc.execute(eid, "finish", {"outcome": "success"})
    row = platform.db.one("SELECT cited FROM brief_log WHERE episode_id=? AND entry_id=?", (eid, pid))
    assert row["cited"] == 1

    att = client.get("/api/platform/knowledge/attribution", params={"entry_id": pid}).json()
    assert any(r["episode_id"] == eid and r["cited"] for r in att["rows"])
    s = att["summary"][pid]
    assert s["shown"] >= 1 and s["cited"] == 1 and s["episodes"] == 1 and s["success_when_shown"] == 1.0
    by_ep = client.get("/api/platform/knowledge/attribution", params={"episode_id": eid}).json()
    assert {r["episode_id"] for r in by_ep["rows"]} == {eid}


def test_a_cited_id_that_was_not_briefed_is_still_recorded(svc, platform):
    k = platform.knowledge
    improve(svc, 1)
    pid = entry(k, "via_cost")["id"]                                   # a candidate: never briefed
    eid = new(svc)
    svc.execute(eid, "solve_full", {}, note=f"trying {pid}")
    svc.execute(eid, "finish", {"outcome": "success"})
    row = platform.db.one("SELECT * FROM brief_log WHERE episode_id=? AND entry_id=?", (eid, pid))
    assert row["kind"] == "not_briefed" and row["cited"] == 1


# ------------------------------------------------------------ data class
def test_cloud_operator_never_sees_confidential_knowledge(svc, platform):
    k = platform.knowledge
    k.min_support, k.min_precision = 2, 0.3
    improve(svc, 2)
    public = entry(k, "via_cost")
    assert public["data_class"] == "general"
    secret_ep = improve(svc, 1, confidential=True)[0]
    e = entry(k, "via_cost")
    assert e["data_class"] == "confidential" and e["verified"]

    st = svc.state(new(svc))
    local = k.context_for_agent(st, operator="local_model")
    cloud = k.context_for_agent(st, operator="cloud_model")
    assert e["id"] in local and e["id"] not in cloud
    assert secret_ep not in cloud and secret_ep not in local
    cases = lambda **kw: {c["episode_id"] for c in k.similar_cases(st["vector"], 50, **kw)}  # noqa: E731
    assert secret_ep not in cases() and secret_ep not in cases(operator="cloud_model", secret_ok=True)
    assert secret_ep in cases(secret_ok=True)
    q = k.query("set_objective_weights via_cost", 20, st, operator="cloud_model")
    assert e["id"] not in {p["id"] for p in q["playbook"]}
    assert e["id"] not in {h["doc_id"] for h in q["hits"]}
    assert e["id"] in {h["doc_id"] for h in k.query("set_objective_weights via_cost", 20)["hits"]}

    # The service hands the operator to the knowledge query when it passes one.
    out = svc.knowledge_query("via_cost", 10, st, "cloud_model")
    assert e["id"] not in {p["id"] for p in out["playbook"]}


def test_confidential_cases_only_in_confidential_briefings(svc, platform):
    """A briefing lands in the episode's messages, and messages in SFT exports (invariant 7)."""
    k = platform.knowledge
    secret_ep = improve(svc, 1, confidential=True)[0]
    insight = k._add_insight(["size:small"], f"Learned on a secret design, see {secret_ep}.", secret_ep)["id"]
    k._refresh(insight)

    open_ep = new(svc)
    svc.execute(open_ep, "solve_full", {})
    text = k.context_for_agent(svc.state(open_ep), episode_id=open_ep, turn=1)
    assert secret_ep not in text and insight not in text
    assert not platform.db.query("SELECT * FROM brief_log WHERE episode_id=? AND entry_id=?", (open_ep, secret_ep))
    q = k.query("secret design", 10, svc.state(open_ep), episode_id=open_ep)
    assert secret_ep not in json.dumps(q)

    closed_ep = new(svc, confidential=True)
    svc.execute(closed_ep, "solve_full", {})
    text = k.context_for_agent(svc.state(closed_ep), episode_id=closed_ep, turn=1)
    assert f"Similar case {secret_ep}" in text and f"[{insight}] UNPROVEN" in text
    cloud = k.context_for_agent(svc.state(closed_ep), episode_id=closed_ep, operator="cloud_model")
    assert secret_ep not in cloud and insight not in cloud


# --------------------------------------------------------- invariants 2, 5
def test_an_entry_counts_once_per_episode(svc, platform):
    k = platform.knowledge
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    for via in (1, 2, 1):                       # the same move, made twice in one episode
        svc.execute(eid, "set_objective_weights", {"via_cost": via})
        svc.execute(eid, "solve_full", {})
    svc.execute(eid, "finish", {"outcome": "success"})
    e = entry(k, '"via_cost": 1')
    assert e["helpful"] + e["harmful"] + e["neutral"] == 1
    assert len([x for x in e["evidence"] if x["episode"] == eid]) == 1
    assert not [f for f in k.lint(svc)["flagged"] if "drifted" in f["note"]]


def test_recompute_heals_repeats_and_test_split_episodes(svc, platform):
    from cellgen_platform import check

    k = platform.knowledge
    a, b = improve(svc, 2)
    pid = entry(k, "via_cost")["id"]
    # A repeated count from before the once-per-episode rule ...
    k._counted = lambda *args: False
    k._count(pid, "helpful", a, 99)
    del k._counted
    # ... and an episode moved to the test split after it was ingested.
    svc.set_split(b, "test")
    bad = check.run(platform.db, platform.settings.data_dir)
    assert not bad["ok"]
    out = k.recompute_precision()
    assert out["healed"]["counts_dropped"] == 2 and out["healed"]["cases_dropped"] == 1
    e = entry(k, "via_cost")
    assert (e["helpful"], e["fired"]) == (1, 1) and {x["episode"] for x in e["evidence"]} == {a}
    report = check.run(platform.db, platform.settings.data_dir)
    assert {i["id"]: i["ok"] for i in report["invariants"]}[2] and {i["id"]: i["ok"] for i in report["invariants"]}[5]
    assert platform.db.one("SELECT COUNT(*) n FROM playbook_log WHERE op='UNCOUNT'")["n"] == 2


# ------------------------------------------------------------------ HTTP
def test_http_playbook_fields_probe_job_and_precision_view(svc, platform, client):
    plain(svc, 2)
    _insert(platform.db, "pb-0501", DUMMY2, 2)
    platform.knowledge.recompute_precision()
    body = client.get("/api/platform/knowledge/playbook").json()
    e = next(x for x in body["entries"] if x["id"] == "pb-0501")
    assert {"fired", "correct", "precision_lb", "verified", "data_class"} <= set(e)
    assert body["gate"]["min_support"] == 5 and body["gate"]["on"] is True

    job = client.post("/api/platform/knowledge/precision/probe", json={"entry_id": "pb-0501", "max_states": 2}).json()
    for _ in range(200):
        job = client.get(f"/api/platform/knowledge/precision/jobs/{job['job_id']}").json()
        if job["status"] in ("done", "error"):
            break
        time.sleep(0.05)
    assert job["status"] == "done", job
    assert job["result"]["trials"] == 2

    view = client.get("/api/platform/knowledge/precision/pb-0501").json()
    assert view["fired"] == 4 and view["correct"] == 4 and view["probeable"] is True
    assert len(view["probes"]) == 2 and view["verified"] is False         # 4 < support 5
    assert client.get("/api/platform/knowledge/precision").json()["entries"]
    assert client.get("/api/platform/knowledge/precision/pb-9999").status_code == 404
    assert client.post("/api/platform/knowledge/precision/probe", json={"entry_id": "pb-9999"}).status_code == 404
    assert client.get("/api/platform/knowledge/precision/jobs/nope").status_code == 404
    due = client.post("/api/platform/knowledge/precision/probe", json={}).json()
    assert due["job_id"].startswith("pp_")


def test_recount_keeps_probe_trials(svc, platform):
    from cellgen_platform import migrate

    plain(svc, 2)
    src = new(svc)
    svc.execute(src, "solve_full", {})
    svc.execute(src, "enable_dummy_slots", {"count": 2})
    svc.execute(src, "solve_full", {})
    svc.execute(src, "finish", {"outcome": "success"})
    pid = entry(platform.knowledge, "enable_dummy_slots")["id"]
    PR.probe(platform, pid)
    stats = migrate.recount(platform.settings.data_dir)
    assert stats["precision"]["action_entries"] >= 1
    r = platform.db.one("SELECT helpful, fired, correct FROM playbook WHERE id=?", (pid,))
    assert (r["helpful"], r["fired"], r["correct"]) == (1, 3, 3)
