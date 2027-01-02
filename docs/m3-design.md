# M3 详细设计：前端 + 导出

> 状态：**已裁决（对齐稿）**。B1–B10 于 2027-01-01 按建议值起草，2027-01-02 经需求基线对齐复审：
> **B1/B2 被 D46 修订**（模板 docx 从「非目标」翻转为样式底，公式走 OMML）、**B3 门禁扩展**（D41/D43/D44）、
> **B4/B5 保留但事件须过契约门**（D47）、**B8 已落地**（M4-2 契约测试合并）、非目标中鉴权条目被 D45 修订。
> 本文是 M3 剩余工作（图片后端、docx 导出后端）与前端多方案改造的实施设计。
> 依据：[requirements.md](requirements.md)（需求基线 v1，最高优先）· [decisions.md](decisions.md)
> D4/D5/D7/D14/D21/D26→D45/D36–D47 · [roadmap.md](roadmap.md) · [workflow.md](workflow.md)。
> 关联：[m1-design.md](m1-design.md)（文件/图片/SSE 约定）、[m2-design.md](m2-design.md)（写作 API/状态机/SSE 事件——前端消费的唯一后端契约，本文不重复其定义）、[calc-design.md](calc-design.md)（计算书联动）。
> 约束：不改 M1/M2 已确认的行为语义；M3 表结构增量自 **`005_m3.sql`** 起编
> （003/004 已被 calc 子系统占用、`user_version` 现为 4，不得前插）；后端不新增模型调用（导出与图片操作均为确定性逻辑）。

## 1. 范围与非目标

**范围内**：

- **后端补位**：图片元数据列表与二进制内容端点（M1 §5.3 已设计、**未实现**——见 §5.1 缺口说明）；图片替换 / 保留 / 删除 API（D7）；docx 导出端点（D14，含封面/页眉/目录最小集）；`005_m3.sql`；SSE 新增 `image.updated` 事件（**落地时必须同步登记 `event_names.EMITTED_EVENTS` + client.ts 订阅并过 `tests/test_sse_contract.py` 契约门——D47**）。
- **前端**：React 18 + Vite + Ant Design（D5）单页应用；项目列表与创建；项目工作台左右两栏（左阶段驱动操作面板、右文档流可编辑 + 渲染切换）；资料上传与解析状态；参数确认流程；大纲编辑/确认；逐章流式渲染与章节卡片确认（通过 / 意见重写 / 直接编辑）；stale 提示与复核；图片点击替换（上传 / 保留 / 删除）；经验条目只读查看；docx 导出下载。
- **部署形态**：开发态 Vite dev server 代理 `/api`；生产态 FastAPI 挂载 `frontend/dist` 静态产物（D26 单进程不变）。

**非目标**（M3 不做）：

- 自由对话式指令智能体（后端无 chat 编排能力；左栏为阶段驱动面板 + 章级重写意见输入，见裁决 B7）；
- 指令驱动图片替换（自然语言定位图片，D7 明确留作后续增强）与 AI 生成图片；
- ~~模板化 docx 版式（按用户 .docx 模板套打）~~ → **被 D46 修订回转「范围内」**：方案模板 docx 是导出**样式底**（python-docx 打开模板再渲染 blocks），附表/附件清单在模板绑定时刻解析锁定=导出契约；仍不做的是**导出样式配置界面**与 PDF 导出；
- 经验条目编辑/删除界面（M2 §19 #5 继续挂起）；
- 章节正文级联失效追踪（M2 §19 #3 继续挂起）；
- 前端 E2E 自动化（Playwright 等）——M3 以 Vitest 组件/hook 测试 + 真实模型手工验收清单覆盖（B9）；
- ~~多用户 / 鉴权 / 远程部署（D26 单用户本地假设不变）~~ → **被 D45 修订**：本轮落**最小身份**（密码登录 + users 表 + 签名 Cookie + 编制者/总工两档，三类动作服务端硬校验总工）；仍不做的是多租户、复杂权限矩阵、域账号/集群部署（§8 域账号待定 → actor 与认证来源解耦，将来只替登录端点）。登录态与用户上下文并入前端多方案/阶段改造切片。

## 2. 术语

| 术语 | 含义 |
|------|------|
| 图片替换（replace） | 对既有 `images` 行**原位**换图：id 不变、正文引用不变，仅磁盘文件与 `source` 变化（B4） |
| 图片删除（delete） | 软删除：`images.status='deleted'` + 从引用它的章节正文中剔除引用（B4） |
| 保留（keep） | 用户对图片不做操作——无 API 动作，前端关闭弹窗即可 |
| 导出（export） | 已确认章节 Markdown → .docx 的确定性转换（无模型调用），含封面/页眉/目录域 |
| 渲染态 / 编辑态 | 右栏文档流的两种视图：react-markdown 渲染 / Markdown 源码 textarea 编辑 |
| 阶段面板 | 左栏按**方案** `documents.stage` 切换的操作区（参数 → 计算 → 大纲 → 写作 → 导出，D43 五值；资料上传统一在标段页，方案级无 `materials` 阶段） |
| 图片引用规范形 | `![](/api/projects/{pid}/images/<img_id>/content)`（M2 审查修订 I6 定的唯一可解析形） |

## 3. 裁决总表（10 项，已确认；与 D36–D47 冲突处以决策记录为准）

> 2027-01-02 对齐结论：**B1→D46 修订**（模板 docx 翻转为样式底；pandoc/docxtpl 否决理由仍成立）、
> **B2→D46 收口**（TOC 域确认，公式另走 OMML）、**B3→D41/D43/D44 门禁扩展**（方案级阶段 + 计算闸 + 引用版本）、
> **B4 保留**（原位换图语义不变；`original_stored_path` 迁移随 005）、**B5→D47 加锁**（新事件必须过契约门）、
> **B6→D36/D43 修订**（路由与阶段轴下移方案）、**B7 保留**、**B8→已随 M4-2 落地并升级为契约测试门**、
> **B9 保留**（增补：每片合并前置=全量 pytest + ruff + SSE 契约 + tsc）、**B10→重排序**（见 §11 进度标注）。

