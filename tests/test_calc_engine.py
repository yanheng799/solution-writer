"""计算引擎单测：白名单、求值、代入式、LaTeX 优先级、判定。"""

import pytest

from solution_writer.services.calc.engine import (
    ExprError,
    evaluate,
    parse_expr,
    run_expr,
    substituted_text,
    to_latex,
)


def test_single_lifting_rope_matches_scheme():
    """方案 p158：F=1.2×50/(2cos30°)=34.6kN。"""
    outcome = run_expr("k1 * G / (2 * cos(theta / 2))",
                       {"k1": 1.2, "G": 50, "theta": 60, "Tb": 238},
                       "kN", [{"key": "安全系数", "expr": "Tb / value",
                               "rule": ">=", "limit": 4}])
    assert outcome.value == pytest.approx(34.641, abs=1e-3)
    assert outcome.checks[0].value == pytest.approx(6.87, abs=0.01)
    assert outcome.checks[0].passed is True


def test_double_lifting_rope_matches_scheme():
    """方案 p158：F=1.2×1.2×50/(4cos60°cos30°)=41.5kN，K=5.7。"""
    outcome = run_expr(
        "k1 * k2 * G / (4 * cos(theta2 / 2) * cos(theta1 / 2))",
        {"k1": 1.2, "k2": 1.2, "G": 50, "theta1": 60, "theta2": 120, "Tb": 238},
        "kN",
    )
    assert outcome.value == pytest.approx(41.569, abs=1e-3)
    assert 238 / outcome.value == pytest.approx(5.72, abs=0.01)


def test_rope_break_required_matches_scheme():
    """方案 p158 四点吊：P=(6000×9.8/2×cos45°)×4×1.2×1.2≈119.7kN。"""
    outcome = run_expr("G / 2 * cos(theta / 2) * K * k1 * k2",
                       {"G": 58.8, "theta": 90, "K": 4, "k1": 1.2, "k2": 1.2}, "kN")
    assert outcome.value == pytest.approx(119.63, abs=0.2)


def test_guy_wire_temp_matches_scheme():
    """方案 p160：F=17.64×9.8×2.275/((35-4.55)×sin45°)=18.27kN。"""
    outcome = run_expr("W * 9.8 * h / ((L - 2 * h) * sin(alpha))",
                       {"W": 17.64, "h": 2.275, "L": 35, "alpha": 45, "Tb": 102}, "kN")
    assert outcome.value == pytest.approx(18.27, abs=0.02)


def test_substituted_text_keeps_structure():
    tree = parse_expr("k1 * G / (2 * cos(theta / 2))")
    text = substituted_text(tree, {"k1": 1.2, "G": 50, "theta": 60})
    assert "cos(60 ÷ 2°)" not in text  # 度号只落在整体角度上
    assert "cos((60 ÷ 2)°)" in text
    assert "1.2" in text and "50" in text


def test_latex_keeps_parentheses_for_precedence():
    """(l+h) 作为乘数时必须保留括号，否则 LaTeX 语义改变。"""
    tree = parse_expr("l * d * h + (l + h) * h**2 * tan(psi)")
    latex = to_latex(tree)
    assert r"\left(l + h\right)" in latex
    assert r"h^{2}" in latex


def test_latex_symbolic_uses_greek_names():
    tree = parse_expr("Tb / (2 * cos(theta / 2) + sin(alpha))")
    latex = to_latex(tree)
    assert r"\theta" in latex and r"\alpha" in latex
    assert r"\cos\left(\frac{\theta}{2}\right)" in latex


def test_division_by_zero_rejected():
    tree = parse_expr("a / b")
    with pytest.raises(ExprError, match="除数为零"):
        evaluate(tree, {"a": 1, "b": 0})


def test_missing_param_rejected():
    tree = parse_expr("a + b")
    with pytest.raises(ExprError, match="缺少参数"):
        evaluate(tree, {"a": 1})


def test_import_expression_rejected():
    """sympy 的 parse_expr 会执行该表达式；白名单必须拒绝。"""
    with pytest.raises(ExprError):
        parse_expr("__import__('os').system('echo hacked')")


def test_attribute_and_subscript_rejected():
    for expr in ("a.b", "a[0]", "[x for x in a]", "lambda: 1"):
        with pytest.raises(ExprError):
            parse_expr(expr)


def test_pow_exponent_guard():
    tree = parse_expr("a ** b")
    with pytest.raises(ExprError, match="指数过大"):
        evaluate(tree, {"a": 2, "b": 99})


def test_check_rule_unsupported():
    with pytest.raises(ExprError, match="不支持的判定规则"):
        run_expr("a", {"a": 1}, checks=[{"key": "k", "expr": "value", "rule": "==",
                                        "limit": 1}])


# —— 数值逃逸回归（M4-1 P0）——

def test_zero_negative_power_rejected():
    """0 ** -1 会抛 ZeroDivisionError，必须转成 ExprError 而非 500。"""
    tree = parse_expr("a ** b")
    with pytest.raises(ExprError):
        evaluate(tree, {"a": 0, "b": -1})


def test_negative_base_fractional_power_rejected():
    """(-8) ** 0.5 返回复数，必须拒绝出实数域。"""
    tree = parse_expr("a ** b")
    with pytest.raises(ExprError):
        evaluate(tree, {"a": -8, "b": 0.5})


def test_sqrt_negative_rejected():
    """math.sqrt(-1) 抛 ValueError，必须包成 ExprError。"""
    with pytest.raises(ExprError):
        run_expr("sqrt(x)", {"x": -1})


def test_overflow_rejected():
    """超大结果 inf 不得静默产出，须判非有限。"""
    with pytest.raises(ExprError):
        run_expr("a * b", {"a": 1e308, "b": 1e308})


def test_unary_plus_substituted_and_latex():
    """UAdd 此前恒渲染为负号（P0）；+x 与 -x 必须区分。"""
    pos = parse_expr("+x")
    neg = parse_expr("-x")
    assert substituted_text(pos, {"x": 3}) == "+3"
    assert substituted_text(neg, {"x": 3}) == "-3"
    assert "+" in to_latex(pos, {"x": 3})
    assert to_latex(neg, {"x": 3}).strip().startswith("-")
