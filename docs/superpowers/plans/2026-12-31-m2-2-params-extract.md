# M2 切片 2：参数抽取（ranked）+ locate_chunk + params API 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 实现 M2 参数抽取闭环（m2-design.md §18 切片 2）：模型工厂与 FakeModel、检索双通道工具（search_ranked 包装 + locate_chunk 契约）、抽取编排（run 受理 → 工具轮次 → 严格 JSON → 白名单校验 → 归一/合并/截断/抑制 → 入库 → stage 迁移 → SSE）、params 六端点。

**架构：** 模型经 `AppContext.model_factory` 注入（FakeModel 测试替身模拟 ChatResponse 脚本——真实 Toolkit 跑工具轮次，仅模型是假的）；抽取编排 `services/params.py`（run 审计 + ReAct 调用 + 服务端后处理）；`services/retrieval_tools.py` 装配 ranked 工具与 `locate_chunk`；`api/params.py` 六端点接 ensure_stage 门禁与 stage 迁移。

**技术栈：** agentscope 2.0.13（Agent/Toolkit/FunctionTool/ChatResponse，形状已实测）/ SQLite / pytest

**规格：** docs/m2-design.md §9（参数清单逐字）、§13.1（抽取提示词逐字）、§14（装配）、§5（状态机/并发）、§6.3（params 端点）、§7（SSE 事件）。执行者两份都读。

**前置事实（已实测 API 形状）：**
- `model(messages: list[Msg], tools: list[dict] | None, **kw) -> ChatResponse`（async `__call__`）
- `ChatResponse(content=[TextBlock|ToolCallBlock…], is_last, id)`；`ToolCallBlock(id/type/name/input)` pydantic
- `Agent(name, system_prompt, model, toolkit=None, …)`；`await agent.reply(inputs) -> Msg`（ReAct 循环：模型↔工具）
- `Toolkit()` + `await tk.add_tool(FunctionTool(func, name?, description?, input_schema?))`；注册名默认函数名
- `ToolCallBlock`/`TextBlock` 均为 pydantic（**data 构造**）
- 切片 1 已有：ParamsRepo 全方法、ensure_stage、RunsRepo、domain.models

**前置事实（网络）：** github.com:443 与代理 7890 间歇不可达；本地分支 stacked（m2-2 基于 m2-1），推送批量待网络窗口。api.github.com 间歇可达（必要时走 `.api_push.py` 模式）。

## 全局约束

- 抽取提示词逐字（§13.1）；归一规则逐字（§9.2：去首尾空白、合并连续空白、全角数字字母与括号转半角；value 保留原文）。
- 分组键 `(canonical_name, unit)`；同 `(键, value)` 合并 `occurrences += 1`（引用合并且 ≤5）；同名不同值全留为冲突组不占截断额度；非冲突项按 `occurrences` 降序、首次出现顺序保留前 60 条（`SOLUTION_WRITER_PARAM_CANDIDATE_LIMIT`），超出不落库记 truncated（§9.3）。
- 引用白名单（§9.2）：run 内工具实际返回过的 citation 集合，模型引用不在白名单 → 丢弃该引用 + `note` 追加 `citation_unverified`；`citations_json` ≤5 条去重。
- 确认前置（§9.4）：无 candidate 残留（409 `params_pending_items`）；0 参数须 `ack_empty`（409 `params_empty`）；rejected 抑制同名同值；注入只取 confirmed/modified。
- stage 门禁（§6.2）：extract 允许 materials/params_pending；confirm 允许 params_pending；成功迁移 materials→params_pending（推 `project.stage` SSE）。
- 重抽取（§6.3）：先删全部 candidate，新候选与既有 `(规范名,单位,值)`（含 rejected 抑制）相同则跳过。
- SSE（§7）：params.extract.started/progress/completed/failed、params.updated、project.stage。
- `writing_runs` 审计（§5.5）：extract run kind=params_extract；失败 → failed(model_error)。
- DashScope key 缺失 → 503 `model_unavailable`（§15）。
- 提交信息中文 conventional commits，带（M2-2）。

## 关键设计裁决（规格未定死处的实现决定）