| # | 事项 | 建议裁决 | 详述 |
|---|------|----------|------|
| B1 | docx 选型（待定 #7） | **python-docx + markdown-it-py**：token 流驱动渲染器，支持 Markdown 子集（§6.2）；被否：pandoc（外部二进制，违背单进程自包含）、docxtpl（需预制模板，M3 无模板套打需求）、手写正则解析（嵌套 inline 不可靠）——「无模板套打」前提已被 D46 推翻，但 python-docx 选型不变（以模板 docx 为样式底仍是 python-docx） | §6 |
| B2 | 封面/页眉/目录范围（待定 #7 / M2 §19 #6） | 最小集：封面（方案名 + 「技术方案」+ 生成日期）、页眉（方案名）、目录（Word TOC 域，打开后更新域生成）、页脚页码域；正文宋体小四、标题黑体、1.5 倍行距；~~不做模板版式与样式配置~~ → D46：模板 docx 为样式底、字体版式继承模板；公式呈现走 OMML 优先文本兜底 | §6.3 |
| B3 | 导出端点 | `GET /api/projects/{pid}/export/docx` 同步 200 二进制（转换秒级，无模型）；门禁与 `GET /document` 完全一致（writing/completed + 全 confirmed，空项目同文案 409）；图片缺失/已删除 → 占位文本不失败。**D41/D43/D44 扩展**：阶段按**方案**判（documents.stage）；追加「被正文引用的计算项全部 confirmed 且 passed」「chapter_refs 无版本落后」「附表回填确定性校验通过」三类阻断；产物为四段式装配（D46 blocks），不再只是正文章节 | §6.4 |
| B4 | 图片替换语义 | **原位换图**：`images.id` 不变 → 章节 `content_md` 引用零改动；新文件落 `data/projects/{pid}/uploads/`，`source='user_upload'`，原 `stored_path` 存入新列 `original_stored_path`；删除 = 软删（`status='deleted'`）+ 剔除各章引用；`005_m3_images.sql` 两列；被否：新建 images 行 + 重写正文引用（`source_file_id NOT NULL` 无归属、正文重写引入编辑语义与摘要失效，代价大） | §5 |
| B5 | 图片操作与章节派生状态 | 图片替换/删除**不改章节 status、不重算摘要**：同步把 `summary_source_hash` 更新为新正文 hash（图片变化不影响文字摘要语义，避免 `summary_stale` 误报）；不触发经验提炼；门禁方案级 writing/completed（D43）；新 SSE `image.updated`——**属新增广播名，落地时同步登记 `event_names.py` 并过契约门（D47）** | §5.4 |
| B6 | 前端技术细节 | TypeScript；编辑态 = 等宽 textarea（不做 WYSIWYG）；渲染态 = react-markdown + remark-gfm；路由 HashRouter（静态挂载无需 SPA fallback）；状态 = 面板级 hooks + SSE 驱动重取，不引 Redux/React Query；生产 FastAPI 挂载 dist | §7 |
| B7 | 左栏「指令会话」形态 | 阶段驱动操作面板（上传/抽取/确认/生成/导出按钮 + 状态提示），**不是自由聊天**；章级「意见重写」经 `generate.rewrite_instruction` 承载（M2 既有契约）；被否：自由对话智能体（后端无此能力，属新里程碑） | §7.3 |
| B8 | SSE 消费策略 | 原生 EventSource（浏览器自动重连）；每次 `connected` 到达按当前阶段重取快照资源（后端 at-most-once 无回放，重连间隙事件丢失由重取兜底）；`chapter.delta` 按 chapter_id 累积，`awaiting_confirm/failed` 到达后重取章节详情 | §7.5 |
| B9 | 测试策略 | 后端：转换器纯函数单测 + 导出集成（zipfile 解 docx 断言 XML 与 word/media）+ 图片 API/门禁测试（沿用 make_app/TestClient 模式）；前端：Vitest + Testing Library（SSE hook、阶段门禁、章节卡片动作、参数冲突分组）；端到端：真实模型手工验收清单（§10） | §9 |
| B10 | 切片顺序 | 后端先行（图片补位 → 导出），再前端（脚手架 → 资料/参数 → 大纲/章节 → 图片 UI + 导出 + 验收），共 6 片，每片一分支一 PR、TDD、可独立验证 | §11 |

## 4. 总体模块结构

```
src/solution_writer/
├── migrations/005_m3_images.sql       # §5.5 两列（images.original_stored_path / status；003/004 已被 calc 占用）
├── repositories/images.py           # 增：get_for_update / replace / soft_delete / 引用扫描辅助
├── services/
│   ├── images.py                    # 新：替换/删除编排（单事务 + 正文引用剔除 + hash 同步）
│   └── export.py                    # 新：Markdown token → docx 渲染器 + 封面/页眉/目录
├── api/
│   ├── images.py                    # 新：GET 列表 / GET content / POST replace / DELETE
│   └── export.py                    # 新：GET export/docx
└── main.py                          # 增：两个 router 挂载 + frontend/dist 静态挂载（存在时）

frontend/                            # Vite + React 18 + TS + AntD（§7.2 目录）
├── package.json  vite.config.ts  tsconfig.json  index.html
└── src/
    ├── main.tsx  App.tsx  types.ts
    ├── api/        # client.ts（fetch 封装 + 错误体解析）, sse.ts（EventSource 封装）
    ├── hooks/      # useProjectEvents / useProject / useChapters …（SSE 驱动重取）
    ├── pages/      # ProjectList.tsx / Workspace.tsx
    ├── panels/     # FilesPanel / ParamsPanel / OutlinePanel / ChaptersPanel / ExportBar
    └── components/ # ChapterCard / MarkdownView / ImageReplaceModal / StageBadge / ExperienceDrawer
```

