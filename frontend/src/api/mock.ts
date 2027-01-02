/**
 * 设计基线 mock 数据层——让 UI 在不启动后端时可完整验收 M3 §7 全部状态。
 * 与真实端点一一对应（`client.ts` 为同签名的真实实现），切换开关见 `api/index.ts`。
 *
 * 覆盖：五阶段面板、章节六态、参数冲突组、SSE 流式增量、图片替换、导出门禁。
 */
import type {
  Category,
  ChapterDetail,
  ChapterListItem,
  ChapterStatus,
  ExperienceItem,
  FileItem,
  ImageItem,
  Outline,
  ParamItem,
  ParamsPayload,
  Project,
  ProjectEvent,
  ReviewIssue,
  SkillCoverage,
  Stage,
} from '../types'
import { ApiError } from './error'

/* ------------------------------------------------------------------ 工具 */

let seq = 0
const nid = (p: string) => `${p}_${(++seq).toString(36)}${Math.random().toString(36).slice(2, 5)}`
const clone = <T,>(v: T): T => JSON.parse(JSON.stringify(v)) as T
const delay = (ms = 160) => new Promise<void>((r) => setTimeout(r, ms))

const BASE_DAY = new Date('2027-01-01T09:00:00+08:00').getTime()
const ts = (hoursAgo: number) => new Date(BASE_DAY - hoursAgo * 3600_000).toISOString()

const listeners = new Map<string, Set<(e: ProjectEvent) => void>>()
function emit(pid: string, event: string, data: Record<string, unknown> = {}) {
  listeners.get(pid)?.forEach((cb) => cb({ event, data }))
}

/* -------------------------------------------------------------- 图形资产 */

function svgUri(svg: string) {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
}

function blueprint(title: string, boxes: [number, number, number, number, string][], links: [number, number][]) {
  const grid: string[] = []
  for (let x = 0; x <= 880; x += 40) grid.push(`<line x1="${x}" y1="0" x2="${x}" y2="480"/>`)
  for (let y = 0; y <= 480; y += 40) grid.push(`<line x1="0" y1="${y}" x2="880" y2="${y}"/>`)
  const center = (i: number) => [boxes[i][0] + boxes[i][2] / 2, boxes[i][1] + boxes[i][3] / 2]
  const lines = links
    .map(([a, b]) => {
      const [x1, y1] = center(a)
      const [x2, y2] = center(b)
      return `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="#7a7566" stroke-width="1.4"/>`
    })
    .join('')
  const nodes = boxes
    .map(
      ([x, y, w, h, label]) => `
      <rect x="${x}" y="${y}" width="${w}" height="${h}" fill="#f7f3e7" stroke="#17160f" stroke-width="1.6"/>
      <text x="${x + w / 2}" y="${y + h / 2 + 4}" text-anchor="middle"
        font-family="Consolas, monospace" font-size="13" fill="#17160f">${label}</text>`,
    )
    .join('')
  return `<svg xmlns="http://www.w3.org/2000/svg" width="880" height="480" viewBox="0 0 880 480">
    <rect width="880" height="480" fill="#f3efe4"/>
    <g stroke="#ddd5c2" stroke-width="0.7">${grid.join('')}</g>
    ${lines}${nodes}
    <text x="24" y="32" font-family="Consolas, monospace" font-size="12" fill="#8d2419">${title}</text>
    <text x="24" y="462" font-family="Consolas, monospace" font-size="10" fill="#7a7566">FIG. — 示意，非施工依据</text>
  </svg>`
}

const IMG_TOPOLOGY = svgUri(
  blueprint(
    'FIG.1 核心网络拓扑（逻辑）',
    [
      [330, 40, 220, 58, '核心 A · S12700E-8'],
      [330, 170, 220, 58, '核心 B · S12700E-8'],
      [60, 300, 200, 52, '汇聚 · 政务区'],
      [340, 300, 200, 52, '汇聚 · 公共区'],
      [620, 300, 200, 52, '汇聚 · 容灾区'],
      [60, 398, 200, 46, '接入设备'],
      [340, 398, 200, 46, '接入设备'],
      [620, 398, 200, 46, '接入设备'],
    ],
    [
      [0, 1],
      [0, 2],
      [1, 2],
      [0, 3],
      [1, 3],
      [0, 4],
      [1, 4],
      [2, 5],
      [3, 6],
      [4, 7],
    ],
  ),
)

const IMG_FLOOR = svgUri(
  blueprint(
    'FIG.2 机房平面与气流组织',
    [
      [60, 130, 240, 60, 'A 列机柜 ×24'],
      [580, 130, 240, 60, 'B 列机柜 ×24'],
      [60, 280, 760, 48, '冷通道封闭区'],
      [60, 60, 160, 40, '市电进线柜'],
      [660, 60, 160, 40, 'UPS 间'],
    ],
    [
      [3, 0],
      [4, 1],
      [0, 2],
      [1, 2],
    ],
  ),
)

/* ---------------------------------------------------------------- 章节正文 */

const MD_CH1 = `## 1.1 建设背景

市政务云平台自 2019 年投运以来，已承载全市 42 个委办局的 186 个业务系统。随着"一网通办"与数据共享交换平台扩容，东西向流量三年增长约 4.6 倍，现有 10G 核心链路在业务高峰时段利用率长期高于 78%，跨委办局访问平均时延 6.8 ms。

为支撑未来三年业务增长并满足等保三级对网络可靠性的要求，需对核心网络实施整体改造。

## 1.2 建设目标

- **带宽**：核心链路由 10G 提升至 40G，东西向时延 ≤ 2 ms；
- **可靠性**：核心设备双机冗余，单点故障业务切换时间 ≤ 50 ms；
- **节能**：机房 PUE 由 1.62 降至 1.35 以下；
- **可运维**：全网设备纳入统一网管，配置变更留痕可追溯。

[来源: 市政务云核心网络改造需求说明书.pdf · P.3]`

const MD_CH2 = `## 2.1 现状问题

1. **核心层单点**：核心交换机为单机运行，2026 年累计发生 3 次非计划中断，单次影响业务系统 20 个以上。
2. **链路瓶颈**：核心与汇聚之间为 2×10G 链路聚合，峰值利用率 78%~92%，已无扩容余量。
3. **机房环境**：原有机房采用开孔地板送风，冷热气流混合严重，实测 PUE 1.62。

## 2.2 业务需求

| 需求项 | 指标要求 | 优先级 |
|---|---|---|
| 核心带宽 | ≥ 40G | 高 |
| 故障切换 | ≤ 50 ms | 高 |
| 机房面积 | ≥ 300 ㎡ | 中 |
| 建设工期 | ≤ 90 天 | 高 |

[来源: 市政务云网络现状调研报告.pdf · P.12]`

const MD_CH3 = `## 3.1 架构分层

改造后采用"核心—汇聚—接入"三层扁平化架构，取消原中间汇聚环，核心层与汇聚层之间改用 40G 双上联，接入层保持双归。

| 层级 | 设备角色 | 部署位置 | 冗余方式 |
|---|---|---|---|
| 核心层 | 核心交换机 ×2 | 中心机房 A/B 区 | 双机堆叠 + 跨机箱链路聚合 |
| 汇聚层 | 汇聚交换机 ×6 | 政务区/公共区/容灾区 | 双上行 40G |
| 接入层 | 接入交换机 ×36 | 各楼层弱电间 | 双归汇聚 |
| 边界层 | 下一代防火墙 ×2 | 核心区旁挂 | 主备会话同步 |

## 3.2 关键设计取舍

- **双核心堆叠 vs 独立双机**：选择独立双机 + VRRP，避免堆叠故障域合并；跨机箱链路聚合通过 M-LAG 实现，兼顾带宽与可靠性。
- **IPv4/IPv6 双栈**：核心与汇聚默认启用双栈，接入层按需开启，降低改造期的地址迁移风险。
- **分区分域**：按等保三级要求划分政务区、公共区、运维管理区，区间以防火墙策略隔离。

## 3.3 与既有系统的衔接

改造期间保留原核心设备作为临时备份，新核心上线并完成策略迁移后，原设备退至测试环境复用，避免资产浪费。

[来源: 市政务云核心网络改造技术规范.docx · P.8]`

