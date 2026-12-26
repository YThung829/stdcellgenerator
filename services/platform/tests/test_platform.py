import json

import pytest

from cellgen_platform import datasets as D
from cellgen_platform.layout import parse_res, placement_injection
from cellgen_platform.service import ServiceError
from tests.conftest import RES, VAR


def new(svc, **kw):
    return svc.create_episode(task="t", config={"cell": "INV_X1", **kw.pop("config", {})}, **kw)["id"]


# ------------------------------------------------------------------ parsing
def test_res_parser_reads_every_section():
    lay = parse_res(RES.format(obj=1021.0, flip="NF"))
    assert lay["objective"] == 1021.0
    assert [p["name"] for p in lay["placement"]] == ["MM0S0", "MM1S0"]
    assert lay["pins"] == ["I", "ZN"]
    assert len(lay["segments"]) == 5
    m = lay["metrics"]
    assert m["via_count"] == 2 and m["top_layer_used"] == 2 and m["wirelength_by_layer"]["z1"] == 75.0
    # With the process's layer names, z=1 is M0 on FinFET (z=0 is PC), not "M1".
    named = parse_res(RES.format(obj=1021.0, flip="NF"), ["PC", "M0", "M1", "M2"])
    assert named["metrics"]["wirelength_by_layer"]["M0"] == 75.0 and named["metrics"]["top_layer"] == "M1"


def test_res_parser_reads_qfet_tier_column():
    # QFET adds a Z column; positional parsing dropped every transistor (width read 0).
    text = RES.format(obj=1.0, flip="NF").replace("Y  Flip", "Y  Z  Flip", 1)
    lines = text.splitlines()
    head = next(i for i, ln in enumerate(lines) if ln.startswith("Name"))
    for i in range(head + 2, len(lines)):
        if lines[i].startswith("MM"):
            parts = lines[i].split()
            lines[i] = " ".join(parts[:3] + ["PC1"] + parts[3:])
    lay = parse_res("\n".join(lines))
    assert [p["tier"] for p in lay["placement"]] == ["PC1", "PC1"]
    assert lay["metrics"]["cell_width"] > 0


def test_placement_injection_uses_res_x_and_var_row(tmp_path):
    res, var = tmp_path / "a.res", tmp_path / "a.var"
    res.write_text(RES.format(obj=1.0, flip="NF"))
    var.write_text(VAR)
    assert placement_injection(res, var) == [["MM0S0", 45.0, 0, False], ["MM1S0", 45.0, 2, False]]


# ------------------------------------------------------------ action service
def test_every_step_is_an_event_with_operator_and_version(svc):
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    svc.execute(eid, "set_objective_weights", {"via_cost": 1}, operator="local_model")
    out = svc.execute(eid, "solve_full", {}, operator="local_model")
    assert out["result"]["delta"]["objective"] == -20.0
    evs = svc.events(eid)
    assert [e["seq"] for e in evs] == [1, 2, 3]
    assert [e["operator"] for e in evs] == ["human", "local_model", "local_model"]
    assert all(e["action_version"] == 1 for e in evs)


def test_state_is_folded_from_events(svc):
    eid = new(svc)
    svc.execute(eid, "enable_dummy_slots", {"count": 2})
    svc.execute(eid, "relax_rule", {"rule_id": "placement.diffusion_alignment"})
    cfg = svc.state(eid)["config"]
    assert cfg["overrides"]["insert_num_db"] == 2
    assert cfg["disabled_builtins"] == ["placement.diffusion_alignment"]


def test_bad_params_and_unknown_actions_are_refused(svc):
    eid = new(svc)
    with pytest.raises(ServiceError):
        svc.execute(eid, "enable_dummy_slots", {"count": 99})
    with pytest.raises(ServiceError):
        svc.execute(eid, "move_polygon", {})


def test_failed_precondition_is_recorded_as_data(svc):
    eid = new(svc)
    with pytest.raises(ServiceError) as exc:
        svc.execute(eid, "route_with_placement", {})
    assert exc.value.status == 422
    assert svc.events(eid)[-1]["kind"] == "rejected"


def test_route_with_placement_pins_the_solved_placement(svc, platform):
    eid = new(svc)
    svc.execute(eid, "solve_placement_only", {})
    assert platform.runner.calls[-1].enable_routing is False
    svc.execute(eid, "route_with_placement", {})
    cfg = platform.runner.calls[-1]
    assert cfg.enable_routing and cfg.pinned == {"MM0S0": [45.0, 0, False], "MM1S0": [45.0, 2, False]}
    assert "inject_placement=" in " ".join(cfg.engine_overrides())


def test_route_with_placement_pins_last_one_solve(svc, platform):
    # Seen in datagen: route_with_placement, then dummies + solve_full stayed INFEASIBLE because
    # every transistor was still pinned. Its pins are temporary; explicit pins survive.
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    svc.execute(eid, "fix_instances", {"names": ["MM0S0"]})
    svc.execute(eid, "route_with_placement", {})
    assert set(platform.runner.calls[-1].pinned) == {"MM0S0", "MM1S0"}
    svc.execute(eid, "enable_dummy_slots", {"count": 2})
    svc.execute(eid, "solve_full", {})
    assert set(platform.runner.calls[-1].pinned) == {"MM0S0"}


