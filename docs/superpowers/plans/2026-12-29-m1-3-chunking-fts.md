# M1-3 切块 + FTS ranked 检索端点 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 实现确定性 ranked 检索（D27 通道二）完整数据链路：解析完成后按 §8 七规则切块入库（FTS5 经触发器同步、图片归属 chunk_id），提供 POST /search 端点（MATCH/LIKE 分流 + citation），queries.json 与评测脚本骨架可空跑（issue #6）。

**架构：** 纯函数 `services/chunking.py` 把 full.md 切成块列表（可单测）；ingest 在置 completed 前于单个事务内入库 chunks+images（threading.local 连接下必须整体放一个 `asyncio.to_thread` 调用）；查询分流 SQL 封装在 `ChunkRepo.search()`（§9.1），`services/search.py` 组装 hit（citation + 关联图片），`api/search.py` 薄校验。

**技术栈：** Python 3.11 / SQLite FTS5 trigram（外部内容表+触发器，000_init 已建）/ FastAPI / pytest

**规格：** docs/m1-design.md §8（切块与引用，权威）、§9（检索分流/jieba 后备/评测）、§5.3（search 端点响应）、§7.3（事务约定）。issue #6 验收四条。执行者两份都读。

**前置事实：** main = 50ad996（含 M1-1/M1-2）。已存在：`ChunkRepo.bulk_insert`（单事务 executemany）、`ImageRepo.create/get/list_by_project/next_id`、`chunks_fts` 三触发器、`images.chunk_id` 列、ingest 的 `parse_file`/`_poll_loop`（completed 置于 `_poll_loop` DONE 分支）、上传接线与 FakeProvider 测试基建（`tests/fakes.py`、`_add_file` helper）。本分支 `yanheng799/m1-3-chunking-fts`。

## 全局约束

- SQL 只存在于 repositories/ 与 migrations/（D15）；事务边界也在 repository/统一入库函数内。
- 切块粒度逐字：目标块长 400–800 中文字符；段落 >1000 字符按句子边界（`。！？`）切分重组；表格 >1000 字符按行切分，块尾标注 `[表格分片 i/n]`；短节 = 节内容 < 50 字符；标题层级 `#`–`####`（`#####` 及更深并入当前节，不新增层级）。
- citation 展示串逐字：`[来源: {category中文}/{original_filename} > {heading_path} > #{chunk_index}]`；中文映射 project_material→项目资料、template→模板、exemplar→优秀样例。
- 查询分流逐字：词条 ≥3 字符进 MATCH（bm25 升序，score = `-bm25`）；<3 字符 LIKE 回退查 `chunks.text`；混合查询取交集（AND 语义）；全部 <3 字符纯 LIKE 按 chunk_index 排序。top_k 默认 5、上限 20。
- 解析编排的批量写入放在单个事务内完成（§7.3）。
- M1-3 不做：jieba 切换（§9.3 触发后才做，含 app_meta 比对）、SSE、前端；width/height/page_no 为尽力项（middle.json 提供则填，否则 NULL）。
- 提交信息中文 conventional commits，带（M1-3 #6）。

## 关键设计裁决（规格未定死处的实现决定）

1. **入库单事务的线程约束**：threading.local 连接 + `asyncio.to_thread` 意味着跨 to_thread 调用可能换线程换连接——事务必须整体放进**一个**同步函数里经**一次** `asyncio.to_thread` 执行：`_store_chunks_and_images(db, ...)`（BEGIN → ChunkRepo 逐条 INSERT → ImageRepo 批量 INSERT → COMMIT，异常 ROLLBACK）。
2. **`bulk_insert` 改造**：executemany 拿不到每行 rowid，改为循环 `cursor.execute` 单事务，返回 `{chunk_index: rowid}` 映射——images 填 `chunk_id` 依赖它（chunks.id 即 rowid，T-3 外部内容锚点）。
3. **图片登记以磁盘为准**：扫描 `parsed/images/` 目录文件 → `zip_entry_name = "images/<basename>"`；`markdown_ref` = full.md 中匹配 basename 的引用路径（尽力）；md 引用了但磁盘缺失的图不登记（引用悬空不阻断，#5 已定）。width/height 不解析（无 PIL 依赖，留 NULL）；page_no = 引用所在段落的 page_idx（对齐成功时）。
4. **页码对齐防御**：middle.json 取顶层 list 或 `pdf_parse_result`/`content_list` 键下的 list，元素按 `page_idx` 字段取页码；list 缺失或其长度与 md 段落数差异 >20% → **整体置空**（page_numbers=""，宁可缺页码不可错页码）。§8.1"对齐失败时页码置空"的量化。
5. **MATCH 查询安全包裹**：每个词条用双引号包裹后空格连接（`'"核心交换机" "S12700E"'`），防 FTS5 语法字符（`AND`/`(`/`"`）注入与语法错；LIKE 回退词条转义 `%`/`_`/`\` 后 `LIKE '%'||词||'%' ESCAPE '\'`。
6. **混合查询交集在 Python 侧做**：MATCH 查一次（带 bm25 排序）∩ 各短词 LIKE 查询的 chunk id 集，排序沿用 MATCH 的 bm25 序。
7. **聚合算法**：节内段落贪心累积——当前块长度 + 下一段 > 800 且当前块 ≥ 400 → 封块；单段 > 1000 先按 `。！？` 句切再同规则重组；表格行（以 `|` 开头）独立成块不与段落混。char_start/char_end 为块在 full.md 原文的字符区间（解析时保留每段落/表格行的 offset）。
8. **heading_path**：标题行去掉 `#` 与空格后的原文作为该级标题文本，祖先链 ` > ` 连接；无标题文档 heading_path 为 `''`。

