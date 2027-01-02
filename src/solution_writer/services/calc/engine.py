"""计算引擎：受限 AST 白名单求值 + 代入式 + LaTeX（M4 计算书）。

设计裁决（docs 讨论结论）：
- 不引入 sympy：其 `parse_expr` 默认放行 `__import__` 且化简会丢失推导痕迹；
- 只允许数字、参数名、四则/幂、min/max/sqrt/abs 与度制三角函数；
- 三角函数入参为「度」，与施工计算书写法一致（cos 30° 而非 0.5236）；
- 一次求值同时产出：数值、代入式（人读）、符号 LaTeX、代入 LaTeX、判定结论。
"""

from __future__ import annotations

import ast
import math
from dataclasses import dataclass, field

__all__ = [
    "CalcOutcome",
    "CheckOutcome",
    "ExprError",
    "evaluate",
    "parse_expr",
    "run_expr",
    "substituted_text",
    "to_latex",
]

ALLOWED_NODES = (
    ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Call,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd, ast.Load,
)

FUNCS = {
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "abs": abs,
    "sin": lambda x: math.sin(math.radians(x)),
    "cos": lambda x: math.cos(math.radians(x)),
    "tan": lambda x: math.tan(math.radians(x)),
}

_LATEX_FUNC = {"sqrt": r"\sqrt", "sin": r"\sin", "cos": r"\cos", "tan": r"\tan"}
_LATEX_NAME = {
    "alpha": r"\alpha",
    "theta": r"\theta",
    "theta1": r"\theta_{1}",
    "theta2": r"\theta_{2}",
    "psi": r"\psi",
    "rho": r"\rho",
}
_PREC = {ast.Add: 1, ast.Sub: 1, ast.Mult: 2, ast.Div: 2, ast.Pow: 3}
_TRIG = ("sin", "cos", "tan")


class ExprError(ValueError):
    """表达式非法（白名单外语法、缺参数、除零等）。"""


@dataclass
class CheckOutcome:
    key: str
    expr: str
    rule: str
    limit: float
    value: float
    passed: bool


@dataclass
class CalcOutcome:
    value: float
    unit: str
    substituted: str
    latex: str
    latex_symbolic: str
    inputs: dict[str, float] = field(default_factory=dict)
    checks: list[CheckOutcome] = field(default_factory=list)


def parse_expr(text: str) -> ast.Expression:
    """解析并做白名单校验；任何越界语法立即拒绝。"""
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise ExprError(f"表达式语法错误：{exc.msg}") from exc
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_NODES):
            raise ExprError(f"不允许的语法节点：{type(node).__name__}")
        if isinstance(node, ast.Call) and not (
            isinstance(node.func, ast.Name) and node.func.id in FUNCS
        ):
            raise ExprError(f"不允许的函数：{ast.dump(node.func)[:40]}")
        if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
            raise ExprError("只允许数值常量")
    return tree


def names_of(tree: ast.AST) -> list[str]:
    return sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name)})


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ExprError("结果非有限数（溢出或未定义）")
    return value


def evaluate(node: ast.AST, params: dict[str, float]) -> float:
    if isinstance(node, ast.Expression):
        return evaluate(node.body, params)
    if isinstance(node, ast.Constant):
        return _finite(float(node.value))
    if isinstance(node, ast.Name):
        if node.id not in params:
            raise ExprError(f"缺少参数：{node.id}")
        return _finite(float(params[node.id]))
    if isinstance(node, ast.UnaryOp):
        val = evaluate(node.operand, params)
        if isinstance(node.op, ast.USub):
            return -val
        if isinstance(node.op, ast.UAdd):
            return val
        raise ExprError("非法一元运算")
    if isinstance(node, ast.BinOp):
        left, right = evaluate(node.left, params), evaluate(node.right, params)
        if isinstance(node.op, ast.Add):
            return _finite(left + right)
        if isinstance(node.op, ast.Sub):
            return _finite(left - right)
        if isinstance(node.op, ast.Mult):
            return _finite(left * right)
        if isinstance(node.op, ast.Div):
            if right == 0:
                raise ExprError("除数为零")
            return _finite(left / right)
        if isinstance(node.op, ast.Pow):
            if abs(right) > 8:
                raise ExprError("指数过大")
            if left == 0 and right < 0:
                raise ExprError("零的负次幂无定义")
            if left < 0 and not float(right).is_integer():
                raise ExprError("负底数的非整数次幂超出实数域")
            try:
                return _finite(left ** right)
            except OverflowError as exc:
                raise ExprError("数值溢出") from exc
        raise ExprError("非法二元运算")
    if isinstance(node, ast.Call):
        args = [evaluate(a, params) for a in node.args]
        try:
            result = FUNCS[node.func.id](*args)  # type: ignore[index]
        except (ValueError, OverflowError) as exc:
            raise ExprError(f"函数求值失败：{exc}") from exc
        return _finite(float(result))
    raise ExprError(f"无法求值：{type(node).__name__}")