后端分层规则不变（CLAUDE.md）：SQL 只在 repositories/migrations；跨语句事务 = 单个同步函数经一次 `asyncio.to_thread`；端点 async + 协程体内 `publish`。导出为纯 CPU 同步逻辑，整体经 `asyncio.to_thread` 执行。

## 5. 图片：端点补位与替换/删除（B4 / B5）

### 5.1 缺口说明（实现级事实，已核对代码）

M1 设计 §5.3 规定了 `GET /api/projects/{pid}/images` 与 `GET …/images/{img_id}/content`，但 **M1 实现未交付这两个端点**（`api/images.py` 不存在，`main.py` 无挂载）；`ImageRepo` 已有 `get/list_by_project`。M2 写作提示词（§13.3，审查修订 I6）已要求模型以 `![](/api/projects/{pid}/images/<img_id>/content)` 引用图片——即现有章节正文可能含指向未实现端点的引用。M3 切片 1 按 M1 原设计形状补齐，前端渲染与 docx 嵌入都依赖它。

### 5.2 端点总览

| 方法 | 路径 | 语义 | 成功码 | 允许 stage |
|------|------|------|--------|------------|
| GET | `/api/projects/{pid}/images` | 图片元数据列表（M1 §5.3 形状 + `status`） | 200 | 全部 |
| GET | `/api/projects/{pid}/images/{img_id}/content` | 图片二进制（`stored_path` 磁盘内容，按真实 content-type） | 200 | 全部 |
| POST | `/api/projects/{pid}/images/{img_id}/replace` | multipart 上传新图，原位替换 | 200 | writing, completed |
| DELETE | `/api/projects/{pid}/images/{img_id}` | 软删除 + 剔除章节引用 | 200 | writing, completed |

```http
GET /api/projects/{pid}/images
→ 200 {"items": [{"id": "…", "source_file_id": "…", "zip_entry_name": "images/abc.jpg",
                  "width": 800, "height": 600, "page_no": 3, "chunk_id": 12,
                  "source": "parsed", "status": "active", "created_at": "…"}]}

GET /api/projects/{pid}/images/{img_id}/content
→ 200 image/png（FileResponse；deleted 或磁盘文件缺失 → 404 image_not_found）

POST /api/projects/{pid}/images/{img_id}/replace
（multipart：file=<新图>）
→ 200 {"image": {<列表字段>}, "chapters_untouched": true}   # 正文引用零改动（B4）

DELETE /api/projects/{pid}/images/{img_id}
→ 200 {"image": {<列表字段，status=deleted>}, "chapters_updated": ["<cid>", …]}
```

### 5.3 替换与删除语义

**替换（replace）**：

1. 校验：图片存在且属于本项目（否则 404 `image_not_found`）；`status='deleted'` → 409 `image_deleted`；后缀 ∈ `{.jpg, .jpeg, .png, .gif, .bmp}`（python-docx 可嵌入的位图集合；webp 不支持，415 `unsupported_type`）；文件名净化与大小上限复用 M1 上传规则（`max_upload_bytes`，不新增配置）。
2. 新文件落盘 `data/projects/{pid}/uploads/{img_id}/{safe_name}`（与解析产物目录隔离；重复替换覆盖同目录旧上传文件）。
3. 单事务：首次替换时 `original_stored_path = 旧 stored_path`（已有值则保留——始终指向解析原图）；更新 `stored_path`、`source='user_upload'`、`width/height`（新图实测，读不出置 NULL）。
4. **章节正文零改动**（引用是 id 形 URL）；不重算摘要、不动 `summary_source_hash`（正文未变）。
5. 协程体内推 `image.updated {"image_id", "action": "replaced"}`。
6. 与写作在途的关系：替换不获取项目锁、不查 busy——只动 images 行与磁盘文件，不碰 chapters；写作流水线读图片仅经检索元数据，无竞态破坏（设计决策：图片操作轻量且与正文解耦，加锁反而让「生成中换图」这一自然操作被拒）。

**删除（delete）**：

1. 校验同上（已 deleted → 409 `image_deleted`，幂等拒绝而非静默）。
2. 单同步事务函数内：扫描本项目**全部**章节（不限 status）的 `content_md`，剔除指向该 img_id 的引用——独立成行的 `![…](…/images/<img_id>/content)` 整行删除；行内引用只删引用本身保留其余文本（与 M1 切块规则 4 同口径）；有变化的章节同步更新 `summary_source_hash = sha256(新 content_md)`（B5：摘要文字仍有效，只消除 hash 派生的 `summary_stale` 误报）；`images.status='deleted'`。
3. 不改章节 status、不触发 stale 联动、不触发经验提炼、不重算摘要（B5）。
4. 推 `image.updated {"image_id", "action": "deleted", "chapter_ids": [...]}`。
5. 磁盘文件保留（软删除；`original_stored_path` 与 uploaded 文件都不清理，项目删除时随目录整体清除——与 M1 项目删除语义一致）。
6. **不提供恢复 API**（M3 范围外；数据都在，后续里程碑可加）。

### 5.4 错误码（M3 新增，格式沿用 `{"error":{"code","message"}}`）

| HTTP | code | 场景 |
|------|------|------|
| 404 | `image_not_found` | 图片不存在 / 不属于本项目 / 已删除或磁盘缺失时取 content |
| 409 | `image_deleted` | 对已删除图片 replace / delete |
| 409 | `project_stage_invalid` | replace/delete 在 writing/completed 之外（复用 M2 码） |
| 415 | `unsupported_type` | 替换文件后缀不在位图白名单（复用 M1 码） |
| 422 | `invalid_filename` / `file_too_large`(413) | 复用 M1 上传校验链 |