def test_resolve_window_frees_only_the_window(svc, platform):
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    # Both transistors sit at x=45: a window around them pins nothing.
    svc.execute(eid, "resolve_window", {"x_min": 0, "x_max": 50})
    assert platform.runner.calls[-1].pinned == {}
    with pytest.raises(ServiceError):
        svc.execute(eid, "resolve_window", {"x_min": 200, "x_max": 300})


def test_infeasible_step_is_a_regression_and_the_verifier_decides_success(svc):
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    svc.execute(eid, "set_objective_weights", {"metal_cost": 9})
    out = svc.execute(eid, "solve_full", {})
    assert out["result"]["status"] == "INFEASIBLE" and out["result"]["delta"]["feasibility_lost"]
    svc.execute(eid, "finish", {"outcome": "success", "summary": "done"})
    # The best solve passed verification, so success stands.
    assert svc.episode(eid)["status"] == "success"


def test_turning_infeasible_into_a_layout_counts_as_helpful(svc, platform):
    # With no solved layout yet, every step used to read as a baseline, so the
    # step that rescued an INFEASIBLE cell (dummies, a looser weight) never counted.
    from cellgen_platform.knowledge import classify
    eid = new(svc, config={"overrides": {"metal_cost": 9}})
    first = svc.execute(eid, "solve_full", {})["result"]
    assert first["delta"]["baseline"]
    again = svc.execute(eid, "solve_full", {"seed": 7})["result"]
    assert not again["delta"]["baseline"] and again["delta"]["feasible"] is False
    assert classify(again["delta"], again["verifier"]) == "neutral"
    svc.execute(eid, "set_objective_weights", {"metal_cost": 1})
    out = svc.execute(eid, "solve_full", {})["result"]
    assert out["delta"]["feasibility_gained"] and out["verifier"]["pass"]
    assert classify(out["delta"], out["verifier"]) == "helpful"


def test_a_placement_is_judged_only_once_it_is_routed(svc, platform):
    """"No wires yet" counted as a failed layout and the routed one as a worse score: four of the
    six AVOID lines the agent was shown said to avoid solve_placement_only."""
    import sqlite3

    from cellgen_platform.knowledge import classify
    from cellgen_platform.migrate import recount

    def judged(eid):
        return [classify(e["result"]["delta"], e["result"]["verifier"]) for e in svc.events(eid) if e.get("result")]

    two = new(svc)                                              # placement, then wires
    svc.execute(two, "solve_placement_only", {})
    routed = svc.execute(two, "route_with_placement", {})["result"]
    assert routed["delta"]["verified_gained"] and "objective" not in routed["delta"]
    assert judged(two) == ["baseline", "helpful"]
    svc.execute(two, "finish", {"outcome": "success"})

    after = new(svc)                                            # a verified layout, then the same two steps
    svc.execute(after, "solve_full", {})
    place = svc.execute(after, "solve_placement_only", {})["result"]
    assert place["delta"]["unrouted"] and place["delta"]["verified_lost"] and "objective" not in place["delta"]
    routed = svc.execute(after, "route_with_placement", {})["result"]
    assert routed["delta"]["vs_seq"] == 1 and routed["delta"]["objective"] == 0    # against the verified one
    assert judged(after) == ["baseline", "baseline", "neutral"]
    svc.execute(after, "finish", {"outcome": "success"})

    stuck = new(svc)                                            # a placement that cannot be routed: nothing lost
    svc.execute(stuck, "solve_placement_only", {})
    svc.execute(stuck, "set_objective_weights", {"metal_cost": 9})
    out = svc.execute(stuck, "route_with_placement", {})["result"]
    assert out["status"] == "INFEASIBLE" and not out["delta"]["feasibility_lost"] and judged(stuck)[-1] == "neutral"
    svc.execute(stuck, "finish", {"outcome": "abandoned"})

    placed = "SELECT * FROM playbook WHERE action='solve_placement_only'"
    assert platform.db.query(placed) == []                      # no verdict, so no rule about it
    assert platform.db.query("SELECT * FROM model_gaps") == []  # and no "pin has no routing" gaps

    # recount brings records written under the old rule to the same judgements.
    path = platform.settings.data_dir / "episodes.sqlite"
    want = {e: judged(e) for e in (two, after, stuck)}
    with sqlite3.connect(path) as db:
        db.execute("UPDATE results SET delta='{\"baseline\": false, \"feasible\": true, \"objective\": 50}'")
    db.close()
    assert judged(two) != want[two]
    recount(platform.settings.data_dir)
    assert {e: judged(e) for e in want} == want


def test_the_episode_list_shows_the_best_layout_that_passed(svc):
    def best(eid):
        return next(e["best_objective"] for e in svc.list_episodes() if e["id"] == eid)
    eid = new(svc)
    svc.execute(eid, "solve_placement_only", {})
    assert best(eid) is None                                    # nothing to show: it has no wires
    routed = svc.execute(eid, "route_with_placement", {})["result"]["objective"]
    svc.execute(eid, "solve_placement_only", {})
    assert best(eid) == routed                                  # not the cheaper, unrouted placement