const MD_CH4 = `## 4.1 核心层设计

核心层部署两台核心交换机（型号 S12700E-8），分别安装于中心机房 A 区与 B 区，单台提供 8 个 40G 业务口与 48 个千兆电口。

两台核心通过 4 条 40G 链路组成 M-LAG 双活网关，业务网关地址由 VRRP 承载，主备切换时间实测 42 ms，满足 ≤ 50 ms 的要求。

## 4.2 汇聚与接入

- 汇聚层按政务区、公共区、容灾区三组部署，每组双机，与核心呈"口字型"互联；
- 接入层 36 台交换机按楼层弱电间分布，双归至同组汇聚，STP 收敛启用 RSTP 边缘端口；
- IP 地址按委办局划分 /24 网段，预留 30% 余量。

## 4.3 网络地址与路由

核心与汇聚之间运行 OSPF 单区域，边界与外部单位互联采用静态路由 + BFD 联动，故障检测时间 300 ms。

[来源: 市政务云网络现状调研报告.pdf · P.21]`

const MD_CH5 = `## 5.1 机房布局

机房总面积按 320 ㎡ 设计，划分为设备区、UPS 区与运维操作区。设备区布置 A/B 两列机柜，每列 24 架，单架功率密度 6 kW。

![](/api/projects/p_1/images/img_01/content)

## 5.2 供电与制冷

- 市电引入两路 10 kV 独立电源，互为主备；
- UPS 采用 2N 架构，单机容量 400 kVA，后备时长 60 分钟；
- 制冷采用行级空调 + 冷通道封闭，送风温度 22±1 ℃。

| 配套项 | 设计值 | 校验 |
|---|---|---|
| 供电容量 | 800 kVA | 满足峰值 720 kVA |
| 机柜数量 | 48 架 | 满足 42 架需求 |
| PUE | 1.32 | ≤ 1.35 |

## 5.3 消防与安防

机房采用气体灭火系统，门禁与视频监控纳入统一安防平台，告警联动至运维值班室。

[来源: 机房现状勘察记录.docx · P.2]`

const MD_CH7_FAILED = ''

const MD_CH4_REWRITTEN = `## 4.1 核心层设计

核心层部署两台核心交换机（型号 S12700E-8），分别安装于中心机房 A 区与 B 区，单台提供 8 个 40G 业务口与 48 个千兆电口。

两台核心通过 4 条 40G 链路组成 M-LAG 双活网关，业务网关地址由 VRRP 承载，主备切换时间实测 42 ms，满足 ≤ 50 ms 的要求。

## 4.2 汇聚与接入

- 汇聚层按政务区、公共区、容灾区三组部署，每组双机，与核心呈"口字型"互联；
- 接入层 36 台交换机按楼层弱电间分布，双归至同组汇聚，STP 收敛启用 RSTP 边缘端口；
- IP 地址按委办局划分 /24 网段，预留 30% 余量。

## 4.3 与投资概算的衔接

本次改造投资概算按 1350 万元控制，其中核心与汇聚设备占比约 62%，机房配套占比约 21%，其余为集成与三年运维服务费用。

## 4.4 网络地址与路由

核心与汇聚之间运行 OSPF 单区域，边界与外部单位互联采用静态路由 + BFD 联动，故障检测时间 300 ms。

[来源: 市政务云网络现状调研报告.pdf · P.21]`

const MD_CH7 = `## 7.1 主要风险识别

| 风险项 | 影响 | 等级 | 应对措施 |
|---|---|---|---|
| 设备到货延期 | 挤压联调窗口 | 高 | 提前锁定供应商产能，关键设备双源询价 |
| 割接窗口不足 | 业务中断时间超限 | 高 | 分区分批割接，每次窗口 ≤ 4 小时并预演 |
| 老旧链路兼容性 | 双栈改造失败 | 中 | 改造前完成全量配置基线核查与回退脚本准备 |
| 机房供电容量 | 上架进度受阻 | 中 | 上线前完成 800 kVA 容量复核与 UPS 带载测试 |

## 7.2 回退与保障

每个割接批次保留原核心设备的完整配置快照与链路，出现不可恢复故障时 30 分钟内回退至改造前状态；改造期设 7×24 值班，关键节点由原厂工程师现场支持。

## 7.3 质量与验收保障

- 设计阶段：双人复核关键配置，输出实施清单；
- 实施阶段：每批次割接后执行 12 项回归用例；
- 验收阶段：按 90 天工期里程碑逐项验收，遗留问题挂账闭环。

[来源: 市政务云核心网络改造技术规范.docx · P.14]`

const OUTLINE_P1 = `# 市政务云核心网络改造技术方案

## 1. 项目背景与建设目标

## 2. 现状分析与需求

## 3. 总体技术架构设计

## 4. 网络架构设计

## 5. 机房与配套设计

## 6. 实施进度与工期安排

## 7. 风险控制与保障措施`

const REWRITE_BODY = `## 6.1 总体进度安排

项目总工期按 90 天控制，划分为设计确认、设备到货、施工实施、联调测试、试运行五个阶段。

| 阶段 | 起止 | 工期 | 交付物 |
|---|---|---|---|
| 设计确认 | D1–D10 | 10 天 | 详细设计与实施方案 |
| 设备到货 | D8–D30 | 23 天 | 到货验收单 |
| 施工实施 | D28–D62 | 35 天 | 布线/上架/上电记录 |
| 联调测试 | D60–D78 | 19 天 | 测试报告 |
| 试运行 | D76–D90 | 15 天 | 试运行报告 |

## 6.2 关键路径

设备到货与机房改造并行推进，机房改造完成是核心设备上架的前置条件；联调测试依赖核心与汇聚全部就位，为项目关键路径。

## 6.3 里程碑

- **M1（D10）**：设计方案通过评审；
- **M2（D62）**：全部设备上架完成；
- **M3（D78）**：端到端联调测试通过；
- **M4（D90）**：试运行结束，交付验收。

[来源: 市政务云核心网络改造需求说明书.pdf · P.18]`

const ISSUES_CH5: ReviewIssue[] = [
  {
    severity: 'high',
    type: 'param',
    quote: '机房总面积按 320 ㎡ 设计',
    suggestion: '参数清单中"机房面积"存在冲突组（320 ㎡ / 260 ㎡），请确认口径后再引用，避免与勘察记录不一致。',
  },
  {
    severity: 'medium',
    type: 'citation',
    quote: '制冷采用行级空调 + 冷通道封闭',
    suggestion: '该结论缺少资料支撑，建议补充来源：机房现状勘察记录.docx 的设备清单页。',
  },
  {
    severity: 'low',
    type: 'style',
    quote: 'UPS 采用 2N 架构，单机容量 400 kVA',
    suggestion: '建议统一"2N"的表述为"2N（双母线）"，与前文章节术语保持一致。',
  },
]

