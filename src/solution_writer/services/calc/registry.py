"""计算算法注册表（M4 计算书）。

一条算法 = 具名公式 + 输入契约 + 判定规则 + 出处。所有公式取自
《攀西特高压交流工程线路工程（11 标）□800mm 落地双摇臂抱杆组塔专项施工方案》
附件1 计算书，页码见 `source`；`status=draft` 表示原文口径尚需总工确认，
可展示但不参与导出。
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["REGISTRY", "Algorithm", "ParamSpec", "get_algorithm", "list_algorithms"]

READY = "ready"
DRAFT = "draft"


@dataclass(frozen=True)
class ParamSpec:
    name: str
    label: str
    unit: str = ""
    default: float | None = None
    note: str = ""


@dataclass(frozen=True)
class Algorithm:
    key: str
    title: str
    unit: str
    expr: str
    params: tuple[ParamSpec, ...]
    checks: tuple[dict, ...] = ()
    status: str = READY
    source: str = ""
    note: str = ""
    # 依赖的上游算法 key；按顺序把上游结果写入本算法的 input_as 参数（单输出算法）
    depends_on: tuple[str, ...] = ()
    input_as: str = ""


_LIFT_ROPES = (
    ParamSpec("G", "吊件重力", "kN", 50.0, "取钩下重量 5t 对应 50kN"),
    ParamSpec("k1", "动荷系数", "", 1.2, "方案取 1.2"),
    ParamSpec("Tb", "钢丝绳最小破断拉力", "kN", 238.0, "Φ22 6×37+1 取 238kN"),
)

_TB_CHECK = {"key": "钢丝绳安全系数", "expr": "Tb / value", "rule": ">=", "limit": 4}

_ALGOS: tuple[Algorithm, ...] = (
    Algorithm(
        key="lifting_rope_single",
        title="吊点绳 · 单根双点吊主材",
        unit="kN",
        expr="k1 * G / (2 * cos(theta / 2))",
        params=(*_LIFT_ROPES, ParamSpec("theta", "吊点绳间夹角", "°", 60.0)),
        checks=(_TB_CHECK,),
        source="附件1-1 吊点绳（p158）",
        note="F=k1·G/(2cos(θ/2))；吊带与钢丝绳同法校核",
    ),
    Algorithm(
        key="lifting_rope_double",
        title="吊点绳 · 两根四点吊横担",
        unit="kN",
        expr="k1 * k2 * G / (4 * cos(theta2 / 2) * cos(theta1 / 2))",
        params=(
            ParamSpec("G", "吊件重力", "kN", 50.0),
            ParamSpec("k1", "动荷系数", "", 1.2),
            ParamSpec("k2", "不均衡系数", "", 1.2),
            ParamSpec("theta1", "单根吊点绳夹角", "°", 60.0),
            ParamSpec("theta2", "两根吊点绳夹角", "°", 120.0),
            ParamSpec("Tb", "钢丝绳最小破断拉力", "kN", 238.0),
        ),
        checks=(_TB_CHECK,),
        source="附件1-1 吊点绳（p158）",
        note="F=k1·k2·G/(4cos(θ2/2)cos(θ1/2))；方案实例 41.5kN，K=5.7",
    ),
    Algorithm(
        key="rope_break_required",
        title="四点吊装 · 所需钢丝绳破断力",
        unit="kN",
        expr="G / 2 * cos(theta / 2) * K * k1 * k2",
        params=(
            ParamSpec("G", "最大塔片吊重", "kN", 58.8, "6000kg × 9.8"),
            ParamSpec("theta", "吊点绳夹角", "°", 90.0, "四点吊 θ≤90°"),
            ParamSpec("K", "安全系数", "", 4.0),
            ParamSpec("k1", "动荷系数", "", 1.2),
            ParamSpec("k2", "不平衡系数", "", 1.2),
        ),
        source="附件1-1 四点吊装（p158）",
        note="P=F·K·k1·k2，F=(G/2)cos(θ/2)；方案实例 119.7kN",
    ),
    Algorithm(
        key="guy_wire_temp",
        title="临时拉线受力",
        unit="kN",
        expr="W * 9.8 * h / ((L - 2 * h) * sin(alpha))",
        params=(
            ParamSpec("W", "塔片重量", "t", 17.64),
            ParamSpec("h", "拉线点距塔脚高度", "m", 2.275),
            ParamSpec("L", "抱杆长度", "m", 35.0),
            ParamSpec("alpha", "拉线与水平夹角", "°", 45.0),
            ParamSpec("Tb", "钢丝绳最小破断拉力", "kN", 85.0, "原文取 85kN（复现 K=4.65）"),
        ),
        checks=({"key": "钢丝绳安全系数", "expr": "Tb / value", "rule": ">=", "limit": 4},),
        source="附件1-4 临时拉线（p160）",
        note="方案实例 18.27kN，K=4.65 ≥ 4",
    ),
    Algorithm(
        key="anchor_volume",
        title="地锚 · 土重体积 V",
        unit="m³",
        expr="l * d * h + (l + h) * h**2 * tan(psi) + 4 / 3 * h**3 * tan(psi)**2",
        params=(
            ParamSpec("l", "地锚长度", "m", 1.1),
            ParamSpec("d", "地锚宽度", "m", 0.27),
            ParamSpec("h", "地锚埋深", "m", 2.5),
            ParamSpec("psi", "土壤计算抗拔角", "°", 20.0),
        ),
        source="附件1-5 地锚验算 式2（p160）",
        note="V=l·d·h+(l+h)h²tgψ+(4/3)h³tg²ψ",
    ),
    Algorithm(
        key="anchor_capacity",
        title="地锚 · 容许抗拔力 P",
        unit="kN",
        expr="0.0098 * rho * V * sin(alpha) / K",
        params=(
            ParamSpec("rho", "土壤密度", "kg/m³", 2000.0, "强风化泥岩取 2000"),
            ParamSpec("V", "土重体积", "m³", None, "由「地锚·土重体积 V」给出"),
            ParamSpec("alpha", "受力方向与水平夹角", "°", 45.0),
            ParamSpec("K", "抗拔安全系数", "", 2.5, "取 2.0~2.5，本工程 2.5"),
            ParamSpec("demand", "地锚实际最大受力", "kN", 17.66),
        ),
        checks=({"key": "容许抗拔力 ≥ 实际受力", "expr": "value - demand", "rule": ">=",
                 "limit": 0},),
        depends_on=("anchor_volume",),
        input_as="V",
        source="附件1-5 地锚验算 式1（p160）",
        note="方案表列 62.44kN，本式算得 64.82kN（差 3.8%，口径待总工确认）",
    ),
    Algorithm(
        key="traction_force",
        title="牵引设备受力",
        unit="kN",
        expr="",
        params=(
            ParamSpec("G", "吊件重力", "kN", 50.0),
            ParamSpec("eta", "滑轮组效率", "", 0.9),
            ParamSpec("n", "工作绳数", "", 4.0),
        ),
        status=DRAFT,
        source="附件1-3 牵引设备（p159）",
        note="原文为查表取值（综合最大受力 17.66kN），公式待补",
    ),
    Algorithm(
        key="yao_ring_guy",
        title="腰环拉线受力",
        unit="kN",
        expr="",
        params=(ParamSpec("N", "腰环处水平力", "kN", None),),
        status=DRAFT,
        source="附件1-2 腰环拉线（p159）",
        note="公式待补：需按抱杆独立高度与风载组合确认",
    ),
    Algorithm(
        key="boom_arm_guy",
        title="摇臂下支座拉线",
        unit="kN",
        expr="",
        params=(ParamSpec("Q", "摇臂吊重", "kN", 50.0), ParamSpec("beta", "摇臂仰角", "°", 30.0)),
        status=DRAFT,
        source="附件1-6 摇臂下支座拉线（p161）",
        note="公式待补：需区分工作/非工作工况",
    ),
    Algorithm(
        key="mast_guy",
        title="抱杆套架拉线",
        unit="kN",
        expr="",
        params=(ParamSpec("M", "套架处弯矩", "kN·m", None),),
        status=DRAFT,
        source="附件1-7 套架拉线（p161）",
        note="公式待补：需按四方向拉线布置确认",
    ),
    Algorithm(
        key="hoist_rope",
        title="起吊磨绳安全系数",
        unit="",
        expr="",
        params=(ParamSpec("S", "磨绳最大拉力", "kN", None), ParamSpec("Tb", "破断拉力", "kN", 238.0)),
        status=DRAFT,
        source="附件1-8 起吊磨绳（p162）",
        note="公式待补：校核项为 Tb/S ≥ 6",
    ),
    Algorithm(
        key="luffing_rope",
        title="变幅绳安全系数",
        unit="",
        expr="",
        params=(ParamSpec("S", "变幅绳最大拉力", "kN", None), ParamSpec("Tb", "破断拉力", "kN", 238.0)),
        status=DRAFT,
        source="附件1-9 变幅绳（p162）",
        note="公式待补：校核项为 Tb/S ≥ 5",
    ),
)

REGISTRY: dict[str, Algorithm] = {algo.key: algo for algo in _ALGOS}


def get_algorithm(key: str) -> Algorithm:
    if key not in REGISTRY:
        raise KeyError(f"未知算法：{key}")
    return REGISTRY[key]


def list_algorithms() -> list[Algorithm]:
    return list(_ALGOS)