## 审查重点（Review Focus）

1. **查询含 FTS5 语法字符**（`"` `(` `)` `AND` `OR` `NEAR` `^`）→ 必须当作普通词安全匹配返回结果/空结果，不得 500、不得改变查询语义（任务 4 测试）。
2. **查询含 LIKE 通配符**（`%` `_`）→ 转义后按字面匹配，不得全表通配（任务 4 测试）。
3. **middle.json 结构与预期不符**（缺 list、元素无 page_idx、长度差异大）→ 页码整体置空、completed 正常，不得崩解析（任务 3 测试）。
4. **退化 md**（空文件、纯图片无文本、无标题纯段落）→ 切块产出合法块序列（可为空表），completed 不崩，search 返回空 hits 而非异常（任务 2/3 测试）。
5. **top_k 越界**（0、21、非整数）与 `category` 非法枚举 → 422 统一错误格式，不得 500（任务 5 测试）。

---

### 任务 1：citation 构造函数

**文件：**
- 创建：`src/solution_writer/services/citation.py`
- 创建：`src/solution_writer/services/__init__.py`（已存在，空）
- 测试：`tests/test_citation.py`

- [ ] **步骤 1：编写失败测试 `tests/test_citation.py`**

```python
"""citation 构造测试（docs/m1-design.md §8.3，格式逐字）。"""
from solution_writer.services.citation import build_citation, citation_display


def _cite(category="project_material"):
    return build_citation(
        source_file_id="f1", category=category, original_filename="需求书.pdf",
        heading_path="2.1 网络架构", chunk_index=5, page_numbers="3,4",
    )


def test_structured_fields():
    c = _cite()
    assert c == {"source_file_id": "f1", "category": "project_material",
                 "original_filename": "需求书.pdf", "heading_path": "2.1 网络架构",
                 "chunk_index": 5, "page_numbers": "3,4"}


def test_display_string_project_material():
    assert citation_display(_cite()) == "[来源: 项目资料/需求书.pdf > 2.1 网络架构 > #5]"


def test_display_string_template_and_exemplar():
    assert citation_display(_cite("template")).startswith("[来源: 模板/")
    assert citation_display(_cite("exemplar")).startswith("[来源: 优秀样例/")


def test_display_empty_heading_and_pages():
    c = build_citation(source_file_id="f", category="project_material",
                       original_filename="a.pdf", heading_path="", chunk_index=0,
                       page_numbers="")
    assert citation_display(c) == "[来源: 项目资料/a.pdf >  > #0]"
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_citation.py -q`
预期：FAIL（`ModuleNotFoundError: solution_writer.services.citation`）

- [ ] **步骤 3：实现 `services/citation.py`**

`CATEGORY_CN = {"project_material": "项目资料", "template": "模板", "exemplar": "优秀样例"}`；`build_citation(*, source_file_id, category, original_filename, heading_path, chunk_index, page_numbers) -> dict`（字段同 §8.3 结构化对象）；`citation_display(c) -> str` 按 §8.3 展示串格式逐字 f-string。

- [ ] **步骤 4：运行验证通过**

运行：`uv run pytest tests/test_citation.py -q`
预期：4 passed

- [ ] **步骤 5：Commit**

```bash
git add -A && git commit -m "feat: citation 结构化对象与展示串构造（M1-3 #6）"
```

---

### 任务 2：chunking 服务（§8 七规则）

**文件：**
- 创建：`src/solution_writer/services/chunking.py`
- 创建：`tests/md_samples.py`（测试语料常量，多任务复用）
- 测试：`tests/test_chunking.py`

- [ ] **步骤 1：创建 `tests/md_samples.py`**

```python
"""切块/检索测试共用 md 语料。"""
SAMPLE_MD = """# 1 概述

本项目为园区网络建设方案，覆盖核心交换、汇聚与接入三层架构设计。

## 2.1 网络架构

核心交换机选用 S12700E 系列，配置双引擎冗余与双电源模块。

![拓扑图](images/topo.png)

支撑层负责策略控制，转发层负责数据面高速交换。

### 2.1.1 拓扑说明

拓扑采用环组网。短节。

| 设备 | 角色 |
|------|------|
| S12700E | 核心交换机 |
| S5735 | 接入交换机 |

## 3 带宽规划

出口带宽不低于 10Gbps，满足 90 天内业务增长需求。
"""

LONG_MD = "# 标题\n\n" + "长段落内容。" * 300      # ~1800 字符 → 句切分片
LONG_TABLE_MD = "# 表\n\n" + "| a | b |\n|---|---|\n" + "".join(
    f"| 行{i} | 值{i} |\n" for i in range(80))    # >1000 字符 → 表格分片
```

- [ ] **步骤 2：编写失败测试 `tests/test_chunking.py`**

覆盖七规则的断言（`chunk_document(text, middle=None, images_dir=None) -> tuple[list[dict], list[dict]]`，chunk dict 键：`chunk_index/heading_path/page_numbers/char_start/char_end/text`；images list 见任务 3 步骤说明，本任务传 None 断言 `== ([], [])` 中的 chunks 部分）：