/* ------------------------------------------------------------------ 数据 */

const IMAGES: Record<string, ImageItem[]> = {
  p_1: [
    {
      id: 'img_01',
      source_file_id: 'f_1',
      zip_entry_name: 'images/floor-plan.png',
      width: 880,
      height: 480,
      page_no: 12,
      source: 'parsed',
      status: 'active',
      created_at: ts(30),
      content_url: IMG_FLOOR,
    },
    {
      id: 'img_02',
      source_file_id: 'f_1',
      zip_entry_name: 'images/topology.png',
      width: 880,
      height: 480,
      page_no: 8,
      source: 'parsed',
      status: 'active',
      created_at: ts(30),
      content_url: IMG_TOPOLOGY,
    },
  ],
  p_2: [],
  p_3: [],
}

const FILES: Record<string, FileItem[]> = {
  p_1: [
    {
      id: 'f_1',
      category: 'project_material',
      original_filename: '市政务云核心网络改造需求说明书.pdf',
      parse_status: 'completed',
      file_size: 4_812_331,
      chunk_count: 86,
      image_count: 12,
      created_at: ts(50),
      updated_at: ts(49),
    },
    {
      id: 'f_2',
      category: 'project_material',
      original_filename: '市政务云网络现状调研报告.pdf',
      parse_status: 'completed',
      file_size: 9_204_118,
      chunk_count: 143,
      image_count: 21,
      created_at: ts(49),
      updated_at: ts(48),
    },
    {
      id: 'f_3',
      category: 'template',
      original_filename: '市级信息化项目技术方案模板.docx',
      parse_status: 'completed',
      file_size: 612_004,
      chunk_count: 34,
      image_count: 3,
      created_at: ts(48),
      updated_at: ts(48),
    },
    {
      id: 'f_4',
      category: 'exemplar',
      original_filename: '数据中心机房扩容优秀方案.pdf',
      parse_status: 'completed',
      file_size: 3_120_887,
      chunk_count: 61,
      image_count: 9,
      created_at: ts(47),
      updated_at: ts(47),
    },
    {
      id: 'f_5',
      category: 'project_material',
      original_filename: '机房现状勘察记录.docx',
      parse_status: 'parsing',
      file_size: 1_204_992,
      chunk_count: 0,
      image_count: 0,
      created_at: ts(2),
      updated_at: ts(1),
    },
    {
      id: 'f_6',
      category: 'project_material',
      original_filename: '核心设备历史告警导出.pdf',
      parse_status: 'failed',
      file_size: 780_233,
      chunk_count: 0,
      image_count: 0,
      parse_error_code: 'parse_unavailable',
      parse_error_message: '解析服务未配置（MINERU_TOKEN 缺失），可配置后重新解析',
      created_at: ts(26),
      updated_at: ts(26),
    },
  ],
  p_2: [
    {
      id: 'f_21',
      category: 'project_material',
      original_filename: '智慧园区建设需求书.pdf',
      parse_status: 'completed',
      file_size: 2_884_120,
      chunk_count: 52,
      image_count: 7,
      created_at: ts(70),
      updated_at: ts(69),
    },
    {
      id: 'f_22',
      category: 'project_material',
      original_filename: '园区弱电现状清单.xlsx',
      parse_status: 'pending',
      file_size: 220_112,
      chunk_count: 0,
      image_count: 0,
      created_at: ts(1),
      updated_at: ts(1),
    },
  ],
  p_3: [],
}

const PARAMS: Record<string, ParamItem[]> = {
  p_1: [
    {
      id: 'pa_1',
      project_id: 'p_1',
      canonical_name: '核心交换机型号',
      value: 'S12700E-8',
      unit: '',
      note: '双机 M-LAG',
      status: 'modified',
      original_value: 'S12700E',
      citations: [{ file_id: 'f_1', file_name: '需求说明书.pdf', page_no: 8, quote: '核心交换机建议采用 S12700E 系列' }],
      conflict_group: null,
      updated_at: ts(5),
    },
    {
      id: 'pa_2',
      project_id: 'p_1',
      canonical_name: '机房面积',
      value: '320',
      unit: '㎡',
      note: '按勘察记录 A/B 区合计',
      status: 'confirmed',
      original_value: null,
      citations: [{ file_id: 'f_5', file_name: '机房现状勘察记录.docx', page_no: 2 }],
      conflict_group: '机房面积',
      updated_at: ts(6),
    },
    {
      id: 'pa_3',
      project_id: 'p_1',
      canonical_name: '机房面积',
      value: '260',
      unit: '㎡',
      note: '需求书早期版本口径',
      status: 'candidate',
      original_value: null,
      citations: [{ file_id: 'f_1', file_name: '需求说明书.pdf', page_no: 4 }],
      conflict_group: '机房面积',
      updated_at: ts(6),
    },
    {
      id: 'pa_4',
      project_id: 'p_1',
      canonical_name: '建设工期',
      value: '90',
      unit: '天',
      note: '',
      status: 'confirmed',
      original_value: null,
      citations: [{ file_id: 'f_1', file_name: '需求说明书.pdf', page_no: 18 }],
      conflict_group: null,
      updated_at: ts(6),
    },
    {
      id: 'pa_5',
      project_id: 'p_1',
      canonical_name: '项目预算',
      value: '1350',
      unit: '万元',
      note: '含三年运维',
      status: 'modified',
      original_value: '1200',
      citations: [{ file_id: 'f_1', file_name: '需求说明书.pdf', page_no: 2 }],
      conflict_group: null,
      updated_at: ts(4),
    },
    {
      id: 'pa_6',
      project_id: 'p_1',
      canonical_name: '机柜数量',
      value: '48',
      unit: '架',
      note: '',
      status: 'confirmed',
      original_value: null,
      citations: [{ file_id: 'f_5', file_name: '机房现状勘察记录.docx', page_no: 3 }],
      conflict_group: null,
      updated_at: ts(6),
    },
    {
      id: 'pa_7',
      project_id: 'p_1',
      canonical_name: 'PUE 目标',
      value: '1.35',
      unit: '',
      note: '设计值 1.32',
      status: 'candidate',
      original_value: null,
      citations: [],
      conflict_group: null,
      updated_at: ts(6),
    },
    {
      id: 'pa_8',
      project_id: 'p_1',
      canonical_name: '供电容量',
      value: '800',
      unit: 'kVA',
      note: '',
      status: 'confirmed',
      original_value: null,
      citations: [{ file_id: 'f_5', file_name: '机房现状勘察记录.docx', page_no: 4 }],
      conflict_group: null,
      updated_at: ts(6),
    },
    {
      id: 'pa_9',
      project_id: 'p_1',
      canonical_name: '网络出口带宽',
      value: '20',
      unit: 'Gbps',
      note: '',
      status: 'candidate',
      original_value: null,
      citations: [{ file_id: 'f_2', file_name: '现状调研报告.pdf', page_no: 9 }],
      conflict_group: null,
      updated_at: ts(6),
    },
    {
      id: 'pa_10',
      project_id: 'p_1',
      canonical_name: 'UPS 后备时长',
      value: '60',
      unit: '分钟',
      note: '与设计章节表述一致',
      status: 'rejected',
      original_value: null,
      citations: [],
      conflict_group: null,
      updated_at: ts(5),
    },
    {
      id: 'pa_11',
      project_id: 'p_1',
      canonical_name: '机房门禁点位数',
      value: '6',
      unit: '个',
      note: '现场踏勘补充',
      status: 'modified',
      original_value: null,
      citations: [],
      conflict_group: null,
      updated_at: ts(3),
    },
  ],
  p_2: [
    {
      id: 'pb_1',
      project_id: 'p_2',
      canonical_name: '园区占地面积',
      value: '12.6',
      unit: '万㎡',
      note: '',
      status: 'candidate',
      original_value: null,
      citations: [{ file_id: 'f_21', file_name: '智慧园区建设需求书.pdf', page_no: 3 }],
      conflict_group: '园区占地面积',
      updated_at: ts(20),
    },
    {
      id: 'pb_2',
      project_id: 'p_2',
      canonical_name: '园区占地面积',
      value: '11.2',
      unit: '万㎡',
      note: '规划图口径',
      status: 'candidate',
      original_value: null,
      citations: [{ file_id: 'f_21', file_name: '智慧园区建设需求书.pdf', page_no: 7 }],
      conflict_group: '园区占地面积',
      updated_at: ts(20),
    },
    {
      id: 'pb_3',
      project_id: 'p_2',
      canonical_name: '接入点位数量',
      value: '4800',
      unit: '个',
      note: '',
      status: 'candidate',
      original_value: null,
      citations: [{ file_id: 'f_21', file_name: '智慧园区建设需求书.pdf', page_no: 11 }],
      conflict_group: null,
      updated_at: ts(20),
    },
    {
      id: 'pb_4',
      project_id: 'p_2',
      canonical_name: '物联网协议',
      value: 'MQTT',
      unit: '',
      note: '',
      status: 'candidate',
      original_value: null,
      citations: [],
      conflict_group: null,
      updated_at: ts(20),
    },
    {
      id: 'pb_5',
      project_id: 'p_2',
      canonical_name: '平台并发能力',
      value: '2000',
      unit: 'TPS',
      note: '',
      status: 'candidate',
      original_value: null,
      citations: [],
      conflict_group: null,
      updated_at: ts(20),
    },
  ],
  p_3: [],
}