1. **FakeModel = ChatModelBase 最小子类**：`__call__(messages, tools, **kw)` 按脚本弹 ChatResponse（ToolCallBlock 触发真 Toolkit 执行 search_ranked → 结果回传 → 下一脚本项）。脚本耗尽重复末项。放 `tests/fakes_model.py`（生产 agents/models.py 只放工厂）。
2. **模型调用经 Agent.reply（ReAct）**：ranked 模式装配 `Toolkit + FunctionTool(search_ranked)`（闭包绑 ctx.db + pid）；编排层 `await agent.reply(UserMsg(...))`，从回复 Msg 提取 JSON（`get_text_content` + json 容错解析）。不走 ChatModelBase 直调（保留 AgentScope 工具循环）。
3. **抽取编排时序**：`POST params/extract` → ensure_stage → `params_busy` 预检（find_running）→ RunsRepo.create → 202 即返 → BackgroundTask(parse_file 模式：await 编排) → SSE started → Agent 轮次 → JSON 解析失败 → failed(model_error) → 归一/合并/截断/抑制 → bulk 入库（含 note 白名单标记）→ mark_finished(succeeded) → SSE completed → stage 迁移 materials→params_pending（首次抽取成功时）→ SSE project.stage。
4. **白名单实现**：编排层维护 `whitelist: set[str]`——search_ranked FunctionTool 执行时把每个 hit 的 `citation` 串并入；模型 JSON 输出的 citations 逐条比对。
5. **JSON 提取容错**：模型文本可能包 ```json 围栏——用 `json.loads` + 围栏剥离 + 失败 → failed(model_error)（§11.5 同款语义）。
6. **抽取过程中 params.updated/progress 事件**：切片 2 只发 started/completed/failed（progress 的 candidate_count 轮次粒度留给实现时若 FakeModel 场景自然产出再补——§7 允许）。

## 审查重点（Review Focus）

1. **白名单外引用丢弃且参数保留**（`note=citation_unverified`）——模型幻觉引用不进 citation_json（任务 4 测试）。
2. **rejected 抑制跨 run 生效**：上一 run 标 rejected 的同名同值候选，新 run 不再入库（任务 3 测试）。
3. **截断 60 上限**：65 条候选（非冲突）→ 落库 60、`truncated=5`、冲突组不占额度（任务 3 测试，用 LIMIT 覆写配置注入 5 条小样本等价验证）。
4. **params_busy 幂等**：在途 run 时二次 extract → 409 不新建 run（任务 5 测试）。
5. **抽取失败不迁移 stage**：模型异常 → run failed(model_error) + SSE failed、stage 保持 materials（任务 4 测试）。

---

### 任务 1：模型工厂 + FakeModel

**文件：**
- 创建：`src/solution_writer/agents/__init__.py`（空）、`src/solution_writer/agents/models.py`
- 创建：`tests/fakes_model.py`
- 修改：`src/solution_writer/app_context.py`（AppContext 加 `model_factory` 字段）
- 修改：`src/solution_writer/main.py`（组装根赋值 `model_factory or build_model`）
- 修改：`src/solution_writer/config.py`（加 §15 M2 配置：model/model_strong/param_retrieval/param_candidate_limit/temperature_writing/temperature_review/temperature_outline/heartbeat 已有）
- 测试：`tests/test_agents_models.py`

- [ ] **步骤 1：编写失败测试**

```python
"""模型工厂测试（docs/m2-design.md §14；FakeModel 见 tests/fakes_model.py）。"""
from solution_writer.agents.models import build_model


def test_build_model_returns_model_with_purpose_config():
    # 生产工厂在无 key 时返回 DashScopeChatModel（不实际调用网络）
    from solution_writer.config import Settings
    model = build_model(Settings(mineru_api_token=""), "writing")
    assert model is not None


def test_fake_model_script_rounds():
    # FakeModel 按脚本弹 ChatResponse；耗尽重复末项
    import asyncio
    from agentscope.message import TextBlock
    from agentscope.model._model_response import ChatResponse
    from tests.fakes_model import FakeModel

    r1 = ChatResponse(content=[TextBlock(type="text", text='{"params": []}')], is_last=True)
    model = FakeModel(script=[r1])
    resp = asyncio.run(model([], tools=None))
    assert resp is r1
    resp2 = asyncio.run(model([], tools=None))
    assert resp2 is r1                                      # 耗尽重复末项