@pytest.mark.parametrize("body, why", [("", "no transistors"), ("MM0 Z A VSS VSS nmos_rvt\n", "nfin")])
def test_a_netlist_the_engine_cannot_read_is_refused_with_a_reason(svc, body, why):
    with pytest.raises(ServiceError, match=why):
        svc.save_netlist(f".SUBCKT FOO A Z VDD VSS\n{body}.ENDS\n")
    assert svc.list_netlists() == []
    long = ".SUBCKT FOO A Z VDD VSS\nMM0 Z A VSS VSS nmos_rvt w=46n\n+ l=16n nfin=2\n.ENDS\n"
    assert svc.save_netlist(long)["cells"] == ["FOO"]


def test_episode_time_cap_holds_whatever_the_action_asks(svc, platform):
    eid = new(svc, config={"time_limit": 60, "time_cap": 90})
    out = svc.execute(eid, "solve_full", {"time_limit": 300})
    assert out["config"]["time_limit"] == 90 and "90s" in out["notice"]
    assert platform.service.runner.calls[-1].time_limit == 90
    out = svc.execute(eid, "solve_full", {"time_limit": 30})
    assert out["config"]["time_limit"] == 30 and "notice" not in out
    assert svc.state(eid)["config"]["time_cap"] == 90


def test_success_without_a_verified_solution_is_unverified(svc):
    eid = new(svc)
    svc.execute(eid, "finish", {"outcome": "success"})
    assert svc.episode(eid)["status"] == "unverified"


def test_closed_episodes_refuse_actions(svc):
    eid = new(svc)
    svc.close(eid, "abandoned")
    with pytest.raises(ServiceError) as exc:
        svc.execute(eid, "solve_full", {})
    assert exc.value.status == 409


def test_cloud_models_cannot_touch_confidential_designs(svc):
    with pytest.raises(ServiceError) as exc:
        svc.create_episode(task="x", operator="cloud_model", confidential=True)
    assert exc.value.status == 403
    nl = svc.save_netlist(".SUBCKT FOO A Z VDD VSS\nMM0 Z A VSS VSS nmos_rvt nfin=2\n.ENDS\n", confidential=True)
    with pytest.raises(ServiceError):
        svc.create_episode(task="x", operator="cloud_model", config={"cell": "FOO", "netlist_id": nl["id"]})


def test_replay_reproduces_metrics(svc):
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    svc.execute(eid, "set_objective_weights", {"via_cost": 1})
    svc.execute(eid, "solve_full", {})
    svc.close(eid, "success")
    rep = svc.replay(eid)
    assert rep["reproduced"]
    assert svc.episode(rep["replay_episode"])["parent_id"] == eid


def test_override_is_recorded_then_chosen_action_runs(svc):
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    svc.override(eid, rejected={"action": "enable_dummy_slots", "params": {"count": 2}},
                 chosen={"action": "set_objective_weights", "params": {"via_cost": 1}}, note="dummies cost width")
    kinds = [e["kind"] for e in svc.events(eid)]
    assert kinds[-2:] == ["override", "action"]


# ----------------------------------------------------------- explicit brain
def _improve(svc, n=3):
    for _ in range(n):
        eid = new(svc)
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "set_objective_weights", {"via_cost": 1})
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "finish", {"outcome": "success"})


def test_playbook_counts_and_promotes_with_evidence(svc, platform):
    # An action is promoted only past the precision gate (KNS P7); 3 of 3 has a
    # Wilson lower bound of 0.44, so the gate is lowered to that here.
    platform.knowledge.min_support, platform.knowledge.min_precision = 3, 0.4
    _improve(svc, 3)
    entries = platform.knowledge.playbook()
    e = next(x for x in entries if "set_objective_weights" in x["action"])
    assert e["helpful"] == 3 and e["status"] == "active"
    assert len({ev["episode"] for ev in e["evidence"]}) == 3
    # And the agent's context now carries it.
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    assert e["id"] in platform.knowledge.context_for_agent(svc.state(eid))


def test_knowledge_search_finds_rules_and_playbook(svc, platform):
    _improve(svc, 2)
    hits = platform.knowledge.query("set_objective_weights", 10)["hits"]
    kinds = {h["kind"] for h in hits}
    assert "playbook" in kinds or "wiki" in kinds
    rules = platform.knowledge.query("diffusion", 10)["hits"]
    assert any(h["kind"] == "rule" for h in rules)


def test_query_knowledge_is_an_action_and_recorded(svc):
    eid = new(svc)
    out = svc.execute(eid, "query_knowledge", {"query": "via cost"}, operator="local_model")
    assert "hits" in out["response"]
    assert svc.events(eid)[-1]["kind"] == "query"


def test_lint_agrees_with_incremental_counts(svc, platform):
    _improve(svc, 2)
    report = platform.knowledge.lint(svc)
    assert not [f for f in report["flagged"] if "drifted" in f["note"]]


def test_wiki_human_text_survives_regeneration(platform):
    k = platform.knowledge
    body = k.read_page("actions/solve_full.md")
    k.write_page("actions/solve_full.md", body.replace("(Write what you know", "Expert note: works.\n(Write what you know"))
    k.refresh_pages()
    assert "Expert note: works." in k.read_page("actions/solve_full.md")