导出复用：`project_not_found`(404)、`project_stage_invalid`(409)、`chapters_not_confirmed`(409，含空项目「项目暂无章节，无法生成汇总」文案——与 `GET /document` 逐字一致)。

### 5.5 DDL（`005_m3_images.sql`，user_version 4 → 5）

```sql
-- 005_m3_images.sql — M3 图片替换/删除（docs/m3-design.md §5）
ALTER TABLE images ADD COLUMN original_stored_path TEXT;   -- 首次替换时记录解析原图路径
ALTER TABLE images ADD COLUMN status TEXT NOT NULL DEFAULT 'active'
    CHECK (status IN ('active', 'deleted'));
```

- `source='user_upload'` 取值 M1 已预留（CHECK 已含），无需迁移。
- 沿用 M2 验证口径：DDL 在本机 SQLite 文件库逐字执行验证（ALTER 带 CHECK/DEFAULT、既有行默认值、integrity-check）后才交付。

## 6. docx 导出（B1 / B2 / B3）

### 6.1 流水线

> **D46 对齐**：渲染面为 blocks（正文段/公式/附表/附件四来源，`services/document/blocks.py` 纯数据），
> `render_docx` 只认 blocks；python-docx 以**方案模板 docx 为样式底**打开（字体/页边距/页眉页脚/标题表格
> 样式继承模板，内置样式集降为无模板兜底）；宽附表**分节+横向页**、表头重复；附表内容由锁定数据集/
> 计算结果按导出契约回填并过确定性校验。门禁按**方案**阶段（D43）并叠加计算闸与引用版本校验（D41/D44）。

```
GET /api/projects/{pid}/export/docx
  └─ 门禁（同 GET /document）→ asyncio.to_thread(build_docx)
       1. 取全部 confirmed 章节按 order_index 拼接（复用 services/document.assemble_document）
       2. markdown-it-py 解析为 token 流（commonmark + table 规则；不开 html）
       3. 渲染器逐 token 写入 python-docx Document（§6.2 映射表）
       4. 封面 / 页眉 / 目录域 / 页脚页码（§6.3）
       5. 内存 BytesIO → Response（application/vnd.openxmlformats-officedocument.wordprocessingml.document）
```

- 同步端点（转换无模型、秒级）；`Content-Disposition: attachment; filename*=UTF-8''<项目名>.docx`（RFC 5987，中文名安全）。
- 不落地中间文件、不落库、不产生 run 记录（确定性纯函数，无审计需求；被否：异步 run 化——徒增前端一套轮询）。

### 6.2 Markdown 子集映射（token → docx）

| token | docx 渲染 |
|-------|-----------|
| `heading_open` h1–h4 | 内置样式 Heading 1–4（TOC 域依赖内置样式）；h5/h6 → Heading 4（M2 大纲最深 4 级，正文偶发更深时降级） |
| `paragraph` | 正文段落（宋体小四、1.5 倍行距、段后 6pt） |
| `inline` 子 token：`strong` / `em` / `code_inline` / `text` / `softbreak` | bold / italic / 等宽 run；softbreak → 空格 |
| `bullet_list` / `ordered_list` / `list_item` | List Bullet / List Number 样式（嵌套按 level 递增缩进样式 List Bullet 2/3） |
| `table` / `thead` / `tbody` / `tr` / `th` / `td`（GFM） | docx 表格（Table Grid 样式；表头行加粗；列宽均分内容区） |
| `image` | **规范形** `/api/projects/{pid}/images/<img_id>/content` → 查 ImageRepo 取 `stored_path` 嵌入，宽度 clamp 到内容区宽（约 15cm）保持纵横比；`status='deleted'`/行不存在/磁盘缺失 → 占位段落 `[图片缺失: <img_id>]` + warning 日志，**不失败**；非规范形（相对 `images/…` 等）→ 占位 `[图片引用无法解析: <src>]`（M2 提示词已约束规范形，此为兜底） |
| `fence` / `code_block` | 等宽字体段落（Consolas 9pt，浅灰底纹可选不做），保留换行 |
| `blockquote` | 左缩进 1cm 的正文段落 |
| `hr` | 空段落 + 下边框（或空段落，实现从简） |
| 其余（html_inline/html_block 等） | 降级为纯文本 run；不解析 HTML（markdown-it 关闭 html 选项，原始 HTML 按文本输出） |

- 引用展示串 `[来源: …]` 是普通文本，原样保留（D12 溯源在 docx 中仍可读）。
- 被否：完整 CommonMark 全量支持（脚注/定义列表等方案文体不会出现，渲染器复杂度不值）。
- **公式**（**D46 修订，原「资料解析产物不含公式」不再成立**）：计算书经 blocks 的 formula block
  进附件1，LaTeX→MathML→OMML 纯 Python 链（lxml+XSLT，无 pandoc、内网离线装）；单项转换失败降级
  规范文本式并在导出报告留痕。正文 Markdown token 流本身仍不解析行内 LaTeX——公式只来自计算项快照。

### 6.3 封面 / 页眉 / 目录 / 页脚（最小集）