```

- [ ] **步骤 2：RED**（`agents` 包不存在）

- [ ] **步骤 3：实现**

`agents/models.py`：`build_model(settings, purpose: str) -> ChatModelBase`——purpose → (model 名, 温度) 映射（writing→settings.temperature_writing & settings.model；review/summary/outline/extract/distill→temperature_review 等，§13 头部；outline→temperature_outline）；`DashScopeCredential(api_key=settings.dashscope_api_key)` + `DashScopeChatModel(credential=…, model=…, stream=…)`。key 缺失不在此抛（端点层 503 model_unavailable 判定）。

`tests/fakes_model.py`：`FakeModel(script: list[ChatResponse])`——`async def __call__(self, messages, tools=None, **kw)` 弹脚本（`pop(0)`，耗尽返回末项）；记录 `calls: list[dict]`（messages/tools 快照，供断言）。

`app_context.py`：AppContext 加 `model_factory: Callable[[], ChatModelBase]`；main 组装 `model_factory=model_factory or (lambda: build_model(settings, "writing"))`。

- [ ] **步骤 4：GREEN** `uv run pytest tests/test_agents_models.py tests/test_repositories_m2.py -q` → 全绿

- [ ] **步骤 5：Commit** `feat: 模型工厂与 FakeModel 测试替身（M2-2）`

---

### 任务 2：retrieval_tools（search_ranked 包装 + locate_chunk）

**文件：**
- 创建：`src/solution_writer/services/retrieval_tools.py`
- 测试：`tests/test_retrieval_tools.py`

- [ ] **步骤 1：编写失败测试**

场景：入库已知 chunks（`ChunkRepo.bulk_insert`：full.md 内容含「工期 90 天」块 char_start/char_end 已知 + 图片块）→

```python
def test_locate_chunk_line_in_chunk(db, pid, fid): ...
    # 构造 md 文件落盘 + chunk(char_start=0, char_end=全文长) → locate_chunk("f1/parsed/full.md", 1)
    # → 返回 dict 含 citation（"[来源: 项目资料/需求书.pdf > <heading> > #0]"）、chunk_index=0
def test_locate_chunk_line_not_in_any_chunk(db, pid, fid): ...
    # 行号超出 → {"error": "line_not_in_chunk"}
def test_search_ranked_returns_hits_with_citation(db, pid, fid): ...
    # wrap_search_ranked(ctx, pid) 返回可调用 → query 命中 → hits 含 citation/heading_path/score
```

- [ ] **步骤 2：RED**

- [ ] **步骤 3：实现 `retrieval_tools.py`**

```python
def locate_chunk(ctx: AppContext, pid: str, file: str, line: int) -> dict:
    """§9.1 契约：file 相对 workdir（<fid>/parsed/full.md）；行号 → 偏移 → chunks 反查。"""
    # 读 data_dir/projects/{pid}/files/{file} → 按 splitlines(keepends) 累计行偏移
    # → ChunkRepo 反查 char_start <= off < char_end 的块（新增 ChunkRepo.find_by_offset(pid, fid?, off)——
    #    SELECT ... WHERE project_id=? AND char_start<=? ORDER BY char_start DESC LIMIT 1 再校验 char_end）
    # → citation 经 services/citation 构造（需 source_file 的 category/original_filename——join source_files）
def wrap_search_ranked(ctx: AppContext, project_id: str):
    """返回 async (query, category=None, top_k=5) -> dict（search_project 薄包装，
    并把 hit['citation'] 并入 ctx 外部传入的 whitelist set——见编排任务）"""
```

实现注意：`locate_chunk` 的行偏移按「第 line 行首字符」= 前行 bytes 累计（`text.splitlines(keepends=True)` 前 line-1 行 len 和）；查询用 `ChunkRepo.find_by_offset(pid, off)`（project 级反查，file 经 chunks 的 source_file 归属校验——块文本所在文件由调用方保证 file 参数与 pid 匹配即可）。

- [ ] **步骤 4：GREEN**

- [ ] **步骤 5：Commit** `feat: 检索双通道工具——search_ranked 包装与 locate_chunk 契约（M2-2）`

---

### 任务 3：归一/合并/截断/抑制 纯函数

**文件：**
- 修改：`src/solution_writer/services/params.py`（创建；编排在任务 4）
- 测试：`tests/test_params_service.py`

- [ ] **步骤 1：编写失败测试**

```python
def test_normalize_name():            # 全角转半角、连续空白合并、去首尾
def test_merge_group_and_conflicts(): # 同(键,值)合并 occurrences+=1 引用合并 ≤5；
                                      # 同(键)不同值 → 冲突组集合派生 COUNT(DISTINCT value)>1
