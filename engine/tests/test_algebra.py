"""The constraint algebra: validation, canonical form, and equivalence.

The claim the algebra has to earn is that a constraint written as data builds
the SAME model as the hand-written Python it replaces. Two tests make that
concrete, and a third keeps them honest:

  * ``TestEquivalence`` disables a built-in, substitutes its algebra form, and
    compares objectives. Objective -- not geometry: ``docs/solve-reproducibility.md``
    measured that repeated solves reach equal-cost but different layouts, so a
    geometry assertion would fail for reasons unrelated to the algebra.
  * ``test_control_differs`` disables the same built-in with NO replacement and
    asserts the objective MOVES. Without it, "objectives match" would also pass
    if the constraint were inert, and the equivalence test would prove nothing.
  * ``TestSelectorFidelity`` goes further than the objective: it compares the
    actual set of edge variables, on a real instance, against what the
    hand-written constraint gathers. Equal objectives can coincide; equal sets
    cannot.

That last test is also what caught the along/touch distinction. The built-in
bans edges with EITHER endpoint on the boundary column (26 edges); selecting
edges lying ALONG that column finds 18. Both "work" -- only one is right.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from src.cellgen import plugins  # noqa: E402
from src.cellgen.algebra import Spec, check  # noqa: E402
from src.cellgen.algebra.terms import SCHEMA, AlgebraError  # noqa: E402
from src.cellgen.plugins import registry  # noqa: E402
from src.cellgen.run import run  # noqa: E402

STABLE = ["max_time.value=true", "max_time.time=120"]
SPEC_DIR = REPO_ROOT / "src" / "cellgen" / "algebra" / "specs"
BUILTIN = "routing.prohibit_routing_to_left_cell_boundaries"


def objective_of(res_path: Path) -> float:
    return float(res_path.read_text().splitlines()[0].split(":")[1])


def spec_json(statements, params=None):
    return {"schema": SCHEMA, "id": "t", "stage": "post_routing",
            "tech": ["FinFET"], "params": params or {}, "statements": statements}


@pytest.fixture(autouse=True)
def _clean_registry():
    prev = Path.cwd()
    os.chdir(REPO_ROOT)
    registry.clear()
    plugins.set_active([])
    yield
    registry.clear()
    plugins.set_active([])
    os.chdir(prev)


class TestValidation:
    """Every error here is one an opaque Python plugin only reveals at runtime."""

    def test_count_of_an_index_set_is_a_type_error(self):
        problems = check(Spec.from_json(spec_json(
            [{"assert": {"count": {"of": {"cols": {}}, "op": "<=", "k": 1}}}])))
        assert any("index set" in p for p in problems)

    def test_unbound_reference(self):
        problems = check(Spec.from_json(spec_json(
            [{"assert": {"count": {"of": {"vias": {"col": "$col"}},
                                   "op": "<=", "k": 1}}}])))
        assert any("$col is not bound" in p for p in problems)

    def test_misspelled_selector_argument(self):
        # The dangerous case: an ignored filter would select everything.
        problems = check(Spec.from_json(spec_json(
            [{"assert": {"count": {"of": {"edges": {"collumn": 3}},
                                   "op": "<=", "k": 1}}}])))
        assert any("no argument 'collumn'" in p for p in problems)

    def test_enum_values_are_checked(self):
        problems = check(Spec.from_json(spec_json(
            [{"per": [{"var": "c", "in": {"cols": {"parity": "diagonal"}}}],
              "assert": {"count": {"of": {"vias": {"col": "$c"}},
                                   "op": "<=", "k": 1}}}])))
        assert any("parity must be one of" in p for p in problems)

    def test_per_rejects_a_var_selector(self):
        problems = check(Spec.from_json(spec_json(
            [{"per": [{"var": "e", "in": {"edges": {}}}],
              "assert": {"count": {"of": {"vias": {}}, "op": "<=", "k": 1}}}])))
        assert any("index set" in p for p in problems)

    def test_shadowed_binding(self):
        problems = check(Spec.from_json(spec_json(
            [{"per": [{"var": "c", "in": {"cols": {}}},
                      {"var": "c", "in": {"rows": {}}}],
              "assert": {"count": {"of": {"vias": {"col": "$c"}},
                                   "op": "<=", "k": 1}}}])))
        assert any("shadows" in p for p in problems)

    def test_missing_primitive_names_itself(self):
        """A gap the coverage experiment found must fail by name, not by parse error."""
        with pytest.raises(AlgebraError, match="run_length"):
            Spec.from_json(spec_json(
                [{"assert": {"run_length": {"of": {"edges": {}}, "min": 3}}}]))

    def test_valid_spec_has_no_problems(self):
        assert check(Spec.from_json(spec_json(
            [{"per": [{"var": "zi", "in": {"tiers": {}}}],
              "assert": {"count": {"of": {"vias": {"tier": "$zi"}},
                                   "op": "<=", "k": "$cap"}}}],
            params={"cap": 1}))) == []


class TestCanonicalForm:
    """Identity by meaning -- how a 'new' rule is recognised as one we have."""

    def test_round_trip_is_stable(self):
        for path in sorted(SPEC_DIR.glob("*.json")):
            spec = Spec.load(path)
            assert Spec.from_json(spec.to_json()).canonical() == spec.canonical()

    def test_argument_order_does_not_change_identity(self):
        a = Spec.from_json(spec_json(
            [{"assert": {"count": {"of": {"edges": {"col": 0, "row": 2}},
                                   "op": "==", "k": 0}}}]))
        b = Spec.from_json(spec_json(
            [{"assert": {"count": {"of": {"edges": {"row": 2, "col": 0}},
                                   "op": "==", "k": 0}}}]))
        assert a.canonical() == b.canonical()

    def test_different_meaning_is_a_different_identity(self):
        a = Spec.from_json(spec_json(
            [{"assert": {"count": {"of": {"edges": {"col": 0, "match": "touch"}},
                                   "op": "==", "k": 0}}}]))
        b = Spec.from_json(spec_json(
            [{"assert": {"count": {"of": {"edges": {"col": 0, "match": "along"}},
                                   "op": "==", "k": 0}}}]))
        assert a.canonical() != b.canonical()


class TestShippedSpecs:
    def test_every_shipped_spec_validates(self):
        found = sorted(SPEC_DIR.glob("*.json"))
        assert found, "no algebra specs shipped"
        for path in found:
            assert check(Spec.load(path)) == [], path.name


def _algebra_plugin_dir(tmp_path: Path, disable: str | None,
                        enable: str | None) -> Path:
    d = tmp_path / "plug"
    d.mkdir(parents=True, exist_ok=True)
    (d / "load_algebra.py").write_text(
        "from src.cellgen.algebra.plugin import register_dir\n"
        f"register_dir({str(SPEC_DIR)!r})\n")
    manifest: dict = {}
    if disable:
        manifest["builtins"] = [{"id": disable, "enabled": False}]
    manifest["plugins"] = ([{"id": enable, "enabled": True, "order": 10}]
                           if enable else [])
    (d / "manifest.json").write_text(json.dumps(manifest))
    return d


@pytest.mark.slow
class TestEquivalence:
    """An algebra constraint must build the same model as the Python it replaces."""

    def test_algebra_form_reproduces_the_builtin(self, tmp_path):
        base = tmp_path / "base"
        run("FinFET_4T_SH", ["INV_X1"], base, overrides=STABLE)
        baseline = objective_of(base / "result" / "INV_X1.res")

        swapped = tmp_path / "swapped"
        run("FinFET_4T_SH", ["INV_X1"], swapped, overrides=STABLE,
            plugin_dir=_algebra_plugin_dir(tmp_path, BUILTIN, "prohibit_left_boundary"))
        assert objective_of(swapped / "result" / "INV_X1.res") == baseline

    def test_control_differs(self, tmp_path):
        """Disabling the built-in with no replacement MUST move the objective.

        Without this, the test above would pass even if the constraint did
        nothing at all.
        """
        base = tmp_path / "base"
        run("FinFET_4T_SH", ["INV_X1"], base, overrides=STABLE)
        baseline = objective_of(base / "result" / "INV_X1.res")

        off = tmp_path / "off"
        run("FinFET_4T_SH", ["INV_X1"], off, overrides=STABLE,
            plugin_dir=_algebra_plugin_dir(tmp_path, BUILTIN, None))
        assert objective_of(off / "result" / "INV_X1.res") != baseline


@pytest.mark.slow
class TestSelectorFidelity:
    """Stronger than equal objectives: the selector picks the same variables."""

    def test_selector_matches_what_the_builtin_gathers(self, tmp_path):
        verdict = tmp_path / "verdict.json"
        d = tmp_path / "plug"
        d.mkdir(parents=True, exist_ok=True)
        (d / "cmp.py").write_text(f'''
import json
from pathlib import Path
from src.cellgen.plugins import constraint
from src.cellgen.algebra.resolve import Env, resolve_vars
from src.cellgen.algebra.terms import Selector

@constraint(id="cmp_left_boundary", stage="pre_routing", tech=["FinFET"],
            description="set-equality probe")
def cmp_left_boundary(inst, params):
    hand = [inst.edge_vars[(u, v)] for u, v in inst.lgg.edges()
            if u[2] == 0 or v[2] == 0]
    touch = resolve_vars(Selector("edges", {{"col": 0, "match": "touch"}}),
                         inst, Env(), "probe")
    along = resolve_vars(Selector("edges", {{"col": 0, "match": "along"}}),
                         inst, Env(), "probe")
    names = lambda vs: sorted(v.Name() for v in vs)
    Path({str(verdict)!r}).write_text(json.dumps({{
        "hand": names(hand), "touch": names(touch), "along": names(along)}}))
''')
        run("FinFET_4T_SH", ["INV_X1"], tmp_path / "out", overrides=STABLE,
            plugin_dir=d)

        got = json.loads(verdict.read_text())
        assert got["touch"] == got["hand"], "algebra selected a different edge set"
        assert got["hand"], "probe gathered nothing -- the test would be vacuous"
        # The distinction is real, not academic: along is a strict subset here.
        assert got["along"] != got["hand"]
        assert set(got["along"]) < set(got["hand"])