def substituted_text(node: ast.AST, params: dict[str, float]) -> str:
    """纯文本代入式：参数换数值，保留运算结构（三角函数显示为度）。"""
    if isinstance(node, ast.Expression):
        return substituted_text(node.body, params)
    if isinstance(node, ast.Name):
        return f"{params[node.id]:g}"
    if isinstance(node, ast.Constant):
        return f"{node.value:g}"
    if isinstance(node, ast.UnaryOp):
        sign = "-" if isinstance(node.op, ast.USub) else "+"
        return f"{sign}{substituted_text(node.operand, params)}"
    if isinstance(node, ast.Call):
        inner = ", ".join(substituted_text(a, params) for a in node.args)
        if node.func.id in _TRIG:  # type: ignore[union-attr]
            return f"{node.func.id}({inner}°)"  # type: ignore[union-attr]
        return f"{node.func.id}({inner})"  # type: ignore[union-attr]
    if isinstance(node, ast.BinOp):
        left, right = substituted_text(node.left, params), substituted_text(node.right, params)
        if isinstance(node.op, ast.Pow):
            return f"({left}^{right})"
        symbol = {ast.Add: "+", ast.Sub: "-", ast.Mult: "×", ast.Div: "÷"}[type(node.op)]
        return f"({left} {symbol} {right})"
    raise ExprError(f"无法渲染：{type(node).__name__}")


def _prec(node: ast.AST) -> int:
    if isinstance(node, ast.BinOp):
        return _PREC[type(node.op)]
    if isinstance(node, ast.UnaryOp):
        return 2
    return 9


def _wrap(text: str, need: int, node: ast.AST) -> str:
    return f"\\left({text}\\right)" if _prec(node) < need else text


def _latex(node: ast.AST, params: dict[str, float] | None) -> str:
    """params=None 出符号式，否则出代入式；按运算优先级补括号。"""
    if isinstance(node, ast.Expression):
        return _latex(node.body, params)
    if isinstance(node, ast.Name):
        if params is not None:
            return f"{params[node.id]:g}"
        return _LATEX_NAME.get(node.id, node.id.replace("_", r"\_"))
    if isinstance(node, ast.Constant):
        return f"{node.value:g}"
    if isinstance(node, ast.UnaryOp):
        sign = "-" if isinstance(node.op, ast.USub) else "+"
        return f"{sign}{_wrap(_latex(node.operand, params), 2, node.operand)}"
    if isinstance(node, ast.Call):
        fn = _LATEX_FUNC.get(node.func.id, node.func.id)  # type: ignore[union-attr]
        inner = ", ".join(_latex(a, params) for a in node.args)
        if node.func.id in _TRIG:  # type: ignore[union-attr]
            deg = "" if params is None else r"^{\circ}"
            return f"{fn}\\left({inner}{deg}\\right)"
        return f"{fn}\\left({inner}\\right)"
    if isinstance(node, ast.BinOp):
        left, right = _latex(node.left, params), _latex(node.right, params)
        if isinstance(node.op, ast.Div):
            return f"\\frac{{{left}}}{{{right}}}"
        if isinstance(node.op, ast.Pow):
            return f"{_wrap(left, 3, node.left)}^{{{right}}}"
        if isinstance(node.op, ast.Mult):
            return f"{_wrap(left, 2, node.left)} \\times {_wrap(right, 2, node.right)}"
        if isinstance(node.op, ast.Add):
            return f"{_wrap(left, 1, node.left)} + {_wrap(right, 1, node.right)}"
        if isinstance(node.op, ast.Sub):
            return f"{_wrap(left, 1, node.left)} - {_wrap(right, 2, node.right)}"
    raise ExprError(f"无法渲染：{type(node).__name__}")


def to_latex(node: ast.AST, params: dict[str, float] | None = None) -> str:
    return _latex(node, params)


def run_expr(expr: str, params: dict[str, float], unit: str = "",
             checks: list[dict] | None = None) -> CalcOutcome:
    """求值 + 代入式 + LaTeX + 判定；checks 形如 {key, expr, rule, limit}。"""
    tree = parse_expr(expr)
    value = evaluate(tree, params)
    outcomes: list[CheckOutcome] = []
    for check in checks or []:
        check_value = evaluate(parse_expr(check["expr"]), {**params, "value": value})
        limit = float(check["limit"])
        rule = check["rule"]
        if rule not in ("<=", ">="):
            raise ExprError(f"不支持的判定规则：{rule}")
        passed = check_value <= limit if rule == "<=" else check_value >= limit
        outcomes.append(CheckOutcome(check["key"], check["expr"], rule, limit,
                                     check_value, passed))
    return CalcOutcome(
        value=value,
        unit=unit,
        substituted=substituted_text(tree, params),
        latex=_latex(tree, params),
        latex_symbolic=_latex(tree, None),
        inputs={name: params[name] for name in names_of(tree) if name in params},
        checks=outcomes,
    )
