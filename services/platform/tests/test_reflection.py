"""ACE reflector / curator on the explicit brain, with a scripted model."""

from __future__ import annotations

import json

from cellgen_platform import reflection as R


def new(svc, **kw):
    return svc.create_episode(task="t", config={"cell": "INV_X1", **kw.pop("config", {})}, **kw)["id"]


class ScriptedModel:
    """Answers Reflector, refine and Curator prompts from fixed JSON."""

    def __init__(self, reflection: dict, operations: list[dict], refined: dict | None = None):
        self.reflection, self.operations, self.refined = reflection, operations, refined
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if prompt.startswith("Here is your previous reflection"):
            return json.dumps(self.refined or self.reflection)
        if "You are the Curator" in prompt:
            return "<think>hmm</think>```json\n" + json.dumps({"reasoning": "r", "operations": self.operations}) + "\n```"
        return json.dumps(self.reflection)


INSIGHT = "When a small cell is solved, raise via_cost to 1 then solve_full; fewer vias cut the cost by about 20."


def _episode_with_bullet(svc, platform, bullet_id=None, improve=True):
    eid = new(svc)
    if bullet_id:
        svc.record_message(eid, "user", f"Playbook:\n  [{bullet_id}] DO something")
    svc.execute(eid, "solve_full", {})
    if improve:
        svc.execute(eid, "set_objective_weights", {"via_cost": 1})
        svc.execute(eid, "solve_full", {})
    svc.execute(eid, "finish", {"outcome": "success"})
    return eid


def _reflection(tags=()):
    return {"reasoning": "r", "error_identification": "none", "root_cause": "-", "correct_approach": "-",
            "key_insight": INSIGHT, "bullet_tags": [{"id": i, "tag": t} for i, t in tags]}


def test_parse_json_tolerates_fences_think_and_trailing_text():
    assert R.parse_json('<think>{"x":1}</think> ok ```json\n{"a": {"b": "}"}}\n``` bye') == {"a": {"b": "}"}}
    assert R.parse_json("no json here") is None


def test_curator_adds_an_insight_and_the_agent_sees_it_unproven(svc, platform):
    k = platform.knowledge
    k.llm = ScriptedModel(_reflection(), [{"type": "ADD", "conditions": ["size:small"], "content": INSIGHT},
                                          {"type": "UPDATE", "conditions": [], "content": "rewrite everything"},
                                          {"type": "ADD", "conditions": ["made:up"], "content": "x"}])
    _episode_with_bullet(svc, platform)
    insights = [e for e in k.playbook() if e["kind"] == "insight"]
    assert [e["advice"] for e in insights] == [INSIGHT]          # UPDATE and the junk ADD were refused
    assert insights[0]["status"] == "candidate" and insights[0]["source"] == "curator"
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    ctx = k.context_for_agent(svc.state(eid))
    assert f"[{insights[0]['id']}] UNPROVEN insight" in ctx


def test_reflector_refines_then_stops_when_nothing_changes(svc, platform):
    k = platform.knowledge
    k.reflector_rounds = 4
    model = ScriptedModel(_reflection(), [])
    k.llm = model
    _episode_with_bullet(svc, platform)
    kinds = [("refine" if p.startswith("Here is your previous") else
              "curate" if "You are the Curator" in p else "reflect") for p in model.prompts]
    assert kinds == ["reflect", "refine", "curate"]              # identical refinement ends the loop


def test_a_repeated_lesson_is_merged_not_appended(svc, platform):
    k = platform.knowledge
    k.llm = ScriptedModel(_reflection(), [{"type": "ADD", "conditions": ["size:small"], "content": INSIGHT}])
    _episode_with_bullet(svc, platform)
    k.llm = ScriptedModel(_reflection(), [{"type": "ADD", "conditions": ["size:small"],
                                           "content": INSIGHT.replace("about 20", "about 20.")}])
    _episode_with_bullet(svc, platform)
    assert len([e for e in k.playbook() if e["kind"] == "insight"]) == 1
    assert platform.db.one("SELECT COUNT(*) AS n FROM playbook_log WHERE op='DEDUP'")["n"] == 1


def test_bullet_tags_count_only_when_the_verifier_backs_them(svc, platform):
    k = platform.knowledge
    k.llm = ScriptedModel(_reflection(), [{"type": "ADD", "conditions": ["size:small"], "content": INSIGHT}])
    _episode_with_bullet(svc, platform)
    iid = next(e["id"] for e in k.playbook() if e["kind"] == "insight")

    # Shown, tagged helpful, and the episode verified: counted with its source.
    k.llm = ScriptedModel(_reflection([(iid, "helpful"), ("in-9999", "helpful")]), [])
    eid = _episode_with_bullet(svc, platform, iid)
    e = next(x for x in k.playbook() if x["id"] == iid)
    assert e["helpful"] == 1 and e["evidence"][-1] == {"episode": eid, "seq": None, "verdict": "helpful",
                                                       "source": "reflector"}

    # Tagged helpful on an episode with no solve at all: not admissible.
    k.llm = ScriptedModel(_reflection([(iid, "helpful")]), [])
    eid2 = new(svc)
    svc.record_message(eid2, "user", f"[{iid}] DO it")
    svc.execute(eid2, "finish", {"outcome": "abandoned"})
    assert next(x for x in k.playbook() if x["id"] == iid)["helpful"] == 1
    log = platform.db.one("SELECT detail FROM playbook_log WHERE op='REFLECTED' AND episode_id=?", (eid2,))
    assert json.loads(log["detail"])["ignored"][0]["why"] == "not backed by the verifier"