- **封面**：首节——垂直居中三段：项目名（黑体一号加粗）、「技术方案」（黑体二号）、生成日期 `YYYY 年 M 月 D 日`（宋体小四）；封面后分页符。
- **页眉**：项目名（宋体小五灰色，右对齐）；封面节不显示页眉（首页不同页眉或独立节，实现取简：**封面与正文分节**，封面节无页眉页脚）。
- **目录**：正文节前插「目录」标题（非 Heading 样式，不进目录自身）+ Word `TOC \o "1-3" \h \z \u` 域 + 提示行「（在 Word 中右键此处 → 更新域，生成目录）」；域结果缓存为空——python-docx 无法排版页码，**打开时目录为空是预期行为**，更新域后出现（B2 明示取舍；被否：LibreOffice  headless 刷新域——引入外部二进制依赖）。
- **页脚**：`PAGE` 域页码居中（正文节）。
- **字体（D46 后为兜底值）**：有方案模板 docx 时字体/版式一律**继承模板样式底**；下列仅无模板兜底——
  正文宋体小四（12pt）、标题黑体（Heading 1–4 递减 16/14/13/12pt）、西文与数字 Times New Roman（`w:eastAsia` 宋体 + `w:ascii` TNR）；python-docx 需同时设 `run.font.name` 与 `rPr.rFonts` 的 eastAsia，样式级统一设置。

### 6.4 端点明细

```http
GET /api/projects/{pid}/export/docx
→ 200 <binary docx>
# 项目不存在 → 404 project_not_found
# 方案 stage ∉ {writing, completed} → 409 project_stage_invalid（按 documents.stage 判——D43）
# 存在非 confirmed 章 → 409 chapters_not_confirmed（message 列出 title(status)）
# 无章节 → 409 chapters_not_confirmed（message「项目暂无章节，无法生成汇总」）
# 追加闸（D41/D44，calc 端点实现后生效）：
#   被正文引用的计算项未全部 confirmed 且 passed → 409 calc_not_confirmed
#   chapter_refs 存在 ref_version 落后当前 confirmed 版本 → 409 calc_number_mismatch / 引用落后
```

门禁实现直接复用 `api/document.py` 的 `_load`/校验逻辑（抽公共守卫或同型复制，实现切片定）；
阶段判定按**方案**（D43），actor/导出记录带服务端会话身份（D45）。

## 7. 前端设计（B6 / B7 / B8）

### 7.1 依赖与工程

- React 18.3 + react-dom、react-router-dom（HashRouter）、antd 5、react-markdown 9 + remark-gfm 4；dev：TypeScript 5、Vite、vitest + @testing-library/react + jsdom。Node ≥ 20。
- `vite.config.ts`：`server.proxy = {"/api": "http://localhost:8000"}`（SSE 需 `changeOrigin` 与不缓冲——Vite http-proxy 默认流式透传，验证项）；build 输出 `frontend/dist`。
- 生产：`main.py` 在 `frontend/dist` 存在时 `app.mount("/", StaticFiles(directory=…, html=True))`（API 路由先注册，mount 最后；HashRouter 使静态服务无需 SPA fallback）。dist 不存在（纯后端开发/CI）不挂载、不影响既有测试。
- 状态管理：不引 Redux/React Query——每个面板自持数据 hook（fetch + loading/error），workspace 级 `useProjectEvents` 统一订阅 SSE，按事件类型调用各面板暴露的 `refresh()`（或递增 version key 触发重取）。理由：单用户单项目视图、资源数 <10，手写重取比缓存库更可控（B6）。

### 7.2 页面与布局

> **M4 修订**：一个标段（project）可有多个方案（document），各自成文。入口调整为
> `#/projects/:pid` = 标段页（方案列表 + 标段级资料/参数/数据集），
> `#/projects/:pid/documents/:did` = 方案工作台（本文件 §7.2–§7.5 的布局）。
> 计算书、大纲、章节、导出均属方案工作台；标段页只承载共享资源。详见 `requirements.md` §3。

```
#/                ProjectList：标段列表（名称、stage 徽标、方案数、文件数、更新时间）
#/projects/:pid   ProjectHome：标段页（方案列表 / 资料 / 参数 / 数据集）
#/projects/:pid/documents/:did
                  Workspace（方案工作台，§7.2 起）：
  ┌────────────────────────┬──────────────────────────────────────────┐
  │ 左栏（360px，可折叠）     │ 右栏（自适应）                            │
  │ StageBadge + 方案名      │ 文档流：按阶段渲染                          │
  │ 阶段面板（§7.3）         │  - params_pending 前：资料清单 + md 预览    │
  │ 计算书导航（M4 起）       │  - writing/completed：章节卡片列表          │
  │ 章节导航（writing 起）    │  每章：渲染态 ⇄ 编辑态切换；图片点击弹窗      │
  │ ExportBar（全 confirmed） │  顶部：全文渲染预览（document 端点）切换      │
  │ ExperienceDrawer 入口    │                                            │
  └────────────────────────┴──────────────────────────────────────────┘
```

### 7.3 左栏阶段面板（B7：阶段驱动，非自由聊天；D43 下移到方案级、五值含 calc_pending）

> **D43 修订**：阶段轴属于**方案（document）**，五值 `params_pending → calc_pending → outline_pending →
> writing → completed`；**无 `materials` 阶段**——资料（文件/数据集）是标段级资产，其充足性只作资源提示，
> 不进状态机、不做门禁（上传/解析面板挂在标段页 `#/projects/:pid`，方案工作台从 params_pending 起）。
> 下表 stage 一律指 `documents.stage`。