def test_truncate_non_conflict_60():  # 非 conflict 项 occurrences 降序+首次出现序保留 60；
                                      # conflict 项不占额度全保留；truncated 记丢弃数
def test_suppressed_filter():         # 与 rejected (键,值) 相同的候选剔除
```

- [ ] **步骤 2：RED**

- [ ] **步骤 3：实现纯函数**（`services/params.py`，无 IO 全部可单测）：

```python
def normalize_name(name: str) -> str
def merge_candidates(raw_items: list[dict]) -> tuple[list[dict], set[str]]:
    """输入模型 JSON 解析后的 params（name 已归一）→ 合并分组 → (候选列表, 冲突键集)。
    候选 dict 键：canonical_name/unit/value/kind/occurrences/citations(list)/note/first_seq。"""
def truncate_candidates(cands: list[dict], conflict_keys: set[str], limit: int = 60) -> tuple[list[dict], int]:
def filter_suppressed(cands: list[dict], rejected_keys: set[tuple]) -> list[dict]:
    # (canonical_name, unit, value) 命中 rejected 集即剔除
```

- [ ] **步骤 4：GREEN**

- [ ] **步骤 5：Commit** `feat: 参数归一/合并/截断/抑制纯函数（M2-2）`

---

### 任务 4：抽取编排（run + Agent 轮次 + 白名单 + 入库 + SSE + stage 迁移）

**文件：**
- 修改：`src/solution_writer/services/params.py`（追加 `run_params_extract` 编排）
- 测试：`tests/test_params_extract.py`

- [ ] **步骤 1：编写失败测试（核心验收）**

场景（FakeModel 脚本 + 真 Toolkit/真库）：
```python
def test_extract_happy_path_full_sequence(make_app): ...
    # 入库 1 份资料（真 md 落盘 + chunks：含「工期 90 天」与表格块）
    # FakeModel 脚本：①ToolCallBlock(name="search_ranked", input={"query": "工期", "top_k": 3})
    #                ②TextBlock(JSON: 工期 90 天 带 citation 白名单串 + 1 条幻觉引用)
    # → POST /params/extract 202（真 HTTP，run_id）
    # → 轮询 GET /params 至 counts.candidate==1（或 run succeeded）
    # 断言：run succeeded；candidate 1 条（幻觉引用被丢弃 → note 含 citation_unverified）；
    #       citations_json 只含白名单串；stage == params_pending；
    #       SSE 序列（订阅收集）：params.extract.started → params.extract.completed → project.stage
def test_extract_model_error_keeps_stage(make_app): ...
    # FakeModel 脚本：TextBlock("不是 JSON")→ 解析失败 → run failed(model_error)、stage 保持 materials、
    # SSE params.extract.failed(retryable=true)（审查重点 5）
def test_extract_busy_409(make_app): ...
    # 在途 run（直接 RunsRepo.create running）→ POST extract → 409 params_busy（审查重点 4）
```

- [ ] **步骤 2：RED**

- [ ] **步骤 3：实现编排**（`services/params.py` 追加）：

```python
async def run_params_extract(ctx: AppContext, pid: str, run_id: str) -> None:
    """抽取编排协程（BackgroundTask 入口；§9/§13.1）。"""
    # 1) SSE started；组装 Toolkit（search_ranked FunctionTool——whitelist set 闭包绑定）
    # 2) model = ctx.model_factory()（purpose="extract"）；Agent(system_prompt=§13.1 逐字, model, toolkit)
    # 3) reply(UserMsg("开始抽取")) → Msg.get_text_content() → 剥围栏 json.loads
    #    失败 → ParamsJSONError → record run failed(model_error, retryable=True) + SSE failed
    # 4) 后处理纯函数链：normalize → merge → filter_suppressed(ParamsRepo.find_suppressed_keys)
    #    → truncate(settings.param_candidate_limit) → ParamsRepo.bulk_insert_candidates
    #    （note 追加 citation_unverified 于白名单外引用；citations_json 截 5 条）
    # 5) mark_finished(succeeded, meta_json=item_count/truncated/conflict_group_count)
    #    → SSE completed → 阶段迁移 materials→params_pending（ProjectsRepo.set_stage）→ SSE project.stage
