"""算法注册表单测：完整性 + 每条 ready 算法可用默认参数复算。"""

import pytest

from solution_writer.services.calc import engine, list_algorithms
from solution_writer.services.calc.registry import DRAFT, READY, REGISTRY


def test_registry_keys_unique_and_cover_nine_items():
    keys = [algo.key for algo in list_algorithms()]
    assert len(keys) == len(set(keys))
    assert len(keys) == 12
    assert sum(1 for algo in list_algorithms() if algo.status == READY) == 6


def test_every_ready_algorithm_runs_with_defaults():
    """按注册顺序执行；有依赖的算法用上游输出补齐参数。"""
    computed: dict[str, float] = {}
    for algo in list_algorithms():
        if algo.status != READY:
            continue
        params = {spec.name: spec.default for spec in algo.params
                  if spec.default is not None}
        for dep_key in algo.depends_on:
            params[algo.input_as] = computed[dep_key]
        outcome = engine.run_expr(algo.expr, params, algo.unit, list(algo.checks))
        computed[algo.key] = outcome.value
        assert outcome.value > 0
        assert outcome.latex_symbolic


def test_draft_algorithm_has_no_expr_but_has_note():
    for algo in list_algorithms():
        if algo.status == DRAFT:
            assert algo.expr == ""
            assert algo.note
            assert algo.source


def test_ready_algorithm_has_expr_and_source():
    for algo in list_algorithms():
        if algo.status == READY:
            assert algo.expr
            assert algo.source
            engine.parse_expr(algo.expr)


def test_depends_on_points_to_registered_key():
    for algo in list_algorithms():
        for dep in algo.depends_on:
            assert dep in REGISTRY


def test_anchor_capacity_reports_scheme_gap():
    """式1 算得 64.82kN，方案表列 62.44kN，差异必须在 note 中声明。"""
    algo = REGISTRY["anchor_capacity"]
    assert "62.44" in algo.note and "待总工确认" in algo.note
    volume = engine.run_expr(REGISTRY["anchor_volume"].expr,
                             {"l": 1.1, "d": 0.27, "h": 2.5, "psi": 20}).value
    capacity = engine.run_expr(algo.expr, {"rho": 2000, "V": volume,
                                          "alpha": 45, "K": 2.5}).value
    assert volume == pytest.approx(11.69, abs=0.01)
    assert capacity == pytest.approx(64.82, abs=0.05)


# —— 校准与判定耦合回归（M4-1 P0）——

def test_guy_wire_temp_defaults_reproduce_documented_K():
    """原文 K=4.65（18.27kN）；默认输入必须复现，Tb=102 会得 5.58（矛盾）。"""
    algo = REGISTRY["guy_wire_temp"]
    params = {spec.name: spec.default for spec in algo.params}
    outcome = engine.run_expr(algo.expr, params, algo.unit, list(algo.checks))
    assert outcome.value == pytest.approx(18.27, abs=0.02)
    assert outcome.checks[0].value == pytest.approx(4.65, abs=0.02)
    assert outcome.checks[0].passed is True


def test_anchor_capacity_check_follows_demand_param():
    """判定阈值必须耦合 demand 参数本身，不得复制粘贴成第二个 17.66 常量。"""
    algo = REGISTRY["anchor_capacity"]
    base = {"rho": 2000, "V": 11.6917, "alpha": 45, "K": 2.5}
    ok = engine.run_expr(algo.expr, {**base, "demand": 17.66},
                         algo.unit, list(algo.checks))
    assert ok.value == pytest.approx(64.82, abs=0.05)
    assert ok.checks[0].passed is True
    bad = engine.run_expr(algo.expr, {**base, "demand": 100.0},
                          algo.unit, list(algo.checks))
    assert bad.checks[0].passed is False