const OUTLINES: Record<string, Outline | null> = {
  p_1: {
    content_md: OUTLINE_P1,
    status: 'confirmed',
    version: 2,
    updated_at: ts(9),
  },
  p_2: null,
  p_3: {
    content_md: OUTLINE_P1.replace(/7\. 风险控制与保障措施/, '7. 运维保障与培训'),
    status: 'confirmed',
    version: 1,
    updated_at: ts(80),
  },
}

function chapter(
  id: string,
  order: number,
  title: string,
  status: ChapterStatus,
  content: string,
  extra: Partial<ChapterDetail> = {},
): ChapterDetail {
  const wordCount = content.replace(/\s/g, '').length
  return {
    id,
    order_index: order,
    title,
    level: 2,
    status,
    truncated: false,
    summary: content
      .split('\n\n')
      .filter((p) => p.trim() && !p.startsWith('#') && !p.startsWith('!') && !p.startsWith('|'))
      .slice(0, 1)
      .join('')
      .slice(0, 120),
    summary_stale: false,
    stale_reasons: [],
    review_issue_count: 0,
    word_count: wordCount,
    target_chars: 2000,
    updated_at: ts(8),
    outline_note: '覆盖设计要点、取舍与依据，避免与相邻章节重复。',
    content_md: content,
    error_code: null,
    error_message: null,
    reviews: [],
    ...extra,
  }
}