```

`api/params.py::extract` 端点：ensure_stage({"materials","params_pending"}) → find_running 预检 409 params_busy → RunsRepo.create → 202 {"run_id", kind, status} → BackgroundTask(run_params_extract, ctx, pid, run_id)。key 缺失（settings.dashscope_api_key 空）→ 503 model_unavailable（在 create run 之前判）。

- [ ] **步骤 4：GREEN**

- [ ] **步骤 5：Commit** `feat: 参数抽取编排——run/白名单/归一合并截断/stage 迁移/SSE（M2-2）`

---

### 任务 5：params API 六端点（GET/POST/PATCH/accept-all/confirm）

**文件：**
- 创建：`src/solution_writer/api/params.py`
- 修改：`src/solution_writer/main.py`（注册路由）
- 测试：`tests/test_params_api.py`（追加端点级测试）

- [ ] **步骤 1：编写失败测试**

```python
def test_get_params_shape(make_app): ...        # counts/conflict_group 派生（COUNT DISTINCT value>1）/truncated（runs meta 或 0）/items 排序
def test_post_user_param_modified_source_user(make_app): ...
def test_patch_value_triggers_modified_original_value_kept(make_app): ...
def test_accept_all_candidates_to_confirmed(make_app): ...
def test_confirm_no_candidates_moves_stage(make_app): ...        # materials→params_pending 例外：confirm 允许 params_pending（§6.2）
def test_confirm_with_candidates_409(make_app): ...              # params_pending_items
def test_confirm_empty_requires_ack(make_app): ...               # params_empty
```

- [ ] **步骤 2：RED**

- [ ] **步骤 3：实现**（端点全部 ensure_stage 门禁（§6.2 允许 stage 列）+ ParamsRepo/service 调用；confirm 成功 → set_stage(outline_pending) + SSE project.stage；POST 新增固定 modified/source=user/citations=[]）

- [ ] **步骤 4：GREEN + 全量回归**

- [ ] **步骤 5：Commit** `feat: params API 六端点——门禁/确认/accept-all/联动前置（M2-2）`

---

### 任务 6：收尾（全量回归 + lint）

- [ ] **步骤 1**：`uv run pytest -q && uv run ruff check src tests scripts` 全绿
- [ ] **步骤 2**：Commit（如有）

---

## 自检记录

- **规格覆盖度**：§9.1 ranked 装配（任务 2）+ locate_chunk 契约（任务 2）；§9.2 输出契约与白名单（任务 3/4）；§9.3 归一合并截断冲突（任务 3）；§9.4 确认与抑制（任务 3/5）；§6.3 六端点（任务 5）；§5.5 run 审计与 busy（任务 4/5）；§7 SSE（任务 4/5）；§13.1 提示词（任务 4 逐字）；§14 工厂与装配（任务 1/4）；§15 配置（任务 1）。§9.6 A/B 评测=切片 8。agentic 真实多工具轮次=FakeModel 脚本可控（任务 4）。✓
- **类型一致性**：`FakeModel(script)`（任务 1 定义，任务 4 消费）；`wrap_search_ranked(ctx, pid)` + `locate_chunk(ctx, pid, file, line)`（任务 2 定义，任务 4 装配）；`normalize_name/merge_candidates/truncate_candidates/filter_suppressed`（任务 3 定义，任务 4 消费）；`run_params_extract(ctx, pid, run_id)`（任务 4 定义，端点 BackgroundTask 消费）；`ensure_stage`（切片 1 定义，任务 5 消费）。✓
- **审查重点**：五条钉在任务 4（白名单/rejected 抑制/busy/失败不迁移）与任务 3（截断 60/冲突不占额度）。✓
- **比例**：§9 为大节，计划以契约与测试为主。✓