# ----------------------------------------------------------- implicit brain
def test_predictor_learns_which_moves_help(svc, platform):
    for i in range(6):
        eid = new(svc)
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "set_objective_weights", {"via_cost": 1})
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "set_objective_weights", {"via_cost": 8})
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "finish", {"outcome": "success"})
    info = platform.predictor.train(svc)
    assert info["samples"] >= 12
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    ranking = platform.predictor.rank(svc.state(eid), candidates=[
        ("set_objective_weights", {"via_cost": 1}), ("set_objective_weights", {"via_cost": 8})])
    assert ranking[0]["params"] == {"via_cost": 1}


def test_sft_and_dpo_exports(svc, platform, tmp_path):
    _improve(svc, 1)
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    svc.override(eid, rejected={"action": "enable_dummy_slots", "params": {"count": 2}},
                 chosen={"action": "set_objective_weights", "params": {"via_cost": 1}}, note="n")
    svc.execute(eid, "solve_full", {})
    svc.execute(eid, "finish", {"outcome": "success"})
    sft = D.sft_records(svc)
    assert sft and sft[0]["messages"][0]["role"] == "system" and sft[0]["tools"]
    assert any(m.get("tool_calls") for m in sft[0]["messages"])
    dpo = D.dpo_records(svc)
    assert any(d["kind"] == "override" for d in dpo)
    path = D.write_jsonl(sft, tmp_path / "sft.jsonl")
    assert json.loads(path.read_text(encoding="utf-8").splitlines()[0])["id"]


def test_confidential_episodes_stay_out_of_exports(svc):
    eid = svc.create_episode(task="secret", config={"cell": "INV_X1"}, confidential=True)["id"]
    svc.execute(eid, "solve_full", {})
    svc.execute(eid, "finish", {"outcome": "success"})
    assert all(r["id"] != eid for r in D.sft_records(svc))
    assert any(r["id"] == eid for r in D.sft_records(svc, include_confidential=True))


# ----------------------------------------------------------------- agents
class FakeLLM:
    """Scripted tool calls in OpenAI format."""

    model = "fake"

    def __init__(self, calls):
        self.calls = list(calls)

    def chat(self, messages, tools=None, temperature=0.3):
        assert tools, "the agent must offer tools"
        if not self.calls:
            return {"content": "done", "tool_calls": None}
        name, args = self.calls.pop(0)
        return {"content": f"<think>hmm</think>trying {name}", "tool_calls": [
            {"id": f"c{len(self.calls)}", "type": "function",
             "function": {"name": name, "arguments": json.dumps(args)}}]}


def test_local_agent_drives_the_action_api_and_logs_dialogue(svc, platform):
    from cellgen_platform.agent import LocalAgent

    eid = svc.create_episode(task="improve", operator="local_model", config={"cell": "INV_X1"})["id"]
    llm = FakeLLM([("query_state", {}), ("solve_full", {}), ("set_objective_weights", {"via_cost": 1}),
                   ("solve_full", {}), ("finish", {"outcome": "success", "summary": "via cost 1 helps"})])
    LocalAgent(svc, platform.knowledge, platform.predictor, llm).run(eid, "improve")
    ep = svc.episode(eid, full=True)
    assert ep["status"] == "success"
    assert {e["operator"] for e in ep["events"]} == {"local_model"}
    roles = [m["role"] for m in ep["messages"]]
    assert roles[:2] == ["system", "user"] and "tool" in roles
    assert not any("<think>" in (m["content"] or "") for m in ep["messages"] if m["role"] == "assistant")


def test_agent_survives_a_bad_tool_call(svc, platform):
    from cellgen_platform.agent import LocalAgent

    eid = svc.create_episode(task="x", operator="local_model", config={"cell": "INV_X1"})["id"]
    llm = FakeLLM([("route_with_placement", {}), ("solve_full", {}), ("finish", {"outcome": "success"})])
    LocalAgent(svc, platform.knowledge, platform.predictor, llm).run(eid, "x")
    tool_msgs = [m for m in svc.messages(eid) if m["role"] == "tool"]
    assert "error" in tool_msgs[0]["content"]
    assert svc.episode(eid)["status"] == "success"


def test_scripted_policy_keeps_improvements_and_undoes_regressions(svc, platform):
    from cellgen_platform.agent import ScriptedPolicy

    eid = svc.create_episode(task="x", operator="local_model", config={"cell": "INV_X1"})["id"]
    ScriptedPolicy(max_tries=4).run(svc, eid, platform.predictor)
    ep = svc.episode(eid, full=True)
    assert ep["status"] in ("success", "abandoned", "unverified")
    assert ep["state"]["best_result"]["objective"] <= 1030


def test_agl_reward_is_verifier_gated():
    from cellgen_platform.rl.agl_agent import reward_of

    ok = {"state": {"best_result": {"verifier": {"pass": True}}}, "events": [
        {"result": {"status": "OPTIMAL", "objective": 100.0}}, {"result": {"status": "OPTIMAL", "objective": 90.0}}]}
    assert reward_of(ok) == pytest.approx(0.1 + 0.9 * 0.5)
    assert reward_of({"state": {"best_result": {"verifier": {"pass": False}}}, "events": []}) == -1.0


def test_weights_reset_to_the_architecture_default(svc):
    eid = new(svc)
    svc.execute(eid, "set_objective_weights", {"via_cost": 8, "metal_cost": 2})
    svc.execute(eid, "set_objective_weights", {"via_cost": 2, "reset_others": True})
    ov = svc.state(eid)["config"]["overrides"]
    assert ov.get("via_cost") == 2 and "metal_cost" not in ov