```python
"""chunking 七规则测试（docs/m1-design.md §8.1，逐字）。"""
from solution_writer.services.chunking import chunk_document
from tests.md_samples import SAMPLE_MD, LONG_MD, LONG_TABLE_MD


def _chunks(text, **kw):
    return chunk_document(text, **kw)[0]


def test_rule1_heading_tree_and_path():
    cs = _chunks(SAMPLE_MD)
    paths = {c["heading_path"] for c in cs}
    assert "1 概述" in paths
    assert "1 概述 > 2.1 网络架构" in paths
    assert "1 概述 > 2.1 网络架构 > 2.1.1 拓扑说明" in paths


def test_rule2_paragraph_aggregation_400_800():
    cs = _chunks(SAMPLE_MD)
    # 「2.1 网络架构」节的两个段落（中间隔图片行）聚合进同一块
    merged = [c for c in cs if c["heading_path"] == "1 概述 > 2.1 网络架构"]
    assert len(merged) == 1
    assert "核心交换机" in merged[0]["text"] and "转发层" in merged[0]["text"]


def test_rule2_long_paragraph_split_by_sentence():
    cs = _chunks(LONG_MD)
    assert len(cs) >= 2
    assert all(len("".join(c["text"].split())) <= 1100 for c in cs)


def test_rule3_table_standalone_with_sharding():
    cs = _chunks(LONG_TABLE_MD)
    table_chunks = [c for c in cs if "|" in c["text"]]
    assert len(table_chunks) >= 2                          # >1000 字符按行切分
    assert table_chunks[0]["text"].rstrip().endswith("[表格分片 1/2]") or \
           any("[表格分片" in c["text"] for c in table_chunks)


def test_rule4_image_line_removed_from_text():
    cs = _chunks(SAMPLE_MD)
    assert all("![拓扑图]" not in c["text"] for c in cs)   # 独立行整行剔除


def test_rule5_short_section_merged_into_previous():
    cs = _chunks(SAMPLE_MD)
    # 「短节。」（<50 字符）并入前块，heading_path 沿用前块（2.1 网络架构），不出现 2.1.1 块
    assert not any(c["heading_path"].endswith("2.1.1 拓扑说明") for c in cs)
    assert any("环组网" in c["text"] and
               c["heading_path"] == "1 概述 > 2.1 网络架构" for c in cs)


def test_rule6_no_heading_doc_is_implicit_section():
    cs = _chunks("无标题段落一，内容若干。.\n\n无标题段落二，内容若干。")
    assert cs and cs[0]["heading_path"] == ""
    assert len(cs) == 1                                    # 短内容聚合为一块


def test_rule7_chunk_fields_sequential_and_char_range():
    cs = _chunks(SAMPLE_MD)
    assert [c["chunk_index"] for c in cs] == list(range(len(cs)))
    for c in cs:
        assert 0 <= c["char_start"] < c["char_end"] <= len(SAMPLE_MD)
        assert SAMPLE_MD[c["char_start"]:c["char_end"]].find(c["text"][:20]) >= 0


def test_empty_md_yields_no_chunks():
    assert _chunks("") == []
```

- [ ] **步骤 3：运行验证失败**

运行：`uv run pytest tests/test_chunking.py -q`
预期：FAIL（`chunking` 模块不存在）

- [ ] **步骤 4：实现 `services/chunking.py`**

模块级函数（纯函数，无 IO；images 相关在任务 3 扩展）：

```python
def chunk_document(text: str, middle: dict | None = None,
                   images_dir: Path | None = None) -> tuple[list[dict], list[dict]]:
    """§8.1 七规则切块。返回 (chunks, images_rows)。

    chunks 键：chunk_index(0起)/heading_path/page_numbers/char_start/char_end/text；
    images_rows 键：zip_entry_name/stored_path/markdown_ref/chunk_index(归属块序号,
    未引用为 None)/page_no(对齐成功时,否则 None)。
    """
```

实现要点（算法骨架，规则号对应规格）：
- 逐行扫描：收集标题行（`^(#{1,4})\s+(.+)$`，层级栈维护 heading_path）、表格行（以 `|` 开头，连续聚合）、图片独立行（整行匹配 `^!\[.*\]\((.*?)\)\s*$` 记录引用待剔除）、其余空行分段落（段落保留 char 区间）。
- `#####` 及更深：行文本并入当前节内容，不更新层级栈（规则 1）。
- 聚合（规则 2/7）：节内段落贪心累积（裁决 7 阈值）；段落 >1000 字符先句切再重组。
- 表格（规则 3）：独立成块；>1000 字符按行分组重组为 ≤1000 的分片，每片 text 尾部追加 `\n[表格分片 i/n]`。
- 短节（规则 5）：节内容（不含标题行、含剔除图片行后的正文）可见字符 <50 → 文本并入前一块、heading_path 沿用前块；文档第一个短节保留独立块。
- char_start/char_end：块内首个与末个原始片段的原文区间（裁决 7）。
- page_numbers（middle 非空时）：按裁决 4 对齐——md 段落序 ↔ list 元素序，块的段落所覆盖 page_idx 去重升序逗号串；middle=None → 全空串。

- [ ] **步骤 5：运行验证通过**