def test_insights_promote_like_any_entry(svc, platform):
    k = platform.knowledge                                       # threshold is 2 in the fixture
    k.llm = ScriptedModel(_reflection(), [{"type": "ADD", "conditions": ["size:small"], "content": INSIGHT}])
    _episode_with_bullet(svc, platform)
    iid = next(e["id"] for e in k.playbook() if e["kind"] == "insight")
    k.llm = ScriptedModel(_reflection([(iid, "helpful")]), [])
    _episode_with_bullet(svc, platform, iid)
    _episode_with_bullet(svc, platform, iid)
    assert next(x for x in k.playbook() if x["id"] == iid)["status"] == "active"


def test_offline_epochs_do_not_count_the_same_evidence_twice(svc, platform):
    k = platform.knowledge
    k.llm = ScriptedModel(_reflection(), [{"type": "ADD", "conditions": ["size:small"], "content": INSIGHT}])
    _episode_with_bullet(svc, platform)
    iid = next(e["id"] for e in k.playbook() if e["kind"] == "insight")
    k.llm = None
    _episode_with_bullet(svc, platform, iid)                     # closed without a reflector
    k.llm = ScriptedModel(_reflection([(iid, "helpful")]), [])
    out = k.reflect_offline(svc, epochs=3)
    assert out["episodes"] == 6
    assert next(x for x in k.playbook() if x["id"] == iid)["helpful"] == 1


def test_refine_merges_near_duplicates_and_keeps_the_evidence(svc, platform):
    k = platform.knowledge
    a = k._add_insight(["size:small"], INSIGHT, None)["id"]
    k.dedup_threshold = 0.99                                     # let a near-copy in, then refine at 0.8
    b = k._add_insight(["size:small"], INSIGHT + " Works on INV.", None)["id"]
    k._count(b, "helpful", "ep_x", None, source="reflector")
    k.dedup_threshold = 0.8
    out = k.refine(force=True)
    assert out["merged"] == [{"from": a, "into": b}]
    kept = {e["id"]: e for e in k.playbook()}
    assert kept[a]["status"] == "retired" and kept[b]["helpful"] == 1


def test_lint_ignores_insights(svc, platform):
    k = platform.knowledge
    k._add_insight(["size:small"], INSIGHT, None)
    assert k.lint(svc)["flagged"] == []


def test_ungated_ablation_counts_unbacked_tags_and_insights_go_live(svc, platform):
    """Experiment 1's ACE-style variant: the same reflections, no verifier gate."""
    k = platform.knowledge
    k.gated = False
    k.llm = ScriptedModel(_reflection(), [{"type": "ADD", "conditions": ["size:small"], "content": INSIGHT}])
    _episode_with_bullet(svc, platform)
    ins = next(e for e in k.playbook() if e["kind"] == "insight")
    assert ins["status"] == "active"                              # live without evidence
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    ctx = k.context_for_agent(svc.state(eid))
    # Live, but never labelled VERIFIED: that word is earned by verified solves.
    assert f"[{ins['id']}] UNPROVEN" in ctx and "VERIFIED" not in ctx

    k.llm = ScriptedModel(_reflection([(ins["id"], "helpful")]), [])
    eid2 = new(svc)
    svc.record_message(eid2, "user", f"[{ins['id']}] DO it")
    svc.execute(eid2, "finish", {"outcome": "abandoned"})        # nothing solved, nothing verified
    assert next(x for x in k.playbook() if x["id"] == ins["id"])["helpful"] == 1


def test_predictor_never_trains_on_the_test_split(svc, platform):
    from cellgen_platform.predictor import build_samples
    for split in ("train", "test"):
        eid = new(svc, split=split)
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "set_objective_weights", {"via_cost": 1})
        svc.execute(eid, "solve_full", {})
        svc.execute(eid, "finish", {"outcome": "success"})
    assert build_samples(svc) and all(s["split"] == "train" for s in build_samples(svc))


def test_unproven_insights_are_not_crowded_out_by_candidate_actions(svc, platform):
    """Many candidate action entries used to fill the top-N, so no insight was ever shown."""
    k = platform.knowledge
    k.llm = ScriptedModel(_reflection(), [{"type": "ADD", "conditions": [], "content": INSIGHT}])
    _episode_with_bullet(svc, platform)
    for i in range(20):
        k.db.execute("INSERT INTO playbook (id, created_at, updated_at, condition, advice, action, conditions,"
                     " evidence, applies_to) VALUES (?,?,?,?,?,?,?,?,?)",
                     (f"pb-9{i:03d}", "t", "t", "", "x", f"solve_full{{\"k\": {i}}}", "[]", "[]", "{}"))
    eid = new(svc)
    svc.execute(eid, "solve_full", {})
    ctx = k.context_for_agent(svc.state(eid))
    ins = next(e for e in k.playbook() if e["kind"] == "insight")
    assert f"[{ins['id']}] UNPROVEN insight" in ctx and "VERIFIED" not in ctx


def test_infeasible_hint_stops_pushing_dummies_once_they_are_allowed():
    from cellgen_platform.modelconfig import ModelConfig
    from cellgen_platform.service import _short_error
    base = dict(preset="FinFET_2M0_SH", cell="NOR3_X1")
    plain = _short_error("INFEASIBLE", "log", ModelConfig(**base))
    assert "enable_dummy_slots 2, then 4" in plain
    with_dummies = _short_error("INFEASIBLE", "log", ModelConfig(**base, overrides={"insert_num_db": 4}))
    assert "4 dummy slots" in with_dummies and "then 4" not in with_dummies
