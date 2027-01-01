# M2 切片 8：参数抽取 A/B 评测可运行骨架（eval_params.py）

> 依据：docs/m2-design.md §9.6（A/B 评测）、§9.1（双通道配置）、§18.8
> （2027-01-01 裁决：真实 A/B 跑数与达标线回填暂缓，标注就绪后另行执行）。
> 分支：`yanheng799/m2-8-eval-skeleton`（自 main d59e7bd，PR #29 合并后）。

## 裁决与口径（设计缺口补位 / 解释，PR 说明需标注）

1. **param_retrieval 消费补位**（§9.1 设计缺口）：配置项自切片 1 存在但抽取编排
   从未消费（恒走 ranked）。本切片在 `run_params_extract` 按配置装配工具集：
   ranked = search_ranked（现状）；agentic = build_project_toolkit（Grep/Read/Glob）
   + locate_chunk；both = 全部。未知值 → run failed(internal_error, 不可重试)。
   不补位则脚本 `--mode agentic` 名不副实（A/B 对照失真）。
2. **locate_chunk 引用入白名单**：agentic 通道产出的 citation 与 ranked 同构
   （§9.1/D12），包装 `wrap_locate_chunk` 把命中并入白名单——否则 agentic 模式
   全部引用被判 unverified。白名单值 = citation_fields + citation 展示串（与
   ranked hit 同形状，入库侧零改动）。
3. **临时库副本 + 清场**：sqlite3 backup API 复制生产库到临时目录（WAL 安全）；
   副本上先删该项目全部 param_items（`ParamsRepo.delete_by_project`，SQL 归仓储）
   再跑抽取——否则既有 confirmed/modified 行会把同键新候选去重掉，召回率失真。
   文件读取仍指向生产 data_dir（只读），写入只落副本。
4. **匹配键归一**：`(normalize_name(name), normalize_name(value))`——value 归一
   与 name 同规则（strip/NFKC/合并空白，不大小写化、不数值换算，§9.2 口径延伸）；
   集合语义（重复键去重）。precision=TP/抽取数、recall=TP/标注数、F1 调和平均，
   分母 0 → 0.0。
5. **冲突样本口径**：标注中同归一化名 ≥2 个不同值即冲突组；逐组统计抽取是否
   保留 ≥2 个不同值（kept_multi），单独列表不参与 P/R 加权。
6. **达标线为建议值**：recall ≥0.80 / precision ≥0.70（§9.6 建议，实测后回填）；
   脚本输出 PASS/FAIL 但注明「标注就绪后的实测才具决策效力」。默认模式切换
   （D28）不在本切片执行。
7. **占位与空跑**：`scripts/params_eval.json` 入库（Minor-9）带 TODO 占位；
   占位未替换 → 打印标注指引退出 0（不调模型，与 eval_retrieval 同型）。
   标注 project_id 与 --project 不一致 → 退出 2。缺 DASHSCOPE key / 项目不存在 /
   非法 mode → 退出 2。
8. **输出**：控制台逐模式表格 + `test_data/params_eval_result.json`（gitignore
   目录，逐条 TP/FP/FN 明细、冲突组、耗时、模型名、mode、达标线判定）。
   单模式 run failed → 记录 error 继续下一模式，不中断整体。

## 任务

### 任务 1：抽取模式装配（TDD）
- [x] `services/retrieval_tools.py`：`wrap_locate_chunk(ctx, pid, whitelist)`。
- [x] `services/params.py` `run_params_extract`：按 param_retrieval 装配工具集；
      未知值 internal_error。
- [x] `repositories/params.py`：`delete_by_project(project_id)`。
- [x] 测试：tests/test_params_retrieval_modes.py（ranked 不建 agentic 工具集/
      agentic 建且 locate_chunk 引用过白名单端到端/both 双通道/未知值 failed）。

### 任务 2：评测脚本骨架（TDD）
- [x] `scripts/eval_params.py`：--project/--mode/--data-dir/--annotations/--output；
      副本清场 → 逐模式抽取 → score → 控制台 + JSON。
- [x] `scripts/params_eval.json` TODO 占位；README_EVAL.md 增补参数评测节。
- [x] 测试：tests/test_eval_params_script.py（子进程：非法 mode/TODO 空跑/
      项目不存在/缺 key；进程内：score 纯函数 P/R/F1/冲突/归一）。

### 任务 3：收尾
- [x] 全量 `uv run pytest` + `uv run ruff check src tests scripts` 绿；
      计划勾选；roadmap 更新；提交、推送、开 PR（base main，标注裁决 1/2/3/4）。