运行：`uv run pytest tests/test_chunking.py -q`
预期：9 passed

- [ ] **步骤 6：Commit**

```bash
git add -A && git commit -m "feat: chunking 服务——§8 七规则切块（M1-3 #6）"
```

---

### 任务 3：图片登记与入库接线（ingest 集成 + 触发器级联）

**文件：**
- 修改：`src/solution_writer/repositories/chunks.py`（bulk_insert 返回映射）
- 修改：`src/solution_writer/repositories/images.py`（加 `bulk_create`）
- 创建：`src/solution_writer/services/ingest_store.py`（单事务入库函数——独立小文件，避免 ingest.py 膨胀）
- 修改：`src/solution_writer/services/ingest.py`（DONE 分支置 completed 前调用入库）
- 测试：`tests/test_ingest.py`（追加）、`tests/test_chunking.py`（追加图片规则测试）

- [ ] **步骤 1：追加 chunking 图片测试（失败测试先行）**

```python
def test_rule4_images_registered_and_owned(tmp_path):
    import io, zipfile
    from tests.fakes import make_parsed_zip
    # 经真实解包获得 images 目录（复用 M1-2 的 extract）
    from solution_writer.parser.mineru import extract_parsed_zip
    src = tmp_path / "r.zip"; src.write_bytes(make_parsed_zip())
    extract_parsed_zip(src, tmp_path / "parsed")
    middle = {"pdf_parse_result": [
        {"type": "text", "text": "本项目为园区网络建设方案，覆盖核心交换、汇聚与接入三层架构设计。", "page_idx": 0},
        {"type": "text", "text": "核心交换机选用 S12700E 系列，配置双引擎冗余与双电源模块。", "page_idx": 1},
        {"type": "image", "img_path": "images/topo.png", "page_idx": 1},
        {"type": "text", "text": "支撑层负责策略控制，转发层负责数据面高速交换。", "page_idx": 2},
    ]}
    chunks, images = chunk_document(SAMPLE_MD, middle=middle, images_dir=tmp_path / "parsed")
    img = next(r for r in images if r["zip_entry_name"] == "images/topo.png")
    assert img["stored_path"].endswith("topo.png")
    assert img["markdown_ref"] == "images/topo.png"
    owner = next(c for c in chunks if c["chunk_index"] == img["chunk_index"])
    assert "核心交换机" in owner["text"]                     # 引用所在块


def test_rule4_unreferenced_image_chunk_id_none(tmp_path):
    from solution_writer.services.chunking import chunk_document
    d = tmp_path / "images"; d.mkdir(); (d / "orphan.jpg").write_bytes(b"x")
    chunks, images = chunk_document("# 标题\n\n正文段落，内容充分一些以成块。", images_dir=tmp_path)
    assert images[0]["zip_entry_name"] == "images/orphan.jpg"
    assert images[0]["chunk_index"] is None


def test_pages_aligned_or_cleared():
    good = {"pdf_parse_result": [{"type": "text", "text": "段", "page_idx": i} for i in range(6)]}
    cs = _chunks(SAMPLE_MD, middle=good)
    assert any(c["page_numbers"] for c in cs)               # 对齐成功有页码
    bad = {"pdf_parse_result": [{"type": "text", "text": "x", "page_idx": 0}]}   # 长度差异 >20%
    cs2 = _chunks(SAMPLE_MD, middle=bad)
    assert all(c["page_numbers"] == "" for c in cs2)        # 裁决 4：整体置空
    weird = {"unexpected": "shape"}                          # 结构不符
    assert all(c["page_numbers"] == "" for c in _chunks(SAMPLE_MD, middle=weird))
```

运行：`uv run pytest tests/test_chunking.py -q`
预期：新增 3 个失败（images_rows 逻辑未实现）

- [ ] **步骤 2：扩展 `chunk_document` 的 images 与对齐实现**

- 扫描时记录图片独立行与行内引用（`!\[…\]\((path)\)`）及其所在段落序；`images_dir` 非空时列目录文件 → rows（裁决 3：basename 对齐 markdown 引用、`chunk_index`=引用所在块、`page_no`=所在段 page_idx 对齐成功时取）；磁盘有而 md 未引用 → chunk_index=None。
- 页码对齐按裁决 4：`middle` 顶层为 list 或取 `middle["pdf_parse_result"]`/`middle["content_list"]`；防御分支置空。

运行：`uv run pytest tests/test_chunking.py -q`
预期：12 passed

- [ ] **步骤 3：改造 `ChunkRepo.bulk_insert` + 新增 `ImageRepo.bulk_create`（失败测试）**

追加到 `tests/test_repositories.py`：

```python
def test_bulk_insert_returns_rowid_map(app):
    repo = ChunkRepo(app.state.db)
    rows = [{"chunk_index": i, "heading_path": "h", "text": f"正文{i}内容", "page_numbers": "",
             "char_start": 0, "char_end": 0} for i in range(3)]
    mapping = repo.bulk_insert("p1", "f1", rows)
    assert sorted(mapping) == [0, 1, 2] and len(set(mapping.values())) == 3
    # rowid 即 chunks.id（FTS 外部内容锚点）
    got = app.state.db.conn().execute(
        "SELECT id FROM chunks WHERE source_file_id='f1' AND chunk_index=1").fetchone()[0]
    assert mapping[1] == got


def test_image_bulk_create(app):
    repo = ImageRepo(app.state.db)
    rows = [{"zip_entry_name": "images/a.jpg", "stored_path": "/x/a.jpg",
             "markdown_ref": "images/a.jpg", "chunk_index": 0, "page_no": 1},
            {"zip_entry_name": "images/b.png", "stored_path": "/x/b.png",
             "markdown_ref": None, "chunk_index": None, "page_no": None}]
    repo.bulk_create("p1", "f1", rows, chunk_rowids={0: 42})
    got = app.state.db.conn().execute(
        "SELECT zip_entry_name, chunk_id FROM images ORDER BY zip_entry_name").fetchall()
    assert got[0] == ("images/a.jpg", 42) and got[1][1] is None
```