def test_test_split_episodes_do_not_teach_the_brain(svc, platform):
    for _ in range(3):
        eid = svc.create_episode(task="t", config={"cell": "INV_X1"}, split="test")["id"]
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "set_objective_weights", {"via_cost": 1})
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "finish", {"outcome": "success"})
    assert platform.knowledge.playbook() == []
    assert platform.db.one("SELECT COUNT(*) AS n FROM cases")["n"] == 0
    assert not platform.knowledge.lint(svc)["flagged"]


def test_a_relaxed_rule_is_not_a_verified_result(svc):
    eid = new(svc)
    svc.execute(eid, "relax_rule", {"rule_id": "placement.diffusion_alignment"})
    r = svc.execute(eid, "solve_full", {})["result"]
    assert r["status"] == "OPTIMAL" and not r["verifier"]["pass"]
    assert r["verifier"]["checks"]["rules_intact"]["relaxed"] == ["placement.diffusion_alignment"]
    svc.execute(eid, "restore_rule", {"rule_id": "placement.diffusion_alignment"})
    assert svc.execute(eid, "solve_full", {})["result"]["verifier"]["pass"]


def test_ablated_agent_has_no_brain_tools(svc, platform):
    from cellgen_platform.agent import LocalAgent

    pure = LocalAgent(svc, platform.knowledge, platform.predictor, FakeLLM([]), use_explicit=False, use_implicit=False)
    names = {t["function"]["name"] for t in pure.tools}
    assert "query_knowledge" not in names and "predict_effects" not in names
    eid = svc.create_episode(task="x", operator="local_model", config={"cell": "INV_X1"})["id"]
    LocalAgent(svc, platform.knowledge, platform.predictor,
               FakeLLM([("query_knowledge", {"query": "x"}), ("finish", {"outcome": "abandoned"})]),
               use_explicit=False, use_implicit=False).run(eid, "x")
    assert "not available" in [m for m in svc.messages(eid) if m["role"] == "tool"][0]["content"]
    assert not [e for e in svc.events(eid) if e["action"] == "query_knowledge"]


def test_best_solve_prefers_verified_over_unscored_placement(platform):
    """A placement-only solve has no score (NULL) and fails structure; it must
    not shadow a later verified routed solve when the episode closes."""
    svc = platform.service
    eid = svc.create_episode(task="two-stage", config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "solve_placement_only", {})
    svc.execute(eid, "route_with_placement", {})
    best = svc._best_solve(eid)
    assert best["action"] == "route_with_placement" and best["verifier"]["pass"]


def test_unfix_rejects_names_that_are_not_pinned(platform):
    svc = platform.service
    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "solve_full", {})
    svc.execute(eid, "route_with_placement", {})
    with pytest.raises(Exception, match="not pinned"):
        svc.execute(eid, "unfix_instances", {"names": ["M0S0"]})


def test_placement_only_is_not_a_model_gap(platform):
    """A placement has no wires by design. It fails verification (it is not a
    layout yet) but must not file 'pin net has no routing' as a model gap."""
    svc = platform.service
    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]
    r = svc.execute(eid, "solve_placement_only", {})["result"]
    v = r["verifier"]
    assert v["pass"] is False and v["checks"]["routed"]["pass"] is False
    assert v["checks"]["structure"]["pass"] is True and v["model_gaps"] == []
    assert platform.db.one("SELECT COUNT(*) AS n FROM model_gaps")["n"] == 0
    again = svc.execute(eid, "run_verifier", {})["response"]
    assert again["verifier"]["checks"]["routed"]["pass"] is False and again["verifier"]["model_gaps"] == []
    routed = svc.execute(eid, "route_with_placement", {})["result"]["verifier"]
    assert routed["pass"] and "routed" not in routed["checks"]


def test_stopping_from_the_workbench_hands_the_episode_over(platform):
    """A stop from the workbench is not an abandonment: the episode stays open
    for the person who pressed it, and finishing it records 人接手."""
    from cellgen_platform.agent import LocalAgent

    svc = platform.service
    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    # Asked before the turn and again when the model has answered; stop comes after the first solve.
    calls = iter([False, False, True])
    LocalAgent(svc, platform.knowledge, platform.predictor, FakeLLM([("solve_full", {})]),
               max_steps=5).run(eid, "t", should_stop=lambda: next(calls, True), close_on_stop=False)
    assert svc.episode(eid)["status"] == "open"
    svc.take_over(eid)
    svc.take_over(eid)  # idempotent
    assert svc.episode(eid)["tags"].count("taken_over") == 1
    svc.execute(eid, "finish", {"outcome": "success", "summary": "human finished"})
    assert svc.episode(eid)["status"] == "taken_over"
    with pytest.raises(ServiceError):
        svc.take_over(eid)


def test_a_job_stop_still_closes_the_episode(platform):
    from cellgen_platform.agent import LocalAgent

    svc = platform.service
    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    LocalAgent(svc, platform.knowledge, platform.predictor, FakeLLM([]), max_steps=3).run(
        eid, "t", should_stop=lambda: True)
    assert svc.episode(eid)["status"] == "abandoned"