const CHAPTERS: Record<string, ChapterDetail[]> = {
  p_1: [
    chapter('c_1', 1, '项目背景与建设目标', 'confirmed', MD_CH1),
    chapter('c_2', 2, '现状分析与需求', 'confirmed', MD_CH2),
    chapter('c_3', 3, '总体技术架构设计', 'confirmed', MD_CH3),
    chapter('c_4', 4, '网络架构设计', 'stale', MD_CH4, {
      stale_reasons: [
        { param_id: 'pa_1', name: '核心交换机型号', old_value: 'S12700E', new_value: 'S12700E-8' },
        { param_id: 'pa_5', name: '项目预算', old_value: '1200', new_value: '1350' },
      ],
    }),
    chapter('c_5', 5, '机房与配套设计', 'awaiting_confirm', MD_CH5, {
      review_issue_count: ISSUES_CH5.length,
      reviews: [{ round: 0, issues: ISSUES_CH5, applied: false, created_at: ts(7) }],
    }),
    chapter('c_6', 6, '实施进度与工期安排', 'pending', '', { summary: '', word_count: 0 }),
    chapter('c_7', 7, '风险控制与保障措施', 'failed', MD_CH7_FAILED, {
      summary: '',
      word_count: 0,
      error_code: 'model_timeout',
      error_message: '写作模型调用超时（600s），已保留已生成内容为空',
    }),
  ],
  p_2: [],
  p_3: [
    chapter('d_1', 1, '项目背景与建设目标', 'confirmed', MD_CH1),
    chapter('d_2', 2, '现状分析与需求', 'confirmed', MD_CH2),
    chapter('d_3', 3, '总体技术架构设计', 'confirmed', MD_CH3),
    chapter('d_4', 4, '网络架构设计', 'confirmed', MD_CH4),
    chapter('d_5', 5, '机房与配套设计', 'confirmed', MD_CH5),
    chapter('d_6', 6, '实施进度与工期安排', 'confirmed', REWRITE_BODY),
    chapter('d_7', 7, '运维保障与培训', 'confirmed', MD_CH3.replace(/^## 3\./gm, '## 7.')),
  ],
}

const PROJECTS: Project[] = [
  {
    id: 'p_1',
    name: '市政务云核心网络改造技术方案',
    stage: 'writing',
    created_at: ts(52),
    updated_at: ts(1),
  },
  {
    id: 'p_2',
    name: '智慧园区物联网平台建设方案',
    stage: 'params_pending',
    created_at: ts(72),
    updated_at: ts(20),
  },
  {
    id: 'p_3',
    name: '数据中心机房扩容技术方案',
    stage: 'completed',
    created_at: ts(120),
    updated_at: ts(60),
  },
]

const EXPERIENCES: Record<string, ExperienceItem[]> = {
  p_1: [
    {
      id: 'e_1',
      scope: 'project',
      category: 'preference',
      content: '正文统一使用「本次改造」自称，不使用「本项目」以外的人称；章节标题不加序号前缀的重复编号。',
      source: 'template',
      source_chapter_id: null,
      adopt_count: 12,
      updated_at: ts(40),
    },
    {
      id: 'e_2',
      scope: 'project',
      category: 'structure',
      content: '每章以结论句开篇，先给设计取值，再给依据；表格优先于长段落罗列设备清单。',
      source: 'edit',
      source_chapter_id: 'c_3',
      adopt_count: 5,
      updated_at: ts(10),
    },
    {
      id: 'e_3',
      scope: 'project',
      category: 'review',
      content: '引用参数时必须标注单位与口径来源；同一参数在同一章内不得出现两个取值。',
      source: 'review',
      source_chapter_id: 'c_5',
      adopt_count: 3,
      updated_at: ts(7),
    },
    {
      id: 'e_4',
      scope: 'project',
      category: 'preference',
      content: '风险类表述避免绝对化措辞，采用「在……条件下可能……」的限定句式。',
      source: 'rewrite',
      source_chapter_id: 'c_4',
      adopt_count: 2,
      updated_at: ts(6),
    },
  ],
  p_2: [],
  p_3: [],
}

const GLOBAL_EXPERIENCES: ExperienceItem[] = [
  {
    id: 'g_1',
    scope: 'global',
    category: 'structure',
    content: '技术方案按「背景—现状—架构—分项设计—实施—投资—风险」七段式组织，评审通过率最高。',
    source: 'exemplar',
    source_chapter_id: null,
    adopt_count: 34,
    updated_at: ts(200),
  },
  {
    id: 'g_2',
    scope: 'global',
    category: 'preference',
    content: '设备选型表述给出型号与关键容量即可，不展开厂商宣传性描述。',
    source: 'exemplar',
    source_chapter_id: null,
    adopt_count: 21,
    updated_at: ts(210),
  },
  {
    id: 'g_3',
    scope: 'global',
    category: 'review',
    content: '投资概算必须与设备清单数量逐项对应，避免出现清单外费用。',
    source: 'review',
    source_chapter_id: null,
    adopt_count: 17,
    updated_at: ts(220),
  },
]

/* ------------------------------------------------------------ 运行时状态 */

const stages: Record<string, Stage> = Object.fromEntries(PROJECTS.map((p) => [p.id, p.stage]))
const running: Record<string, { run_id: string; kind: string; chapter_id: string | null } | null> = {
  p_1: null,
  p_2: null,
  p_3: null,
}
const timers = new Map<string, ReturnType<typeof setTimeout>>()

function projectOrThrow(pid: string): Project {
  const p = PROJECTS.find((x) => x.id === pid)
  if (!p) throw new ApiError(404, 'project_not_found', `项目不存在: ${pid}`)
  return p
}

function chaptersOf(pid: string): ChapterDetail[] {
  if (!CHAPTERS[pid]) CHAPTERS[pid] = []
  return CHAPTERS[pid]
}

/** 列表契约（services/writing.py::chapter_list_item）——不含正文与评审历史 */
function listItem(c: ChapterDetail): ChapterListItem {
  return clone({
    id: c.id,
    order_index: c.order_index,
    title: c.title,
    level: c.level,
    status: c.status,
    truncated: c.truncated,
    summary: c.summary,
    summary_stale: c.summary_stale,
    stale_reasons: c.stale_reasons,
    review_issue_count: c.review_issue_count,
    word_count: c.word_count,
    target_chars: c.target_chars,
    updated_at: c.updated_at,
  })
}

function paramsPayload(pid: string): ParamsPayload {
  const items = PARAMS[pid] ?? []
  const counts = { candidate: 0, confirmed: 0, modified: 0, rejected: 0 }
  items.forEach((i) => (counts[i.status] += 1))
  const groups = new Set<string>()
  const seen = new Map<string, number>()
  items.forEach((i) => {
    const key = `${i.canonical_name}__${i.unit}`
    seen.set(key, (seen.get(key) ?? 0) + 1)
  })
  seen.forEach((n, key) => {
    if (n > 1) groups.add(key)
  })
  return {
    stage: stages[pid],
    counts,
    conflict_group_count: groups.size,
    truncated: pid === 'p_1' ? 2 : 0,
    items: clone(items).map((i) => ({
      ...i,
      conflict_group:
        (seen.get(`${i.canonical_name}__${i.unit}`) ?? 0) > 1 ? i.canonical_name : null,
    })),
  }
}

function assembleDocument(pid: string): string {
  const p = projectOrThrow(pid)
  if (p.stage !== 'writing' && p.stage !== 'completed') {
    throw new ApiError(409, 'project_stage_invalid', '当前阶段不可生成全文（需 writing/completed）')
  }
  const chapters = chaptersOf(pid)
  if (chapters.length === 0) {
    throw new ApiError(409, 'chapters_not_confirmed', '项目暂无章节，无法生成汇总')
  }
  const blocked = chapters.filter((c) => c.status !== 'confirmed')
  if (blocked.length > 0) {
    throw new ApiError(
      409,
      'chapters_not_confirmed',
      `存在未确认章节：${blocked.map((c) => `${c.title}(${c.status})`).join('、')}`,
    )
  }
  return `# ${p.name}\n\n` + chapters.map((c) => c.content_md).join('\n\n')
}

/* ------------------------------------------------------------ 异步动作 */

function after(ms: number, fn: () => void): void {
  const t = setTimeout(fn, ms)
  timers.set(nid('t'), t)
}

function streamChapter(pid: string, cid: string, body: string) {
  const c = chaptersOf(pid).find((x) => x.id === cid)
  if (!c) return
  c.status = 'writing'
  c.content_md = ''
  c.stale_reasons = []
  c.error_code = null
  c.error_message = null
  c.reviews = []
  c.review_issue_count = 0
  emit(pid, 'chapter.started', { chapter_id: cid })
  const step = 36
  let i = 0
  const tick = () => {
    if (i >= body.length) {
      c.content_md = body
      c.status = 'awaiting_confirm'
      c.word_count = body.replace(/\s/g, '').length
      c.summary = body.split('\n\n')[1]?.slice(0, 120) ?? ''
      c.review_issue_count = 1
      c.reviews = [
        {
          round: 0,
          issues: [
            {
              severity: 'medium',
              type: 'structure',
              quote: '项目总工期按 90 天控制',
              suggestion: '建议补充与设备到货周期的对应关系，说明 90 天工期假设。',
            },
          ],
          applied: false,
          created_at: new Date().toISOString(),
        },
      ]
      running[pid] = null
      emit(pid, 'chapter.awaiting_confirm', { chapter_id: cid, review_issue_count: 1 })
      return
    }
    const piece = body.slice(i, i + step)
    i += step
    emit(pid, 'chapter.delta', { chapter_id: cid, delta: piece })
    after(32, tick)
  }
  after(180, tick)
}

/* ------------------------------------------------------------------- API */

/* mock 项目是网络架构方案，覆盖率演示按"章节语义 → 组塔模板路径"映射，
   故意留一章（机房与配套）不命中，用于展示"继承全局规范"的缺失态。 */
const CHAPTER_SKILLS: [string, string][] = [
  ['背景', '01-前言'],
  ['前言', '01-前言'],
  ['概况', '02-工程概况'],
  ['现状', '02-工程概况'],
  ['需求', '02-工程概况'],
  ['工艺标准', '03-施工工艺标准'],
  ['结构特点', '04-铁塔结构特点'],
  ['技术架构', '05-施工方案概述'],
  ['施工方案', '06-施工方案'],
  ['网络架构', '06-施工方案'],
  ['实施进度', '06-施工方案'],
  ['进度', '06-施工方案'],
  ['质量', '07-质量保证措施'],
  ['风险', '08-安全保证措施'],
  ['安全', '08-安全保证措施'],
  ['应急', '09-现场应急处置措施'],
  ['环保', '10-环境保护与水土保持'],
]

const SECTION_SKILLS: [string, string][] = [
  ['抱杆安装', '06-施工方案/04-抱杆安装'],
  ['抱杆组装', '06-施工方案/05-抱杆组装'],
  ['塔身吊装', '06-施工方案/07-塔身吊装'],
  ['塔头吊装', '06-施工方案/08-塔头吊装'],
  ['防坠落', '03-施工工艺标准/05-防坠落装置安装'],
  ['建设目标', '01-前言/01-建设目标'],
  ['建设内容', '01-前言/02-建设内容'],
  ['业务需求', '02-工程概况/02-业务需求'],
  ['设计取舍', '05-施工方案概述/02-关键设计取舍'],
  ['汇聚', '06-施工方案/02-汇聚与接入'],
  ['地址', '06-施工方案/03-网络地址与路由'],
  ['供电', '06-施工方案/05-供电与制冷'],
  ['关键路径', '06-施工方案/02-关键路径'],
  ['里程碑', '06-施工方案/03-里程碑'],
  ['回退', '09-现场应急处置措施/02-回退'],
  ['验收', '07-质量保证措施/03-验收'],
]

function matchSkill(title: string, table: [string, string][]): string | null {
  const hit = table.find(([keyword]) => title.includes(keyword))
  return hit ? hit[1] : null
}

function outlineChapterTitles(md: string): string[] {
  return md
    .split('\n')
    .filter((line) => line.startsWith('## '))
    .map((line) => line.slice(3).trim())
}

function outlineSectionTitles(md: string, chapter: string): string[] {
  const lines = md.split('\n').filter((line) => line.startsWith('## '))
  const key = chapter.replace(/^\d+(\.\d+)*[\s、.]*/, '')
  const start = lines.findIndex((line) => line.includes(key))
  if (start < 0) return []
  const level = (lines[start].match(/^#+/) ?? ['##'])[0].length
  const out: string[] = []
  for (const line of lines.slice(start + 1)) {
    const m = line.match(/^(#+)\s+(.+)$/)
    if (!m) continue
    if (m[1].length <= level) break
    out.push(m[2].trim())
  }
  if (out.length > 0) return out
  // 退化路径：大纲里章与节同为二级时，按编号前缀归属（## 4.2 / ## 4.3）
  const chapterNo = chapter.match(/^(\d+)/)?.[1]
  if (!chapterNo) return []
  const pattern = new RegExp(`^${chapterNo}(\\.[0-9]+)+[\\s、.]`)
  return lines.map((line) => line.slice(3).trim()).filter((text) => pattern.test(text))
}

export const mockApi = {
  async listProjects(): Promise<Project[]> {
    await delay(120)
    return clone(PROJECTS)
  },

  async createProject(name: string): Promise<Project> {
    await delay(160)
    const trimmed = name.trim()
    if (!trimmed) throw new ApiError(422, 'validation_error', 'name 不能为空')
    const p: Project = {
      id: nid('p'),
      name: trimmed,
      stage: 'materials',
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    }
    PROJECTS.unshift(p)
    stages[p.id] = 'materials'
    FILES[p.id] = []
    PARAMS[p.id] = []
    CHAPTERS[p.id] = []
    OUTLINES[p.id] = null
    IMAGES[p.id] = []
    return clone(p)
  },

  async renameProject(pid: string, name: string): Promise<Project> {
    await delay(140)
    const p = projectOrThrow(pid)
    if (!name.trim()) throw new ApiError(422, 'validation_error', 'name 不能为空')
    p.name = name.trim()
    p.updated_at = new Date().toISOString()
    return clone(p)
  },

  async deleteProject(pid: string): Promise<void> {
    await delay(160)
    projectOrThrow(pid)
    const busy = (FILES[pid] ?? []).some((f) =>
      ['pending', 'uploaded', 'submitted', 'parsing'].includes(f.parse_status),
    )
    if (busy) throw new ApiError(409, 'project_busy', '项目存在非终态解析文件，不能删除')
    const idx = PROJECTS.findIndex((p) => p.id === pid)
    PROJECTS.splice(idx, 1)
  },

  async getProject(pid: string): Promise<Project> {
    await delay(80)
    const p = projectOrThrow(pid)
    const files = FILES[pid] ?? []
    const by: Record<string, number> = {}
    files.forEach((f) => (by[f.parse_status] = (by[f.parse_status] ?? 0) + 1))
    return clone({ ...p, stage: stages[pid], files: { total: files.length, by_parse_status: by } })
  },

  async listFiles(pid: string): Promise<FileItem[]> {
    await delay(90)
    projectOrThrow(pid)
    return clone(FILES[pid] ?? [])
  },

  async uploadFile(pid: string, file: File, category: Category): Promise<FileItem> {
    await delay(240)
    projectOrThrow(pid)
    const item: FileItem = {
      id: nid('f'),
      category,
      original_filename: file.name,
      parse_status: 'pending',
      file_size: file.size,
      chunk_count: 0,
      image_count: 0,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
    }
    if (!FILES[pid]) FILES[pid] = []
    FILES[pid].unshift(item)
    emit(pid, 'file.created', { file_id: item.id, parse_status: 'pending' })
    setTimeout(() => {
      item.parse_status = 'parsing'
      emit(pid, 'file.parse.progress', { file_id: item.id, parse_status: 'parsing' })
    }, 900)
    setTimeout(() => {
      item.parse_status = 'completed'
      item.chunk_count = 48
      item.image_count = 4
      item.updated_at = new Date().toISOString()
      emit(pid, 'file.parse.completed', { file_id: item.id, parse_status: 'completed' })
    }, 3200)
    return clone(item)
  },

  async reparseFile(pid: string, fid: string): Promise<void> {
    await delay(200)
    const f = (FILES[pid] ?? []).find((x) => x.id === fid)
    if (!f) throw new ApiError(404, 'file_not_found', '文件不存在')
    if (f.parse_status !== 'failed')
      throw new ApiError(409, 'parse_not_failed', '仅 failed 状态可重新解析')
    f.parse_status = 'pending'
    f.parse_error_code = null
    f.parse_error_message = null
    emit(pid, 'file.parse.progress', { file_id: fid, parse_status: 'pending' })
  },

  async deleteFile(pid: string, fid: string): Promise<void> {
    await delay(160)
    const list = FILES[pid] ?? []
    const f = list.find((x) => x.id === fid)
    if (!f) throw new ApiError(404, 'file_not_found', '文件不存在')
    if (['pending', 'uploaded', 'submitted', 'parsing'].includes(f.parse_status))
      throw new ApiError(409, 'file_busy', '文件解析非终态，不能删除')
    FILES[pid] = list.filter((x) => x.id !== fid)
    emit(pid, 'file.deleted', { file_id: fid })
  },

  async fileMarkdown(_pid: string, fid: string): Promise<string> {
    await delay(120)
    if (fid === 'f_2') return MD_CH2
    if (fid === 'f_3') return `# 技术方案模板\n\n${OUTLINE_P1}`
    return `# 资料解析结果\n\n${MD_CH1}`
  },

  async extractParams(pid: string): Promise<void> {
    await delay(200)
    projectOrThrow(pid)
    const busy = running[pid]?.kind === 'params_extract'
    if (busy) throw new ApiError(409, 'params_busy', '同项目参数抽取在途')
    running[pid] = { run_id: nid('run'), kind: 'params_extract', chapter_id: null }
    emit(pid, 'params.extract.started', {})
    after(1800, () => {
      if (!PARAMS[pid] || PARAMS[pid].length === 0) PARAMS[pid] = clone(PARAMS.p_1 ?? []).map((p) => ({
        ...p,
        id: nid('pa'),
        project_id: pid,
      }))
      stages[pid] = 'params_pending'
      running[pid] = null
      emit(pid, 'project.stage', { stage: 'params_pending' })
      emit(pid, 'params.extract.completed', { counts: paramsPayload(pid).counts })
    })
  },

  async listParams(pid: string): Promise<ParamsPayload> {
    await delay(90)
    projectOrThrow(pid)
    return paramsPayload(pid)
  },

  async patchParam(
    pid: string,
    itemId: string,
    patch: Partial<Pick<ParamItem, 'value' | 'unit' | 'note' | 'status' | 'canonical_name'>>,
  ): Promise<void> {
    await delay(140)
    const list = PARAMS[pid] ?? []
    const item = list.find((x) => x.id === itemId)
    if (!item) throw new ApiError(404, 'param_not_found', `参数不存在: ${itemId}`)
    const valueChanged = patch.value !== undefined && patch.value !== item.value
    const keyChanged =
      valueChanged ||
      (patch.unit !== undefined && patch.unit !== item.unit) ||
      (patch.canonical_name !== undefined && patch.canonical_name !== item.canonical_name)
    const oldValue = item.value
    Object.assign(item, patch)
    if (valueChanged && patch.status === undefined) item.status = 'modified'
    if (valueChanged && item.original_value === null) item.original_value = oldValue
    item.updated_at = new Date().toISOString()
    emit(pid, 'params.updated', { item_id: itemId, status: item.status, counts: paramsPayload(pid).counts })

    // §9.5 联动：参数变更 → 引用了旧值的章节置 stale（writing/completed 才联动）
    if (keyChanged && ['writing', 'completed'].includes(stages[pid]) &&
        ['confirmed', 'modified'].includes(item.status)) {
      chaptersOf(pid)
        .filter((c) => c.status === 'confirmed' && c.content_md.includes(oldValue))
        .forEach((c) => {
          c.status = 'stale'
          c.stale_reasons = [
            ...c.stale_reasons.filter((r) => r.param_id !== item.id),
            {
              param_id: item.id,
              name: item.canonical_name,
              old_value: oldValue,
              new_value: item.value,
            },
          ]
          emit(pid, 'chapter.stale', { chapter_id: c.id, reasons: c.stale_reasons })
        })
    }
  },

  async createParam(
    pid: string,
    body: { canonical_name: string; value: string; unit: string; note: string },
  ): Promise<void> {
    await delay(160)
    projectOrThrow(pid)
    if (!PARAMS[pid]) PARAMS[pid] = []
    PARAMS[pid].push({
      id: nid('pa'),
      project_id: pid,
      canonical_name: body.canonical_name,
      value: body.value,
      unit: body.unit,
      note: body.note,
      status: 'modified',
      original_value: null,
      citations: [],
      conflict_group: null,
      updated_at: new Date().toISOString(),
    })
    emit(pid, 'params.updated', { item_id: null, status: 'modified', counts: paramsPayload(pid).counts })
  },

  async acceptAll(pid: string): Promise<void> {
    await delay(180)
    const list = PARAMS[pid] ?? []
    list.forEach((p) => {
      if (p.status === 'candidate') p.status = 'confirmed'
    })
    emit(pid, 'params.updated', { item_id: null, status: 'confirmed', counts: paramsPayload(pid).counts })
  },

  async confirmParams(pid: string, ackEmpty: boolean): Promise<void> {
    await delay(220)
    const { counts } = paramsPayload(pid)
    if (counts.candidate > 0)
      throw new ApiError(409, 'params_pending_items', `仍有 ${counts.candidate} 条候选未裁决`)
    const injectable = counts.confirmed + counts.modified
    if (injectable === 0 && !ackEmpty)
      throw new ApiError(409, 'params_empty', '0 条可注入参数，须显式 ack_empty 确认')
    stages[pid] = 'outline_pending'
    emit(pid, 'project.stage', { stage: 'outline_pending' })
    emit(pid, 'params.confirmed', { confirmed: injectable })
  },

  async getOutline(pid: string): Promise<Outline | null> {
    await delay(90)
    projectOrThrow(pid)
    return clone(OUTLINES[pid] ?? null)
  },

  async generateOutline(pid: string): Promise<void> {
    await delay(180)
    if (stages[pid] !== 'outline_pending')
      throw new ApiError(409, 'project_stage_invalid', '当前阶段不可生成大纲')
    if (running[pid]?.kind === 'outline')
      throw new ApiError(409, 'outline_busy', '同项目大纲生成在途')
    running[pid] = { run_id: nid('run'), kind: 'outline', chapter_id: null }
    emit(pid, 'outline.started', {})
    after(2000, () => {
      const cur = OUTLINES[pid]
      OUTLINES[pid] = {
        content_md: cur?.content_md ?? OUTLINE_P1,
        status: 'draft',
        version: (cur?.version ?? 0) + 1,
        updated_at: new Date().toISOString(),
      }
      running[pid] = null
      emit(pid, 'outline.updated', { version: OUTLINES[pid]!.version })
    })
  },

  async saveOutline(pid: string, content_md: string): Promise<void> {
    await delay(180)
    if (!content_md.trim()) throw new ApiError(422, 'outline_empty', '大纲为空')
    const cur = OUTLINES[pid]
    OUTLINES[pid] = {
      content_md,
      status: 'draft',
      version: cur?.version ?? 1,
      updated_at: new Date().toISOString(),
    }
    emit(pid, 'outline.updated', { version: OUTLINES[pid]!.version })
  },

  async confirmOutline(pid: string): Promise<void> {
    await delay(320)
    const cur = OUTLINES[pid]
    if (!cur) throw new ApiError(404, 'outline_not_found', '尚无大纲，请先生成或编辑')
    const headings = cur.content_md
      .split('\n')
      .filter((l) => /^##\s+/.test(l.trim()))
      .map((l) => l.replace(/^##\s+/, '').trim())
    const existing = chaptersOf(pid)
    const conflict = existing.filter((c) => c.status === 'confirmed' && !headings.some((h) => h.includes(c.title)))
    if (conflict.length > 0 && stages[pid] === 'writing') {
      throw new ApiError(
        409,
        'outline_conflict',
        `大纲删除已确认章节：${conflict.map((c) => c.title).join('、')}`,
      )
    }
    const created: ChapterDetail[] = headings.map((h, i) => {
      const found = existing.find((c) => h.includes(c.title))
      return found ?? chapter(nid('c'), i + 1, h.replace(/^\d+\.\s*/, ''), 'pending', '')
    })
    CHAPTERS[pid] = created.map((c, i) => ({ ...c, order_index: i + 1 }))
    OUTLINES[pid] = { ...cur, status: 'confirmed' }
    stages[pid] = 'writing'
    emit(pid, 'outline.confirmed', { version: cur.version, created: 0, kept: created.length, deleted: 0 })
    emit(pid, 'project.stage', { stage: 'writing' })
  },

  /** 章节 skill 覆盖度（演示：p_1 带工法覆盖层，p_2 无覆盖层） */
  async getSkillCoverage(pid: string): Promise<SkillCoverage> {
    await delay(90)
    const [outline, chapters] = await Promise.all([this.getOutline(pid), this.listChapters(pid)])
    const md = outline?.content_md ?? ''
    const titles = chapters.length > 0 ? chapters.map((c) => c.title) : outlineChapterTitles(md)
    return {
      enabled: true,
      template: 'tower-erection',
      procedure: pid === 'p_1' ? '落地双摇臂抱杆' : '',
      items: titles.map((title) => {
        const path = matchSkill(title, CHAPTER_SKILLS)
        return {
          title,
          matched: path,
          layers: path ? 1 : 0,
          missing: path === null,
          sections: outlineSectionTitles(md, title).map((section) => {
            const hit = matchSkill(section, SECTION_SKILLS)
            return { title: section, matched: hit, layers: hit ? 1 : 0, missing: hit === null }
          }),
        }
      }),
    }
  },

  async listChapters(pid: string): Promise<ChapterListItem[]> {
    await delay(90)
    projectOrThrow(pid)
    return chaptersOf(pid).map(listItem)
  },

  async getChapter(pid: string, cid: string): Promise<ChapterDetail> {
    await delay(70)
    const c = chaptersOf(pid).find((x) => x.id === cid)
    if (!c) throw new ApiError(404, 'chapter_not_found', `章节不存在: ${cid}`)
    return clone(c)
  },

  async generateChapter(
    pid: string,
    cid: string,
    opts: { rewrite_instruction?: string | null; target_chars?: number | null } = {},
  ): Promise<void> {
    await delay(160)
    const c = chaptersOf(pid).find((x) => x.id === cid)
    if (!c) throw new ApiError(404, 'chapter_not_found', `章节不存在: ${cid}`)
    if (c.status === 'confirmed') throw new ApiError(409, 'chapter_confirmed', '已确认章节不能重新生成')
    if (c.status === 'writing') throw new ApiError(409, 'chapter_busy', '章节生成在途')
    if (running[pid]) throw new ApiError(409, 'chapter_busy', '同项目写作在途')
    const unconfirmedBefore = chaptersOf(pid).filter(
      (x) => x.order_index < c.order_index && x.status !== 'confirmed',
    )
    if (unconfirmedBefore.length > 0)
      throw new ApiError(
        409,
        'chapter_out_of_order',
        `前序章节未确认: ${unconfirmedBefore.map((x) => x.title).join('、')}`,
      )
    if (opts.target_chars) c.target_chars = opts.target_chars
    running[pid] = { run_id: nid('run'), kind: 'chapter', chapter_id: cid }
    stages[pid] = 'writing'
    const body =
      c.order_index === 4 ? MD_CH4_REWRITTEN : c.order_index === 7 ? MD_CH7 : REWRITE_BODY
    streamChapter(pid, cid, body)
  },

  async confirmChapter(pid: string, cid: string, content_md: string | null): Promise<void> {
    await delay(220)
    const c = chaptersOf(pid).find((x) => x.id === cid)
    if (!c) throw new ApiError(404, 'chapter_not_found', `章节不存在: ${cid}`)
    if (c.status === 'writing') throw new ApiError(409, 'chapter_busy', '章节生成在途，不能确认')
    const edited = content_md !== null && content_md !== c.content_md
    if (edited) {
      c.content_md = content_md
      c.word_count = content_md.replace(/\s/g, '').length
      c.summary = content_md.split('\n\n')[1]?.slice(0, 120) ?? ''
    }
    c.status = 'confirmed'
    c.stale_reasons = []
    c.updated_at = new Date().toISOString()
    emit(pid, 'chapter.confirmed', { chapter_id: cid, edited, summary_regenerated: edited })
    if (chaptersOf(pid).every((x) => x.status === 'confirmed')) {
      stages[pid] = 'completed'
      emit(pid, 'project.stage', { stage: 'completed' })
    }
  },

  async recheckChapter(pid: string, cid: string): Promise<void> {
    await delay(160)
    const c = chaptersOf(pid).find((x) => x.id === cid)
    if (!c) throw new ApiError(404, 'chapter_not_found', `章节不存在: ${cid}`)
    if (c.status !== 'stale') throw new ApiError(409, 'chapter_not_stale', '章节非 stale，无需复核')
    c.status = 'confirmed'
    c.stale_reasons = []
    emit(pid, 'chapter.rechecked', { chapter_ids: [cid], batch: false })
    if (chaptersOf(pid).every((x) => x.status === 'confirmed')) {
      stages[pid] = 'completed'
      emit(pid, 'project.stage', { stage: 'completed' })
    }
  },

  async recheckAll(pid: string): Promise<number> {
    await delay(200)
    const stale = chaptersOf(pid).filter((c) => c.status === 'stale')
    stale.forEach((c) => {
      c.status = 'confirmed'
      c.stale_reasons = []
    })
    if (stale.length) emit(pid, 'chapter.rechecked', { chapter_ids: stale.map((c) => c.id), batch: true })
    if (chaptersOf(pid).every((x) => x.status === 'confirmed') && chaptersOf(pid).length > 0) {
      stages[pid] = 'completed'
      emit(pid, 'project.stage', { stage: 'completed' })
    }
    return stale.length
  },

  async listImages(pid: string): Promise<ImageItem[]> {
    await delay(70)
    return clone(IMAGES[pid] ?? [])
  },

  async replaceImage(pid: string, imgId: string, file: File): Promise<void> {
    await delay(320)
    const img = (IMAGES[pid] ?? []).find((x) => x.id === imgId)
    if (!img) throw new ApiError(404, 'image_not_found', '图片不存在')
    if (img.status === 'deleted') throw new ApiError(409, 'image_deleted', '图片已删除')
    const ok = /\.(jpg|jpeg|png|gif|bmp)$/i.test(file.name)
    if (!ok) throw new ApiError(415, 'unsupported_type', '仅支持 jpg/jpeg/png/gif/bmp')
    img.source = 'user_upload'
    img.zip_entry_name = `uploads/${file.name}`
    emit(pid, 'image.updated', { image_id: imgId, action: 'replaced' })
  },

  async deleteImage(pid: string, imgId: string): Promise<void> {
    await delay(220)
    const img = (IMAGES[pid] ?? []).find((x) => x.id === imgId)
    if (!img) throw new ApiError(404, 'image_not_found', '图片不存在')
    if (img.status === 'deleted') throw new ApiError(409, 'image_deleted', '图片已删除')
    img.status = 'deleted'
    const affected: string[] = []
    chaptersOf(pid).forEach((c) => {
      const before = c.content_md
      c.content_md = c.content_md.replace(new RegExp(`^!\\[[^\\]]*\\]\\([^)]*${imgId}[^)]*\\)\\s*$\\n?`, 'gm'), '')
      if (c.content_md !== before) affected.push(c.id)
    })
    emit(pid, 'image.updated', { image_id: imgId, action: 'deleted', chapter_ids: affected })
  },

  async getDocument(pid: string): Promise<string> {
    await delay(180)
    return assembleDocument(pid)
  },

  async getDocx(pid: string): Promise<Blob> {
    await delay(300)
    assembleDocument(pid)
    return new Blob(['设计基线 mock：未生成真实 docx'], { type: 'text/plain' })
  },

  async listExperiences(pid: string): Promise<ExperienceItem[]> {
    await delay(80)
    return clone(EXPERIENCES[pid] ?? [])
  },

  async listGlobalExperiences(): Promise<ExperienceItem[]> {
    await delay(80)
    return clone(GLOBAL_EXPERIENCES)
  },

  subscribe(pid: string, cb: (e: ProjectEvent) => void): () => void {
    if (!listeners.has(pid)) listeners.set(pid, new Set())
    listeners.get(pid)!.add(cb)
    // connected 快照：真实实现由后端首发，这里模拟同形载荷
    setTimeout(() => {
      cb({
        event: 'connected',
        data: {
          snapshot: (FILES[pid] ?? [])
            .filter((f) => ['pending', 'uploaded', 'submitted', 'parsing'].includes(f.parse_status))
            .map((f) => ({ file_id: f.id, parse_status: f.parse_status })),
          project: { stage: stages[pid], running: running[pid], counts: {} },
        },
      })
    }, 60)
    return () => {
      listeners.get(pid)?.delete(cb)
    }
  },

  resolveImageSrc(src: string): string {
    const m = /\/images\/([^/]+)\/content/.exec(src)
    if (!m) return src
    const found = Object.values(IMAGES)
      .flat()
      .find((i) => i.id === m[1])
    return found?.content_url ?? src
  },

  /** 设计基线专用：mock 模式下不产生真实 docx 字节 */
  isMock: true,
}

export type MockApi = typeof mockApi
export { IMG_TOPOLOGY }