（文件头补 `from solution_writer.repositories.images import ImageRepo` 与 `ChunkRepo` 若未导入。）

运行：`uv run pytest tests/test_repositories.py -q`
预期：2 个失败

- [ ] **步骤 4：实现 repository 改造**

- `bulk_insert`：循环 `cursor.execute` 单条 INSERT（其余 SQL 不变），收集 `{chunk_index: cursor.lastrowid}` 返回；BEGIN/COMMIT/ROLLBACK 保持。
- `bulk_create(project_id, source_file_id, rows, chunk_rowids)`：无事务 executemany INSERT images（`chunk_id=chunk_rowids.get(r["chunk_index"])`，id 用 `new_id()`），由调用方的事务包裹。

运行：`uv run pytest tests/test_repositories.py -q`
预期：全绿

- [ ] **步骤 5：实现 `services/ingest_store.py` 单事务入库并接入 ingest**

```python
def store_chunks_and_images(db, project_id, file_id, chunks, images_rows) -> None:
    """单个事务内写入 chunks + images（裁决 1：调用方经一次 to_thread 进入本函数）。"""
    # BEGIN → ChunkRepo.bulk_insert → ImageRepo.bulk_create → COMMIT；异常 ROLLBACK 抛出
```

`ingest.py` 的 `_poll_loop` DONE 分支、置 completed 的 update **之前**插入（`parsed_dir` 已有）：

```python
            chunks, images_rows = await asyncio.to_thread(
                chunk_document, (parsed_dir / "full.md").read_text(encoding="utf-8"),
                _load_middle(parsed_dir), parsed_dir)
            await asyncio.to_thread(store_chunks_and_images, app.state.db,
                                    row["project_id"], file_id, chunks, images_rows)
```

`_load_middle(parsed_dir)`：`middle.json` 存在则 `json.loads` 读出 dict（结构不符返回 None，防御），否则 None。入库失败走既有 except → failed(internal_error)。

- [ ] **步骤 6：追加 ingest 集成测试（验收 3 触发器级联）**

```python
def test_chunks_stored_after_parse_with_fts(make_app):
    from tests.fakes import make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(
        md="# 标题\n\n核心交换机选用 S12700E 系列，配置双引擎冗余与双电源模块，内容充分成块。"))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app, fid))
    db = app.state.db
    assert db.conn().execute("SELECT COUNT(*) FROM chunks WHERE source_file_id=?", (fid,)).fetchone()[0] >= 1
    assert db.conn().execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH ?",
                             ('"核心交换机"',)).fetchone()[0] >= 1     # 触发器同步


def test_delete_file_cascades_fts_index(make_app):
    # 验收 3：删除文件后 FTS 索引同步（触发器级联）
    from tests.fakes import make_parsed_zip
    fake = FakeProvider(zip_bytes=make_parsed_zip(
        md="# 标题\n\n核心交换机选用 S12700E 系列，内容充分成块便于检索验证。"))
    app, fid = _setup(make_app, fake)
    pid = FileRepo(app.state.db).get(fid)["project_id"]
    asyncio.run(parse_file(app, fid))
    db = app.state.db
    assert db.conn().execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH ?",
                             ('"核心交换机"',)).fetchone()[0] >= 1
    FileRepo(app.state.db).delete(fid)                        # 级联 chunks → 触发器删 FTS
    assert db.conn().execute("SELECT COUNT(*) FROM chunks WHERE source_file_id=?", (fid,)).fetchone()[0] == 0
    assert db.conn().execute("SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH ?",
                             ('"核心交换机"',)).fetchone()[0] == 0


def test_parse_survives_degenerate_md(make_app):
    # 审查重点 4：空 md 不崩、completed 且零块
    fake = FakeProvider(zip_bytes=make_parsed_zip(md=""))
    app, fid = _setup(make_app, fake)
    asyncio.run(parse_file(app, fid))
    row = FileRepo(app.state.db).get(fid)
    assert row["parse_status"] == "completed"
```

（注意 `make_parsed_zip(md="")` 会被 R1 拒绝——可见字符 <10 → ParseValidationError → failed。改用 `md="占位内容八个字以上"` 且断言 completed + 零文本块？空 md 无法通过 R1。裁决：本测试用最小合法 md（10 个可见字符、无标题、单段落）断言 completed 且 chunks 恰 1 块，纯图片/空文本场景由 chunking 单测的 `test_empty_md_yields_no_chunks` 覆盖。）

运行：`uv run pytest tests/test_ingest.py -q`
预期：全绿

- [ ] **步骤 7：全量回归 + Commit**