| document.stage | 面板内容 | 主操作 → 后端契约 |
|-------|----------|-------------------|
| （标段页·非阶段） | 上传区（category 三选：项目资料/模板/优秀样例）+ 文件列表（parse_status 徽标、失败原因、reparse/删除）+ 数据集（D38） | `POST /files`（multipart）→ 202；SSE `file.parse.status/progress/completed/failed`（M1 事件，已对齐真实广播名——M4-2）驱动状态；「开始参数抽取」→ `POST /params/extract` |
| params_pending | 参数计数（candidate/confirmed/modified/rejected）、冲突组数、截断提示；「一键全采纳」「确认清单」（0 参数弹 ack_empty 确认；409 params_pending_items 列出未决数）；**确认需总工角色**（D45） | `GET /params`、`POST /params/accept-all`、`POST /params/confirm`；右栏参数表格（§7.4） |
| calc_pending | 计算书导航（已算 n/m、未通过朱红点）、「全部计算」/「仅重算失效项」、逐项签核（**需总工** D45）——详见 calc-design §9.2 | `GET /calc`、`POST /calc/run-all`、`POST /calc/{id}/run`、`POST /calc/{id}/confirm`；出口硬闸=被引用项全 confirmed 且 passed（D41） |
| outline_pending | 「生成大纲」；大纲状态/版本；「确认大纲」 | `POST /outline/generate`、`GET/PUT /outline`、`POST /outline/confirm`（409 outline_conflict 展示冲突章列表） |
| writing | 章节导航（序号 + 标题 + 状态点）；在途 run 提示（connected.project.running）；「全部标为已复核」（stale>0 时，二次确认 → `{"confirm": true}`） | `POST /chapters/{cid}/generate`（含 rewrite_instruction/target_chars 输入）、`POST /chapters/recheck-all` |
| completed | 导出按钮（主操作）+ 「继续编辑」提示（改参数/重算/重生成会回落对应阶段——计算项 stale 退 calc_pending，章节 stale 退 writing，D43/D41） | `GET /export/docx`（**取 fetch+blob**，409 时解析 JSON message；门禁叠加计算闸与引用版本，见 §6.1/§6.4） |

- busy 语义提示（M2 §19 #4 落地）：409 `project_busy/chapter_busy/params_busy/outline_busy` → antd message 展示后端 message；解析排队（M1 语义）在文件列表以「排队中」徽标呈现，写作拒绝以 toast 呈现——差异文案化。
- 参数变更入口在 calc_pending 之后的阶段仍可用（右栏参数视图可切回），PATCH 触发 stale 时对应计算项与引用章节卡片出现 stale 横幅（reasons：参数名 旧值→新值，或 `calc` 维度）+「重算」「重写」「已复核」按钮。

### 7.4 右栏视图

- **参数表格**（params_pending 起可切回查看）：AntD Table，按后端排序（同名相邻）；冲突组行高亮 + 组标签；行内编辑 value/unit/note（PATCH）、状态操作（采纳/拒绝/反悔）；citations 展示为可点击串（点击 → 资料 md 预览定位，尽力：打开对应文件 markdown 视图，不做行级锚点——M3 从简）；「新增参数」表单（POST → modified/user）。
- **大纲视图**：渲染态（react-markdown）⇄ 编辑态（textarea）；编辑保存 → `PUT /outline`（status 回 draft 提示「需重新确认」）；确认后展示解析出的章节数/保留/删除。
- **章节卡片**（writing/completed 主流视图）：
  - 头部：`{order_index}. {title}` + 状态徽标（pending/writing/awaiting_confirm/confirmed/stale/failed）+ 字数 + truncated/summary_stale 警示图标；
  - 正文：渲染态 ⇄ 编辑态（textarea，保存即本地草稿，确认时随 `confirm.content_md` 提交——**编辑不单独落库**，M2 无章节 PATCH 端点，编辑经 confirm 提交是既有契约）；
  - writing 态：SSE delta 累积的流式 Markdown 渲染（渲染态实时重渲；编辑态禁用）；
  - awaiting_confirm：评审 issues 折叠面板（severity 着色、quote/suggestion）；操作「通过」（confirm content_md=null）/「意见重写」（输入框 → generate.rewrite_instruction）/「编辑后确认」（编辑态修改 → confirm.content_md）；
  - failed：error_code/message + 「重试」（generate）；
  - stale：reasons 横幅 + 「重写」（generate）/「已复核」（recheck）；
  - confirmed：默认折叠正文只留摘要（summary），可展开；「编辑」进入编辑态 → 编辑后确认（M2 confirmed 再确认语义）；「重写」不展示（后端 409 chapter_confirmed，UI 先行隐藏）。
  - 图片：渲染态自定义 `img` 组件——点击打开 ImageReplaceModal（当前图预览 + 「上传替换」Upload → POST replace /「保留」关闭 /「删除」二次确认 → DELETE）；操作成功后重取该章详情与图片列表。
- **全文预览**：顶部切换「全文」→ `GET /document` 渲染（409 时展示未确认章清单）；导出按钮旁置。
- **经验抽屉**：`GET /projects/{pid}/experiences` + `GET /experiences?scope=global` 两个 tab，只读列表（category/source/adopt_count 徽标）。

### 7.5 SSE 消费（B8）

- `useProjectEvents(pid)`：`new EventSource(`/api/projects/${pid}/events`)`；浏览器原生自动重连；`connected` 到达 → 重取 project（stage/running/counts）+ 当前阶段主资源（files/params/outline/chapters）——重连间隙丢失的事件由快照重取兜底（后端 at-most-once 无回放，M1 裁决 2 不变）。
- 事件分发表（workspace 级注册，面板提供 refresh）：