def test_override_on_a_closed_episode_is_recorded_not_executed(platform):
    svc = platform.service
    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "solve_full", {}, "local_model")
    svc.execute(eid, "finish", {"outcome": "success"}, "local_model")
    n = len(svc.events(eid))
    out = svc.override(eid, {"action": "solve_full", "seq": 1}, {"action": "route_with_placement", "params": {}},
                       note="should have routed the fixed placement")
    assert out == {"overridden": True, "executed": False}
    evs = svc.events(eid)
    assert len(evs) == n + 1 and evs[-1]["kind"] == "override"


def test_agent_out_of_steps_keeps_its_verified_layout(platform):
    """Running out of steps after a verified solve is a success, not an abandonment."""
    from cellgen_platform.agent import LocalAgent

    svc = platform.service
    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    LocalAgent(svc, platform.knowledge, platform.predictor,
               FakeLLM([("solve_full", {}), ("query_state", {})]), max_steps=2).run(eid, "t")
    ep = svc.episode(eid)
    assert ep["status"] == "success" and "best verified objective" in ep["outcome_note"]


def test_giving_up_with_a_verified_layout_in_hand_is_a_success(platform):
    """A model that says "abandoned" after a layout passed every check still delivered it."""
    from cellgen_platform import datasets as D
    from cellgen_platform.agent import LocalAgent

    svc = platform.service

    def run(calls):
        eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
        LocalAgent(svc, platform.knowledge, platform.predictor, FakeLLM(calls)).run(eid, "t")
        return svc.episode(eid)

    ep = run([("solve_full", {}), ("set_objective_weights", {"metal_cost": 9}), ("solve_full", {}),
              ("finish", {"outcome": "abandoned", "summary": "no better one"})])
    assert ep["status"] == "success" and ep["outcome_note"].startswith("no better one [finished as abandoned")
    assert "step 1 is verified: objective 1030" in ep["outcome_note"]
    case = platform.db.one("SELECT outcome FROM cases WHERE episode_id=?", (ep["id"],))
    assert case["outcome"] == "success"
    assert ep["id"] not in {r["id"] for r in D.sft_records(svc)}       # but it is not a habit to teach
    assert run([("solve_full", {}), ("finish", {"outcome": "success"})])["id"] in {r["id"] for r in D.sft_records(svc)}

    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]   # a person's own word stands
    svc.execute(eid, "solve_full", {})
    svc.execute(eid, "finish", {"outcome": "abandoned"})
    assert svc.episode(eid)["status"] == "abandoned"


def test_repair_outcomes_fixes_only_a_models_verified_give_ups(platform):
    from cellgen_platform.check import run as check
    from cellgen_platform.migrate import repair_outcomes

    svc, ids = platform.service, {}
    for name, op, cfg in (("model", "local_model", {}), ("person", "human", {}),
                          ("nothing", "local_model", {"overrides": {"metal_cost": 9}})):
        ids[name] = svc.create_episode(task="t", operator=op, config={"cell": "INV_X1", **cfg})["id"]
        svc.execute(ids[name], "solve_full", {}, op)
        svc.close(ids[name], "abandoned", "gave up", op)            # how the old code recorded it
    path = platform.settings.data_dir / "episodes.sqlite"
    assert repair_outcomes(path, dry_run=True)["repaired"] == 1 and svc.episode(ids["model"])["status"] == "abandoned"
    assert [e["episode"] for e in repair_outcomes(path)["episodes"]] == [ids["model"]]
    assert {n: svc.episode(i)["status"] for n, i in ids.items()} == {
        "model": "success", "person": "abandoned", "nothing": "abandoned"}
    assert "gave up [recorded as abandoned until repaired" in svc.episode(ids["model"])["outcome_note"]
    assert platform.db.one("SELECT outcome FROM cases WHERE episode_id=?", (ids["model"],))["outcome"] == "success"
    assert check(platform.db, platform.settings.data_dir, platform.settings)["ok"]
    assert repair_outcomes(path)["repaired"] == 0


def test_agent_out_of_steps_with_nothing_verified_is_abandoned(platform):
    from cellgen_platform.agent import LocalAgent

    svc = platform.service
    eid = svc.create_episode(task="t", operator="local_model", config={"cell": "INV_X1"})["id"]
    LocalAgent(svc, platform.knowledge, platform.predictor,
               FakeLLM([("query_state", {})]), max_steps=1).run(eid, "t")
    assert svc.episode(eid)["status"] == "abandoned"


def test_loosening_a_rule_option_counts_as_relaxing_the_rule(svc):
    """set_solver_option must not be a side door around relax_rule."""
    eid = new(svc)
    svc.execute(eid, "set_solver_option", {"key": "MPO", "value": 0})
    r = svc.execute(eid, "solve_full", {})["result"]
    assert not r["verifier"]["pass"]
    assert r["verifier"]["checks"]["rules_intact"]["relaxed"] == ["pin.m1_minimum_pin_opening"]
    svc.execute(eid, "set_solver_option", {"key": "MPO", "value": 3})      # tightening is fine
    assert svc.execute(eid, "solve_full", {})["result"]["verifier"]["checks"]["rules_intact"]["pass"]