```bash
uv run pytest -q && uv run ruff check src tests
git add -A && git commit -m "feat: 解析完成切块入库（单事务/图片归属/FTS 触发器级联）（M1-3 #6）"
```

---

### 任务 4：ChunkRepo.search 查询分流（§9.1）

**文件：**
- 修改：`src/solution_writer/repositories/chunks.py`
- 测试：`tests/test_chunks_search.py`

- [ ] **步骤 1：编写失败测试 `tests/test_chunks_search.py`**

入库语料（直接调 repository 构造，不跑解析）：

```python
"""ChunkRepo.search 分流测试（docs/m1-design.md §9.1，逐字）。"""
import pytest

from solution_writer.repositories.chunks import ChunkRepo
from solution_writer.repositories.files import FileRepo


DOCS = [  # (category, filename, chunks)
    ("project_material", "需求书.pdf", [
        (0, "1 概述", "本项目核心交换机选用 S12700E 系列，双引擎冗余。", ""),
        (1, "3 带宽规划", "出口带宽不低于 10Gbps，满足业务增长。", "4"),
    ]),
    ("template", "历史方案.docx", [
        (0, "2 网络设计", "带宽计算方法：并发数乘以单用户带宽。", ""),
    ]),
]


@pytest.fixture()
def seeded(app):
    db = app.state.db
    for cat, fname, chunks in DOCS:
        fid = FileRepo(db).create(file_id=f"fid-{fname}", project_id="p1", category=cat,
                                  original_filename=fname, stored_path="/x", file_size=1,
                                  mime_type="application/pdf")["id"]
        ChunkRepo(db).bulk_insert("p1", fid, [
            {"chunk_index": i, "heading_path": h, "text": t, "page_numbers": p,
             "char_start": 0, "char_end": 0} for i, h, t, p in chunks])
    return db


def _search(db, query, **kw):
    return ChunkRepo(db).search("p1", query, **kw)


def test_match_long_terms_ranked_by_bm25(seeded):
    hits = _search(seeded, "核心交换机")
    assert len(hits) == 1
    assert hits[0]["text"].startswith("本项目核心交换机")
    assert hits[0]["score"] > 0                              # score = -bm25


def test_match_multiple_terms_all_must_hit(seeded):
    assert len(_search(seeded, "核心交换机 S12700E")) == 1    # AND 语义
    assert _search(seeded, "核心交换机 出口带宽") == []       # 两词不同块 → 交集空


def test_like_fallback_short_word(seeded):
    hits = _search(seeded, "带宽")                            # 2 字 → LIKE 回退
    assert {h["original_filename"] for h in hits} == {"需求书.pdf", "历史方案.docx"}
    assert [h["chunk_index"] for h in hits] == sorted(h["chunk_index"] for h in hits)


def test_mixed_query_intersects(seeded):
    hits = _search(seeded, "核心交换机 带宽")                 # ≥3 + <3 混合 → 交集
    assert len(hits) == 1 and hits[0]["text"].startswith("本项目核心交换机")


def test_category_filter(seeded):
    assert all(h["category"] == "template"
               for h in _search(seeded, "带宽", category="template"))
    assert _search(seeded, "带宽", category="project_material")[0]["original_filename"] == "需求书.pdf"


def test_fts_syntax_chars_are_safe(seeded):
    # 审查重点 1：FTS5 语法字符按普通词处理，不 500、不改变语义
    for q in ('"核心"', "AND(核心", "核心 NEAR", "(核心)", "^核心"):
        _search(seeded, q)                                   # 不抛异常即通过


def test_like_wildcards_escaped(seeded):
    # 审查重点 2：%/_ 按字面匹配，不得全表通配
    assert _search(seeded, "%%") == []
    assert _search(seeded, "__") == []


def test_top_k_limits_results(seeded):
    assert len(_search(seeded, "带宽", top_k=1)) == 1


def test_no_hits_empty(seeded):
    assert _search(seeded, "不存在的词组") == []
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_chunks_search.py -q`
预期：FAIL（`ChunkRepo` 无 `search`）

- [ ] **步骤 3：实现 `ChunkRepo.search(project_id, query, top_k=5, category=None) -> list[dict]`**

返回行 dict 额外带 `score` 与 `original_filename`/`category`（JOIN source_files）。分流逻辑（§9.1 + 裁决 5/6）：

- 切词条 `query.split()`；长词（`len(w) >= 3`）与短词分组；无词条 → `[]`。
- 有长词：`MATCH` 双引号包裹连接（裁决 5）→ `SELECT c.*, sf.category, sf.original_filename, bm25(chunks_fts) AS rank FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN source_files sf ON sf.id = c.source_file_id WHERE chunks_fts MATCH ? AND c.project_id = ? [AND sf.category = ?] ORDER BY rank LIMIT ?`；score = `-rank`。
- 全短词：LIKE 转义查询同表结构（无 chunks_fts），`ORDER BY c.chunk_index`，score=None。
- 混合：长词结果 ∩ 各短词 LIKE 结果的 chunk id 集（裁决 6），序与 score 沿用长词结果。
- `top_k` 由调用方校验（0–20 语义在 API 层），repository 只 LIMIT。

运行：`uv run pytest tests/test_chunks_search.py -q`
预期：9 passed

- [ ] **步骤 4：全量回归 + Commit**

```bash
uv run pytest -q && uv run ruff check src tests
git add -A && git commit -m "feat: ChunkRepo.search——MATCH/LIKE 分流与混合交集（M1-3 #6）"
```

