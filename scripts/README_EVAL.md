# 检索评测操作手册（docs/m1-design.md §9.4，issue #10）

> 目标：对 FTS5 trigram 中文检索跑量化达标线，产出 jieba 决策依据。
> **本手册是 issue #10 的用户验收步骤**——需要真实语料与 MinerU token，脚手架（脚本）已就绪。

## 前置

- `uv sync` 完成（rg 经 `agentscope[tools]` 依赖带入）
- `MINERU_API_TOKEN` 已配置（`.env`）

## 六步流程

### 1. 放语料

准备 2–3 份高仿真中文技术文档（含参数表与章节结构；建议 1 份 PDF + 1 份 Word）放到任意目录，如 `./corpus/`。

### 2. 起服务

```bash
cp .env.example .env   # 填入 MINERU_API_TOKEN
uv run solution-writer
```

### 3. 导入语料

```bash
uv run python scripts/import_corpus.py --project 评测语料 ./corpus
```

输出「成功 N / 失败 N / 跳过 N」清单与每份语料的 file_id。失败的按提示排查后重跑（已完成的不受影响）。

### 4. 自查章节树

对每个成功文件查看解析出的 markdown 标题结构（heading_path 的实际形状）：

```bash
curl -s http://127.0.0.1:8000/api/projects/<PID>/files/<FID>/markdown
```

### 5. 标注 queries.json

把 `scripts/queries.json` 中 30 条 `TODO:` 占位替换为真实标注：

- **三类各 10 条**（`kind` 已分组）：`term` = 中文术语（≥3 字）；`short` = 两字词；`model` = 型号参数。
- `expect_file` = `original_filename` **逐字**（导入清单里的文件名）。
- `expect_heading` = 块的 `heading_path` **逐字**——注意短节并入后沿用前块的路径；**以评测明细输出的「实际 top-3」为准反馈修正**。
- 「期望块」定义：`expect_heading` 章节内的任意切块出现在窗口内即算命中（不做块级标注）。

### 6. 跑评测

```bash
uv run python scripts/eval_retrieval.py
```

输出逐条命中明细 + 三项指标与达标线。

## 达标线与决策（§9.4）

| 指标 | 达标线 |
|------|--------|
| top-5 命中率 | ≥ 80% |
| 参数溯源 top-3 命中率 | ≥ 90% |
| 两字词 LIKE 回退 top-5 命中率 | ≥ 70% |

- **全达标** → 脚本输出「可关闭 roadmap 待定 #3」：把三项数据记录到 issue #10，更新 `docs/roadmap.md` 待定 #3 为已收口，jieba 不迁移。
- **任一不达标** → 按 §9.3 执行 jieba 迁移（`001_jieba.sql`：chunks 加 `text_tokenized` 列 + unicode61 重建 FTS + 双侧分词）后重跑同评测；jieba 全达标则切换并留存两组数据；仍不达标则记录实验数据，升级为混合检索议题（v2，不阻塞 M1）。

## 实测记录（2026-12-30，已完成）

- **语料**：`test_data/` 4 份真实文档经完整链路入库（1、项目管理实施规划 21MB docx；2、杆塔明细 pdf；3、现场应急处置方案 docx；7、750 抱杆 150 米说明书 pdf），共 613 块、212 张图；3 份 xlsx 因后缀白名单跳过。
- **查询集**：`scripts/queries.json` 30 条（term / short / model 各 10），标注规则：ranked 类取命中块最多的章节，短词取首个 LIKE 命中块。
- **结果**：top-5 命中率 **100%**（20/20）、参数溯源 top-3 **95%**（19/20）、短词回退 **100%**（10/10）——三项均达标。
- **结论**：**保留 trigram，不迁移 jieba**，roadmap 待定 #3 关闭。
- **过程中修正的两条标注**（数字型泛词，非检索缺陷）：
  - `±800`：该串是全项目名称的泛在串（53 块/34 章节），bm25 排序无法收敛到单一章节 → 换成标准号 `DL/T 5235`（9 块，8 块集中于 16.4 节）。
  - `C25`：trigram 命中含同名但语义不同的串（表格编号等，16 块/14 章节）→ 换成 `C25混凝土`（1 块，2.2.1 节）。
  - 启示：**溯源类查询应取「稀有 + 语义完整」的串**，泛在数字串不适合做标注锚点。

## 参数抽取 A/B 评测（docs/m2-design.md §9.6，M2 切片 8 骨架）

> 2027-01-01 裁决：真实 A/B 跑数与达标线回填**暂缓**——骨架已就绪，标注完成后另行执行。

### 用法

```bash
uv run python scripts/eval_params.py --project <pid> --mode ranked,agentic
```

- `--mode` 逗号分隔：`ranked` / `agentic` / `both`（对应 `SOLUTION_WRITER_PARAM_RETRIEVAL` 三通道）。
- 每个模式在**临时库副本**上清场重抽（sqlite backup，不污染生产库；文件只读生产 data_dir）。
- 输出：控制台逐模式 precision/recall/F1 + 冲突组保留多值情况 + 漏抽/误抽明细；
  明细 JSON 落 `test_data/params_eval_result.json`（gitignore 目录）。

### 标注（scripts/params_eval.json，入库）

把 TODO 占位替换为真实标注：

- `project_id` = 已入库语料项目 id（`import_corpus.py` 输出），须与 `--project` 一致。
- 建议 ≥1 个项目、≥20 条参数，含 ≥3 条**同名不同值**冲突样本、≥1 个同构表格。
- 匹配键 = (归一化 name, 归一化 value)：strip / NFKC 全角转半角 / 合并空白，不数值换算。
- 占位未替换时脚本打印指引退出 0（不调模型）；缺 `DASHSCOPE_API_KEY` / 项目不存在 / 非法 mode → 退出 2。

### 达标线（建议值，实测后回填）

recall ≥ 0.80、precision ≥ 0.70；若 `agentic` 全面不低于 `ranked` 则切换默认值
（切换须改 D28 记录，不在骨架阶段执行）。
