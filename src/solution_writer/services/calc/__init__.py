"""计算书子系统：受限 AST 引擎 + 算法注册表 + 执行服务。"""

from solution_writer.services.calc.engine import (
    CalcOutcome,
    CheckOutcome,
    ExprError,
    run_expr,
)
from solution_writer.services.calc.registry import (
    REGISTRY,
    Algorithm,
    ParamSpec,
    get_algorithm,
    list_algorithms,
)

__all__ = [
    "REGISTRY",
    "Algorithm",
    "CalcOutcome",
    "CheckOutcome",
    "ExprError",
    "ParamSpec",
    "get_algorithm",
    "list_algorithms",
    "run_expr",
]
