from cellgen_platform.score import edge_counts, score

VAR = """Debugging variable information:
1    edge_(0, 0, 0)_(0, 48, 0)
1    edge_(0, 48, 0)_(1, 48, 0)
1    edge_(1, 48, 0)_(3, 48, 0)
0    edge_(1, 0, 0)_(2, 0, 0)
"""


def test_edges_are_counted_by_layer_distance():
    assert edge_counts(VAR) == {"wire": 1, "via": 1, "far": 1}


def test_default_costs_score_is_the_objective(tmp_path):
    assert score("FinFET_4T_SH", {}, 3040.0, None) == {"score": 3040.0, "exact": True, "edges": None}


def test_reweighting_is_undone(tmp_path):
    v = tmp_path / "a.var"
    v.write_text(VAR)
    # FinFET: every cross-layer edge is a via. Used via 1 -> reference 5 on 2 vias = +8.
    assert score("FinFET_4T_SH", {"via_cost": 1}, 100.0, v)["score"] == 108.0
    # QFET: adjacent via 3, far edge 5. Used via 1, far 5 -> +2.
    assert score("QFET_4T_SH", {"via_cost": 1}, 100.0, v)["score"] == 102.0


def test_cfet_via_reweighting_has_no_exact_score(tmp_path):
    v = tmp_path / "a.var"
    v.write_text(VAR)
    assert score("CFET_4T_SH", {"via_cost": 2}, 100.0, v)["score"] is None
    assert score("CFET_4T_SH", {"metal_cost": 3}, 100.0, v)["score"] == 98.0