def test_rule_options_are_judged_against_the_process():
    from cellgen_platform.modelconfig import loosened_rules

    assert loosened_rules({"m0_pin_separation": False}) == []           # off by default: nothing lost
    assert loosened_rules({"m0_pin_separation": False}, {"m0_pin_separation": True}) == ["pin.m0_pin_separation"]
    assert loosened_rules({"MPO": 1}) == ["pin.m1_minimum_pin_opening"]
    assert loosened_rules({"limit_m2_usage": False, "insert_num_db": 2}) == []   # knobs, not rules


def test_the_process_cannot_change_inside_an_episode(svc):
    eid = new(svc)
    with pytest.raises(ServiceError, match="process is fixed"):
        svc.execute(eid, "load_cell", {"cell": "INV_X1", "preset": "CFET_4T_SH"})
    svc.execute(eid, "load_cell", {"cell": "NAND2_X1"})                  # another cell, same process: fine


INV_LAYOUT = {
    "pins": ["I", "ZN"],
    "placement": [
        {"name": "MM0S0", "x": 45.0, "y": 0.0, "flip": False, "width": 90.0, "height": 48.0,
         "src_net": "ZN", "drn_net": "VSS", "gate_net": "I", "model": "NMOS"},
        {"name": "MM1S0", "x": 45.0, "y": 96.0, "flip": False, "width": 90.0, "height": 48.0,
         "src_net": "ZN", "drn_net": "VDD", "gate_net": "I", "model": "PMOS"}],
    "segments": [
        {"net": "ZN", "a": [0, 0.0, 45.0], "b": [1, 0.0, 45.0]},
        {"net": "I", "a": [0, 48.0, 90.0], "b": [1, 48.0, 90.0]},
        {"net": "ZN", "a": [1, 0.0, 45.0], "b": [1, 0.0, 90.0]},
        {"net": "ZN", "a": [1, 0.0, 60.0], "b": [2, 0.0, 60.0]},
        {"net": "I", "a": [1, 48.0, 90.0], "b": [1, 48.0, 120.0]},
        {"net": "I", "a": [1, 48.0, 120.0], "b": [2, 48.0, 120.0]},
        {"net": "ZN", "a": [2, 0.0, 60.0], "b": [2, 144.0, 60.0]},
        {"net": "I", "a": [2, 0.0, 120.0], "b": [2, 144.0, 120.0]}],
}


def test_logical_lvs_reads_geometry_not_wire_labels():
    import copy

    from cellgen_platform.verifier import lvs_check

    assert lvs_check(INV_LAYOUT, "FinFET")["pass"] is True
    assert lvs_check(INV_LAYOUT, "GAA")["pass"] is None                  # unknown family: not covered
    # Relabelling every wire does not change what the geometry connects.
    lied = copy.deepcopy(INV_LAYOUT)
    for s in lied["segments"]:
        s["net"] = "ZN"
    assert lvs_check(lied, "FinFET")["pass"] is True
    # One extra M0 wire from the input's access point down to the output's: a short.
    short = copy.deepcopy(INV_LAYOUT)
    short["segments"].append({"net": "I", "a": [1, 0.0, 90.0], "b": [1, 48.0, 90.0]})
    assert any("short" in v for v in lvs_check(short, "FinFET")["violations"])
    # Upper and lower gates with different nets get a gate cut, so they are not shorted.
    split = copy.deepcopy(INV_LAYOUT)
    split["placement"][1]["gate_net"] = "I2"
    assert lvs_check(split, "FinFET")["pass"] is True
    opened = copy.deepcopy(INV_LAYOUT)
    opened["placement"][1]["src_net"] = "ZN"
    opened["placement"][1]["drn_net"] = "ZN"   # the P drain now claims ZN but no wire takes it there
    assert any(v.startswith("open: net ZN") or "short" in v for v in lvs_check(opened, "FinFET")["violations"])


def _tr(name, model, x, y, h, w, flip, s, g, d, tier=None):
    t = {"name": name, "model": model, "x": x, "y": y, "width": w, "height": h, "flip": flip,
         "src_net": s, "gate_net": g, "drn_net": d}
    if tier:
        t["tier"] = tier
    return t


def _seg(net, a, b):
    return {"net": net, "a": list(a), "b": list(b)}


# NAND2_X1 as the engine routed it (CFET_4T_SH, verified; from the episode database).
CFET_NAND2 = {
    "layer_names": ["BPC", "PC", "M0", "M1", "M2"],
    "placement": [_tr("MM3S0", "NMOS", 135.0, 0.0, 144.0, 90.0, False, "net16", "A2", "VSS"),
                  _tr("MM2S0", "NMOS", 45.0, 0.0, 144.0, 90.0, False, "ZN", "A1", "net16"),
                  _tr("MM1S0", "PMOS", 135.0, 0.0, 144.0, 90.0, False, "ZN", "A2", "VDD"),
                  _tr("MM0S0", "PMOS", 45.0, 0.0, 144.0, 90.0, True, "ZN", "A1", "VDD")],
    "segments": [_seg("A2", (0, 0, 180), (1, 0, 180)), _seg("ZN", (0, 144, 45), (1, 144, 45)),
                 _seg("A1", (0, 144, 90), (1, 144, 90)), _seg("A2", (1, 0, 180), (1, 48, 180)),
                 _seg("A2", (1, 0, 180), (2, 0, 180)), _seg("A1", (1, 96, 90), (1, 144, 90)),
                 _seg("A1", (1, 96, 90), (2, 96, 90)), _seg("ZN", (1, 96, 135), (1, 144, 135)),
                 _seg("ZN", (1, 144, 45), (2, 144, 45)), _seg("ZN", (1, 144, 135), (2, 144, 135)),
                 _seg("A2", (2, 0, 180), (2, 0, 225)), _seg("A2", (2, 0, 180), (3, 0, 180)),
                 _seg("A1", (2, 96, 90), (2, 96, 120)), _seg("A1", (2, 96, 120), (3, 96, 120)),
                 _seg("ZN", (2, 144, 45), (2, 144, 135)), _seg("ZN", (2, 144, 60), (3, 144, 60)),
                 _seg("ZN", (3, 0, 60), (3, 144, 60)), _seg("A1", (3, 0, 120), (3, 144, 120)),
                 _seg("A2", (3, 0, 180), (3, 144, 180))],
}