| 事件 | 前端动作 |
|------|----------|
| `connected` | 全量快照重取（project + 当前阶段资源）；断线由本地 `sse.error` 复位 connected 态（M4-2） |
| `project.stage` | 重取 project；阶段面板切换 |
| `file.parse.status` / `file.parse.progress` / `file.parse.completed` / `file.parse.failed` | 文件列表重取（真实广播名，M4-2 已清除 `file.created/deleted` 死订阅） |
| `params.extract.started` / `params.extract.completed` / `params.extract.failed` / `params.updated` | 参数面板重取；extract 收尾事件必清 running 态（completed 时提示冲突组/截断） |
| `outline.started` / `outline.completed` / `outline.failed` / `outline.confirmed` | 大纲/章节列表重取；completed/failed 清 running（**无 `outline.updated`——M4-2 修正的历史错名**） |
| `chapter.started` | 该章状态置 writing、清空 delta 缓冲 |
| `chapter.delta` | 按 chapter_id 累积缓冲（不重取 REST） |
| `chapter.review` | 该章 issues 计数提示（详情重取可延迟到 awaiting_confirm） |
| `chapter.awaiting_confirm` / `chapter.failed` | 重取该章详情（正文以落库为准，丢弃 delta 缓冲） |
| `chapter.confirmed` / `chapter.rechecked` | 章节列表重取；全部 confirmed 时提示导出可用 |
| `chapter.stale` | 该章卡片插入 reasons 横幅（列表重取） |
| `image.updated`（**待实现，M4-2 契约门先行清除的死订阅即此名**） | 图片列表 + 受影响章节详情重取；后端图片切片落地时同步登记 `event_names.EMITTED_EVENTS`、client.ts 订阅与 useWorkspace 分发（D47） |
| `experience.distilled` | 经验抽屉若打开则重取；否则仅计数提示 |
| `heartbeat` | 忽略（保活） |

- 本表与后端广播**逐名对账**：唯一事实源 `src/solution_writer/event_names.py`，
  `tests/test_sse_contract.py` 断言「client.ts 订阅 == EMITTED ∪ {connected}、mock 广播 ⊆ EMITTED、
  分发表 case ⊆ 已知事件」，每片合并前置（D47，M4-2 已落地）。
- delta 丢失容忍：重连后 writing 章显示「生成中…」占位，等待后续 delta 或收尾事件重取（不轮询；M2 收尾必达——失败也会推 failed）。

## 8. 配置项

**按 D46 修订**：导出改为「模板 docx 为样式底」后，字体/版式不再是内置常量，而是来自绑定的模板文件——模板的来源（内置默认模板 vs 上传/绑定入口）在导出切片（§11-2）实现时定，届时可能新增模板路径配置或绑定表字段（附表清单契约同批锁定）。图片上传复用 `max_upload_bytes`；无新模型 purpose。除此之外沿用 M1/M2 全部既有配置。

前端构建期常量：API 基址 = 同源 `/api`（dev 由 Vite 代理，生产同源挂载），无运行时环境变量。

## 9. 测试策略（B9）

**后端（pytest，沿用 make_app/TestClient/真 SQLite 临时库模式）**：

- 图片端点：列表形状（含 status）；content 按 stored_path 返回与 content-type；404（不存在/跨项目/deleted/磁盘缺失）；
- replace：id 不变、stored_path 指向 uploads、original_stored_path 首次记录且二次替换不覆盖、source 翻转、白名单后缀 415、大小 413、stage 门禁矩阵、deleted 409、`image.updated` 事件、**正文与 summary hash 零改动**；
- delete：独立行整行剔除 / 行内引用剔除保留其余文本 / 多章命中 / 未引用章不动、`summary_source_hash` 同步为新 hash（summary 文本不变）、status 不动、无经验提炼 run、事件载荷 chapter_ids、幂等 409；
- 转换器（纯函数）：h1–h4 → Heading 样式、h5 降级、inline bold/italic/code、列表嵌套、GFM 表格、图片规范形嵌入（word/media 计数与宽度 clamp）、deleted/缺失/非规范形占位、fence 等宽、blockquote 缩进、HTML 降级文本；
- 导出集成：全 confirmed 项目 → 200 docx（zipfile 解包断言 document.xml 含标题文本/表格/`word/media/` 图片、header/footer XML 存在、TOC 域 instrText）；门禁矩阵与 document 逐字一致（含空项目文案）；Content-Disposition 中文名；
- 静态挂载：dist 存在时 `/` 返回 index.html、API 路由不被遮蔽；dist 不存在时行为不变（既有测试零回归）。

**前端（Vitest + Testing Library + jsdom，fetch/EventSource mock）**：

- sse hook：connected 触发快照重取、delta 累积与收尾丢弃、重连（onerror 后再次 connected）重取；
- 阶段面板：各 stage 渲染对应操作、409 错误体 message 展示、busy 提示；
- 章节卡片：六态渲染与按钮可见性（confirmed 无重写、stale 横幅、failed 重试）、编辑态保存 → confirm.content_md 载荷、意见重写 → generate.rewrite_instruction 载荷；
- 参数表格：冲突组高亮、行内 PATCH 载荷、ack_empty 弹窗分支；
- 图片弹窗：replace/delete/保留三分支请求与成功重取。

**端到端（手工验收清单，真实 MinerU + DashScope key）**：见 §10。不做前端 E2E 自动化（B9 非目标）。

**SSE 契约门（D47，M4-2 已并入）**：`tests/test_sse_contract.py` 以 `src/solution_writer/event_names.py` 为单一事实源，对账后端 publish / client.ts 订阅 / mock.ts 广播 / useWorkspace 分发。本文件各切片新增或改名事件（如 `image.updated`）必须先登记 EMITTED_EVENTS 并使该门全绿，作为合并前提。

## 10. 验收标准映射（对照 roadmap M3）