---

### 任务 5：hit 组装 + POST /search 端点（含验收 2 全链路）

**文件：**
- 创建：`src/solution_writer/services/search.py`
- 创建：`src/solution_writer/api/search.py`
- 修改：`src/solution_writer/main.py`（注册路由）
- 测试：`tests/test_search_api.py`

- [ ] **步骤 1：编写失败测试 `tests/test_search_api.py`**

全链路（FakeProvider 解析入库已知内容）+ 端点校验链：

```python
"""search 端点测试（docs/m1-design.md §5.3；验收 2 三类查询）。"""
import asyncio

from fastapi.testclient import TestClient

from solution_writer.services.ingest import parse_file
from tests.fakes import FakeProvider, make_parsed_zip

MD = """# 1 概述

本项目核心交换机选用 S12700E 系列，配置双引擎冗余与双电源模块，满足园区全场景组网需求。

## 2 带宽规划

出口带宽不低于 10Gbps，并预留 90 天业务增长余量。
"""


def _seed(make_app, fake=None):
    fake = fake or FakeProvider(zip_bytes=make_parsed_zip(md=MD))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    fid = client.post(f"/api/projects/{pid}/files",
                      files={"file": ("需求书.pdf", b"%PDF", "application/pdf")},
                      data={"category": "project_material"}).json()["id"]
    asyncio.run(parse_file(app, fid))
    assert client.get(f"/api/projects/{pid}/files/{fid}").json()["parse_status"] == "completed"
    return app, client, pid


def test_chinese_term_match_with_citation(make_app):
    app, client, pid = _seed(make_app)
    r = client.post(f"/api/projects/{pid}/search", json={"query": "核心交换机"})
    assert r.status_code == 200
    hit = r.json()["hits"][0]
    assert hit["score"] > 0
    assert hit["heading_path"] == "1 概述"
    assert hit["citation"] == "[来源: 项目资料/需求书.pdf > 1 概述 > #0]"
    assert hit["source_file_id"] and hit["original_filename"] == "需求书.pdf"
    assert hit["category"] == "project_material"


def test_short_word_like_fallback(make_app):
    app, client, pid = _seed(make_app)
    r = client.post(f"/api/projects/{pid}/search", json={"query": "带宽"})
    assert r.status_code == 200 and len(r.json()["hits"]) >= 1


def test_model_number_match(make_app):
    app, client, pid = _seed(make_app)
    r = client.post(f"/api/projects/{pid}/search", json={"query": "S12700E"})
    assert r.status_code == 200 and len(r.json()["hits"]) >= 1


def test_hit_images_metadata_attached(make_app):
    app, client, pid = _seed(make_app)
    r = client.post(f"/api/projects/{pid}/search",
                    json={"query": "核心交换机", "top_k": 5})
    hits = r.json()["hits"]
    assert all("images" in h for h in hits)                  # 关联图片数组（可为空）


def test_top_k_default_5_cap_20(make_app):
    app, client, pid = _seed(make_app)
    assert client.post(f"/api/projects/{pid}/search",
                       json={"query": "核心交换机", "top_k": 20}).status_code == 200
    assert client.post(f"/api/projects/{pid}/search",
                       json={"query": "核心交换机", "top_k": 21}).status_code == 422   # 审查重点 5
    assert client.post(f"/api/projects/{pid}/search",
                       json={"query": "核心交换机", "top_k": 0}).status_code == 422
    assert client.post(f"/api/projects/{pid}/search",
                       json={"query": "核心交换机", "top_k": 3}).json()["hits"]  # 默认排序可用


def test_query_required_and_project_404(make_app):
    app, client, pid = _seed(make_app)
    assert client.post(f"/api/projects/{pid}/search", json={"query": ""}).status_code == 422
    assert client.post(f"/api/projects/{pid}/search", json={}).status_code == 422
    assert client.post("/api/projects/missing/search",
                       json={"query": "核心交换机"}).status_code == 404
    assert client.post("/api/projects/missing/search",
                       json={"query": "核心交换机"}).json()["error"]["code"] == "project_not_found"


def test_invalid_category_422(make_app):
    app, client, pid = _seed(make_app)
    r = client.post(f"/api/projects/{pid}/search",
                    json={"query": "核心交换机", "category": "wrong"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_category"
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_search_api.py -q`
预期：FAIL（404 route not found / `services.search` 不存在）

- [ ] **步骤 3：实现 `services/search.py` + `api/search.py`**

`services/search.py`：

```python
def search_project(db, project_id: str, query: str, top_k: int = 5,
                   category: str | None = None) -> list[dict]:
    """调 ChunkRepo.search，组装 §5.3 hit 结构（citation 复用任务 1 构造函数）。"""
    # 每命中附 images：ImageRepo 按 chunk_id IN (命中 rowids) 查询，映射回 hit["images"]
    # = [{"id", "zip_entry_name", "width", "height"}]（§5.3 响应示例字段）
```

`api/search.py`：`POST ""`（挂 `/api/projects/{project_id}/search` 前缀）；pydantic body model `SearchRequest(query: str min_length=1, top_k: int = Field(default=5, ge=1, le=20), category: str | None = None)`；category 非法 → `ApiError(422, "invalid_category", …)`（与 files.py 的 CATEGORIES 复用同一常量——从 files.py import 或上移到公共位置，一行说明即可）；项目存在性校验复用 `_require_project` 模式（404 project_not_found）。`main.py` 注册：`app.include_router(search_api.router, prefix="/api/projects/{project_id}/search", tags=["search"])`。