QFET_NAND2 = {
    "layer_names": ["BM1", "BM0", "BPC1", "H0", "H1", "PC1", "M0", "M1"],
    "placement": [_tr("MM3S0", "NMOS", 42.0, 0.0, 48.0, 84.0, False, "net16", "A2", "VSS", "PC1"),
                  _tr("MM2S0", "NMOS", 42.0, 0.0, 48.0, 84.0, True, "ZN", "A1", "net16", "BPC1"),
                  _tr("MM1S0", "PMOS", 42.0, 96.0, 48.0, 84.0, True, "ZN", "A2", "VDD", "PC1"),
                  _tr("MM0S0", "PMOS", 42.0, 96.0, 48.0, 84.0, True, "ZN", "A1", "VDD", "BPC1")],
    "segments": [_seg("ZN", (1, 48, 126), (2, 48, 126)), _seg("A1", (1, 96, 84), (2, 96, 84)),
                 _seg("net16", (2, 0, 42), (5, 0, 42)), _seg("A1", (2, 48, 84), (2, 96, 84)),
                 _seg("ZN", (2, 48, 126), (2, 96, 126)), _seg("ZN", (2, 96, 126), (5, 96, 126)),
                 _seg("A2", (5, 48, 84), (6, 48, 84)), _seg("A2", (6, 48, 42), (6, 48, 84)),
                 _seg("A2", (6, 48, 42), (7, 48, 42)), _seg("A2", (6, 96, 42), (7, 96, 42)),
                 _seg("A2", (7, 48, 42), (7, 96, 42))],
}


def test_logical_lvs_covers_cfet_and_qfet():
    import copy

    from cellgen_platform.verifier import lvs_check

    assert lvs_check(CFET_NAND2, "CFET")["pass"] is True
    # The via from the NMOS output (BPC) up to PC at the top boundary row passes the
    # PMOS VDD drain's column there; the top device is reached on middle rows only.
    no_via = copy.deepcopy(CFET_NAND2)
    no_via["segments"] = [s for s in no_via["segments"] if s["a"] != [0, 144, 45]]
    assert any(v.startswith("open: net ZN") for v in lvs_check(no_via, "CFET")["violations"])
    bridge = copy.deepcopy(CFET_NAND2)
    # Extend that via's PC landing down to the middle rows: now it reaches the VDD drain.
    bridge["segments"].append(_seg("ZN", (1, 48, 45), (1, 144, 45)))
    assert any("VDD" in v and "ZN" in v for v in lvs_check(bridge, "CFET")["violations"])

    assert lvs_check(QFET_NAND2, "QFET")["pass"] is True
    # The two NMOS tiers meet only through the stacked via on net16.
    cut = copy.deepcopy(QFET_NAND2)
    cut["segments"] = [s for s in cut["segments"] if s["net"] != "net16"]
    assert any(v.startswith("open: net net16") for v in lvs_check(cut, "QFET")["violations"])
    unnamed = copy.deepcopy(QFET_NAND2)
    del unnamed["layer_names"]
    assert lvs_check(unnamed, "QFET")["pass"] is None


# ------------------------------------------------- integration regressions
def test_a_solve_without_a_layout_is_not_verified():
    from cellgen_platform import verifier as V
    assert V.verify("OPTIMAL", None)["pass"] is False
    assert V.verify("OPTIMAL", {"placement": [], "segments": []}, routed=False)["pass"] is False
    # An unsolved run has nothing to check: that is the solver's verdict alone.
    assert V.verify("INFEASIBLE", None)["checks"]["structure"]["pass"] is None


def test_query_action_passes_the_operator_to_the_knowledge_base(svc):
    seen = []
    svc.knowledge_query = lambda q, n, st, operator="local_model", episode_id=None: \
        seen.append((operator, episode_id)) or {"hits": []}
    eid = svc.create_episode(operator="cloud_model", config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "query_knowledge", {"query": "via cost"}, operator="cloud_model")
    assert seen == [("cloud_model", eid)]


def test_confidential_episodes_do_not_train_the_predictor(svc, platform):
    from cellgen_platform.predictor import build_samples, count_samples

    for secret in (False, True):
        eid = svc.create_episode(config={"cell": "INV_X1"}, confidential=secret)["id"]
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "set_objective_weights", {"via_cost": 1})
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "finish", {"outcome": "success"})
    samples = build_samples(svc)
    assert len(samples) == 1 == count_samples(platform.db)
    assert svc.episode(samples[0]["episode"])["confidential"] in (0, False)