| roadmap M3 验收 | 支撑 | 手工验收步骤 |
|-----------------|------|--------------|
| 端到端产出含图片的 .docx | §5/§6/§7 全链 + calc 闸（D41/D43） | 上传含图 PDF → 解析 → 抽取/确认参数 → 计算书 run-all + 逐项签核（calc_pending→outline_pending 硬闸）→ 大纲确认 → 逐章生成（正文含规范形图片引用与 {{calc:key}} 占位符，D44）→ 逐章确认 → 导出 → Word 打开：封面/页眉/目录域/图片位置正确、更新域后目录出现、calc 数值与签核计算书一致 |
| 图片替换全流程 | §5.3 + ImageReplaceModal | 渲染态点击图片 → 上传新图 → 页面与导出均为新图；删除 → 正文引用消失、导出无该图；保留 → 无变化 |
| 章节确认全流程 | §7.4 卡片 | 通过 / 意见重写（重写稿体现意见）/ 直接编辑后确认（摘要重算、经验提炼触发）；stale 章复核与重写 |
| 右栏编辑全流程 | 编辑态 ⇄ 渲染态 | 大纲编辑 → 再确认；章节编辑 → 确认；全文预览 |
| SSE 流式渲染 | §7.5 | 生成中右栏实时出字；断网重连后状态自愈（connected 重取） |

## 11. 实现切片（B10，纵向，每片一分支一 PR）

**进度对齐（M4-0/M4-2 已并入 main）**：切片 3/4/5 的前端骨架已随 M4-0 基线冻结进 main（Workspace 两栏、FilesPanel、ParamsPanel、OutlinePanel、ChaptersPanel、ImageReplaceModal、ExportBar 均有实现，mock 驱动）；SSE 契约门（`event_names.py` + `test_sse_contract.py`，D47）已随 M4-2 并入。剩余未做：**切片 1（图片后端）与切片 2（docx 导出后端）完全未实现**（无 `api/images.py`、`api/export.py`、`services/images.py`、`services/export.py`），迁移编号从 **005** 起（003/004 已被 calc 占用）；前端已订阅 `image.updated` 但后端无广播，正好由切片 1 补位并通过契约门。

1. **图片端点补位 + 替换/删除后端**：`005_m3_images.sql` + ImageRepo 增量 + `services/images.py` + `api/images.py` + `image.updated` SSE（须在 `event_names.EMITTED_EVENTS` 登记，契约门 `test_sse_contract.py` 全绿为合并前提）+ 全部后端测试（§9 图片部分）。验收：curl 全链可验证（上传替换后 content 返回新图；删除后正文引用剔除）。
2. **docx 导出后端**：`services/export.py`（按 D46：blocks 渲染面 + 模板 docx 样式底 + 封面/页眉/TOC 域 + LaTeX→MathML→OMML 公式链与文本兜底）+ `api/export.py` + pyproject 增 `python-docx`、`markdown-it-py` + 转换器/导出测试。闸口按 D43/D41：方案 stage=completed 且 calc 全部签核方可导出。验收：对已 confirmed 方案 curl 导出，Word 打开含图含封面。
3. **前端脚手架 + 项目列表**（已并入 main，M4-0 基线）：Vite/TS/AntD 工程 + api client + sse hook + ProjectList（创建/重命名/删除）+ 静态挂载 + Vitest 基建。验收：`npm run dev` 走通项目 CRUD；`npm run build` 后单进程访问。
4. **工作台骨架 + 资料/参数面板**（前端已并入 main，M4-0；接真后端待切片 1 及参数层迁移）：Workspace 两栏 + StageBadge + FilesPanel（上传/解析状态/reparse/删除）+ ParamsPanel/参数表格（编辑/采纳/拒绝/冲突组/ack_empty/confirm）。验收：真实解析 + 抽取跑通参数确认（方案 stage 到 outline_pending）。
5. **大纲 + 逐章写作面板**（前端已并入 main，M4-0；calc 环节接真见 calc 切片）：OutlinePanel（生成/编辑/确认/冲突展示）+ ChaptersPanel/ChapterCard 六态 + 流式渲染 + issues + 意见重写 + 编辑确认 + stale/recheck/recheck-all + 经验抽屉。验收：真实模型逐章生成到 completed。
6. **图片替换 UI + 导出 + 端到端验收**（前端组件已并入 main，M4-0；本片补后端联调）：ImageReplaceModal + 全文预览 + ExportBar（fetch+blob 下载与错误展示，四段式与 calc 闸展示属剩余 UI P0）+ §10 手工清单全过 + roadmap/decisions 收尾。验收：roadmap M3 两条验收全绿。

依赖：1 ← 2（导出嵌图依赖 content/stored_path 语义稳定，但技术上可并行——仍按序减小冲突）；3 ← 4 ← 5 ← 6；1/2 与 3 无代码交集可并行评审。

## 12. 开放问题

| # | 问题 | 当前处理 | 待定时间 |
|---|------|----------|----------|
| 1 | TOC 域打开时为空（需用户在 Word 更新域） | **已裁决（D46/B2）**：采用 Word TOC 域 + 文档内提示行，静态假目录与 LibreOffice 刷新均维持否决 | 已关闭 |
| 2 | 模型偶发输出非规范形图片引用（相对 `images/…`） | 导出与前端均占位降级 + 日志；M2 提示词已约束规范形，实测频率高再议服务端归一 | 切片 6 验收时看实测 |
| 3 | 图片删除对 confirmed 章的「编辑」语义（是否该触发经验提炼） | B5 裁决不触发（图片操作非写作偏好）；若后续认为删图是偏好信号再议 | M3 后 |
| 4 | citations 点击定位到资料 md 的行级锚点 | M3 只打开文件 md 预览，不做行级定位 | 后续增强 |
| 5 | 前端 E2E 自动化（Playwright） | M3 手工清单；交互稳定后补 | M3 后 |
| 6 | 优秀样例导入的提炼触发（M2 §12.1 留给 M3 的「样例导入」交互） | M3 仅保留上传通道（category=exemplar），**不做自动提炼触发**（左栏无此入口；属经验库增强，避免 M3 范围膨胀）——**仍开放**，D36–D47 未裁决此项 | 经验库增强轮次 |
| 7 | 全局经验人工清理（M2 §19 #5） | 继续挂起（只读抽屉） | M3 后 |