运行：`uv run pytest tests/test_search_api.py -q`
预期：8 passed

- [ ] **步骤 4：全量回归 + Commit**

```bash
uv run pytest -q && uv run ruff check src tests
git add -A && git commit -m "feat: POST /search 端点——ranked 命中+citation+关联图片（M1-3 #6）"
```

---

### 任务 6：queries.json 骨架 + 评测脚本空跑（验收 4）

**文件：**
- 创建：`scripts/queries.json`
- 创建：`scripts/eval_retrieval.py`
- 测试：`tests/test_eval_script.py`

- [ ] **步骤 1：编写失败测试 `tests/test_eval_script.py`**

```python
"""评测脚本空跑测试（验收 4：空语料不出错）。"""
import subprocess
import sys
from pathlib import Path


def test_eval_script_runs_on_empty_corpus(tmp_path):
    r = subprocess.run(
        [sys.executable, "-I", str(Path("scripts/eval_retrieval.py")),
         "--data-dir", str(tmp_path / "empty"), "--queries", "scripts/queries.json"],
        capture_output=True, text=True, timeout=60, cwd=Path.cwd(),
    )
    assert r.returncode == 0, r.stderr
    assert "0" in r.stdout                                   # 空语料 → 0 条评估
```

- [ ] **步骤 2：运行验证失败**

运行：`uv run pytest tests/test_eval_script.py -q`
预期：FAIL（脚本不存在）

- [ ] **步骤 3：创建 `scripts/queries.json` 与 `scripts/eval_retrieval.py`**

`queries.json`（§9.4 格式，骨架 3 条样例占位，真实 30 条待用户语料）：

```json
[
  {"id": "q1", "query": "核心交换机", "expect_file": "需求书.pdf", "expect_heading": "1 概述", "kind": "term"},
  {"id": "q2", "query": "带宽", "expect_file": "需求书.pdf", "expect_heading": "2 带宽规划", "kind": "short"},
  {"id": "q3", "query": "S12700E", "expect_file": "需求书.pdf", "expect_heading": "1 概述", "kind": "model"}
]
```

`eval_retrieval.py`：argparse `--data-dir`（默认 `./data`）与 `--queries`（默认 `scripts/queries.json`）；init_db 打库 → 逐项目逐 query 调 `search_project`（复用任务 5 service；无项目/无切块 → 输出 "语料为空，评估 0 条查询" 退出 0）→ 计算 §9.4 三指标（top-5 命中率 / 参数溯源 top-3 / 短词回退命中率，命中定义 = expect_file+expect_heading 的块在对应窗口）→ 逐条命中明细 + 汇总表打印，对照达标线 80%/90%/70% 标注 PASS/FAIL。脚本只读库（评测对象是已入库语料），不写任何数据。脚本 import src 包：文件头 `sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))`（脚本不在包内）。

运行：`uv run pytest tests/test_eval_script.py -q`
预期：1 passed

- [ ] **步骤 4：全量验证 + Commit**

```bash
uv run python scripts/eval_retrieval.py --queries scripts/queries.json   # 真实 data 目录默认值空跑
uv run pytest -q && uv run ruff check src tests
git add -A && git commit -m "feat: queries.json 骨架与检索评测脚本（空跑可执行）（M1-3 #6）"
```

---

## 自检记录

- **规格覆盖度**：§8.1 规则 1–7（任务 2/3 单测逐规则）、§8.2 图片归属（任务 3）、§8.3 citation（任务 1，构造函数全链路共用）、§9.1 分流（任务 4）、§9.2 契约（任务 5 hit 结构）、§9.3 jieba（不做，触发后）、§9.4 queries.json+脚本骨架（任务 6）、§5.3 端点（任务 5）。issue 验收 1（任务 2/3）、2（任务 5 三类查询）、3（任务 3 级联测试）、4（任务 6）。✓
- **步骤扫描**：chunking 算法骨架给到规则级（裁决 7 阈值逐字），函数体留给实现者；测试断言含规格精确取值。✓
- **类型一致性**：`chunk_document(text, middle, images_dir) -> (chunks, images_rows)`（任务 2 定义、任务 3 消费）；`bulk_insert` 返回 `{chunk_index: rowid}`（任务 3 定义、store 使用）；`bulk_create(project_id, file_id, rows, chunk_rowids)`（任务 3 定义、store 使用）；`store_chunks_and_images(db, project_id, file_id, chunks, images_rows)`（任务 3 定义、ingest 调用）；`ChunkRepo.search(project_id, query, top_k, category)`（任务 4 定义、任务 5 service 调用）；`search_project(db, project_id, query, top_k, category)`（任务 5 定义、任务 6 脚本调用）；`build_citation`/`citation_display`（任务 1 定义、任务 5 消费）。✓
- **审查重点**：五条分别钉在任务 4（FTS 语法字符、LIKE 通配）、任务 3/2（middle 结构防御、退化 md）、任务 5（top_k/category 越界）。✓
- **比例**：计划 ≈ 规格 §8+§9 的 1.5 倍；代码块为签名、测试断言与算法要点，非实现抄本。✓
