import copy
import json

import pytest

from cellgen_platform.config import REPO_ROOT, Settings
from cellgen_platform.platform import Platform
from cellgen_platform.service import ServiceError

LEFT = json.loads((REPO_ROOT / "engine/src/cellgen/algebra/specs/prohibit_left_boundary.json").read_text(encoding="utf-8"))
BUILTIN = "routing.prohibit_routing_to_left_cell_boundaries"


def spec(**kw):
    s = copy.deepcopy(LEFT)
    s.update(kw)
    return s


def test_engine_specs_are_platform_blocks(platform):
    blocks = {b["id"]: b for b in platform.blocks.list()}
    b = blocks["prohibit_left_boundary"]
    assert b["kind"] == "algebra" and b["valid"] and "count" in b["canonical"]
    mounted = platform.blocks.resolve("prohibit_left_boundary")
    assert "register(Spec.from_json" in mounted.source
    compile(mounted.source, "x.py", "exec")  # the generated plugin is valid Python


def test_validate_is_static_and_finds_duplicates(platform):
    a = platform.algebra.analyse(spec(id="my_left_ban"))
    assert a["ok"] and a["duplicate_of"] == "prohibit_left_boundary"
    bad = platform.algebra.analyse(spec(statements=[{"assert": {"count": {"of": {"cols": {}}, "op": "==", "k": 0}}}]))
    assert not bad["ok"] and bad["errors"]


def test_compose_block_action_mounts_and_relaxes_the_replaced_rule(svc, platform):
    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]
    s = spec(id="left_ban_two", statements=[{"assert": {"count": {"of": {"edges": {"col": 0, "match": "along"}},
                                                                "op": "==", "k": 0}}}])
    svc.execute(eid, "compose_block", {"spec": s, "replaces": BUILTIN}, operator="local_model")
    cfg = svc.state(eid)["config"]
    assert [b["id"] for b in cfg["blocks"]] == ["left_ban_two"]
    assert BUILTIN in cfg["disabled_builtins"]
    saved = platform.algebra.get("left_ban_two")
    assert saved["origin"] == "platform" and saved["author"] == "local_model" and saved["replaces"] == BUILTIN


def test_compose_recognises_a_known_constraint(svc):
    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "compose_block", {"spec": spec(id="renamed_left_ban")})
    assert [b["id"] for b in svc.state(eid)["config"]["blocks"]] == ["prohibit_left_boundary"]


def test_missing_primitive_is_refused_and_counted(svc, platform):
    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]
    s = spec(id="eol_try", statements=[{"assert": {"segment_end": {}}}])
    with pytest.raises(ServiceError) as exc:
        svc.execute(eid, "compose_block", {"spec": s}, operator="cloud_model")
    assert exc.value.status == 422 and "segment_end" in str(exc.value)
    assert svc.events(eid)[-1]["kind"] == "rejected"
    demand = {r["primitive"]: r for r in platform.algebra.primitive_demand()}
    assert demand["segment_end"]["requests"] == 1 and not demand["segment_end"]["implemented"]
    assert demand["segment_end"]["blocks_builtins"]  # from the coverage experiment


def test_coverage_map_joins_paper_and_registry(platform):
    cov = platform.algebra.coverage_map([r["id"] for r in platform.rules()])
    assert cov["in_scope"] == 36 and cov["composable"] == 20
    row = next(r for r in cov["rows"] if r["coverage_id"].endswith("prohibit_routing_to_left_cell_boundaries"))
    assert row["builtin_id"] == BUILTIN and row["tier"] == "expressible"


def test_proof_on_the_real_engine(tmp_path):
    p = Platform(Settings(data_dir=tmp_path / "data", engine_src=REPO_ROOT / "engine"))
    out = p.algebra.prove(p.runner, "prohibit_left_boundary", BUILTIN, "FinFET_4T_SH", ["INV_X1"], 60)
    row = out["cells"][0]
    assert row["baseline"]["objective"] == row["candidate"]["objective"], row
    assert out["verdict"] == "equivalent", row
    assert p.algebra.coverage_map([r["id"] for r in p.rules()])["proven"] == 1


def test_a_rule_replaced_by_a_proven_block_still_verifies(tmp_path):
    p = Platform(Settings(data_dir=tmp_path / "data", engine_src=REPO_ROOT / "engine"))
    svc = p.service
    eid = svc.create_episode(task="t", config={"cell": "INV_X1"})["id"]
    svc.execute(eid, "compose_block", {"spec": LEFT, "replaces": BUILTIN})
    assert not svc.execute(eid, "solve_full", {})["result"]["verifier"]["pass"]  # not proven yet
    assert p.algebra.prove(p.runner, "prohibit_left_boundary", BUILTIN, "FinFET_4T_SH", ["INV_X1"], 60)["verdict"] == "equivalent"
    assert svc.execute(eid, "solve_full", {})["result"]["verifier"]["pass"]
