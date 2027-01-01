"""检索双通道工具测试（docs/m2-design.md §9.1 locate_chunk 契约 + search_ranked 包装）。"""
import pytest

T2 = "2026-12-31T00:00:00Z"

from solution_writer.repositories.chunks import ChunkRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.services.retrieval_tools import locate_chunk, wrap_search_ranked

MD = ("# 2.1 网络架构\n\n"
      "核心交换机选用 S12700E 系列，出口带宽不低于 10Gbps，工期为 90 天。\n\n"
      "| 设备 | 数量 |\n|---|---|\n| S12700E | 2 |\n")


@pytest.fixture()
def seeded(make_app):
    app = make_app()
    ctx = app.state.ctx
    ctx.db.conn().execute(
        "INSERT OR REPLACE INTO projects (id, name, created_at, updated_at)"
        " VALUES ('p-seed', 'P', ?, ?)", (T2, T2))
    fid = FileRepo(ctx.db).create(file_id="f-seed", project_id="p-seed",
                                  category="project_material", original_filename="需求书.pdf",
                                  stored_path="x/需求书.pdf", file_size=1,
                                  mime_type="application/pdf")["id"]
    # 写真实 md 落盘（workdir 形状：files/<fid>/parsed/full.md）
    md_path = (ctx.settings.data_dir / "projects" / "p-seed" / "files" / "f-seed"
               / "parsed" / "full.md")
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(MD, encoding="utf-8")
    total = len(MD)
    ChunkRepo(ctx.db).bulk_insert("p-seed", fid, [
        {"chunk_index": 0, "heading_path": "2.1 网络架构",
         "text": MD[: MD.index("| 设备")], "page_numbers": "3",
         "char_start": 0, "char_end": MD.index("| 设备")},
        {"chunk_index": 1, "heading_path": "2.1 网络架构",
         "text": MD[MD.index("| 设备"):], "page_numbers": "3",
         "char_start": MD.index("| 设备"), "char_end": total},
    ])
    return app, fid, total


def test_locate_chunk_line_in_first_chunk(seeded):
    app, fid, _total = seeded
    ctx = app.state.ctx
    result = locate_chunk(ctx, "p-seed", f"{fid}/parsed/full.md", 1)
    assert "error" not in result
    assert result["chunk_index"] == 0
    assert "S12700E" in result["text"]
    assert result["citation"].startswith("[来源: 项目资料/需求书.pdf")


def test_locate_chunk_line_in_table_chunk(seeded):
    app, fid, _total = seeded
    ctx = app.state.ctx
    table_line = MD[: MD.index("| 设备")].count("\n") + 1
    result = locate_chunk(ctx, "p-seed", f"{fid}/parsed/full.md", table_line)
    assert result["chunk_index"] == 1


def test_locate_chunk_line_out_of_range(seeded):
    app, fid, _total = seeded
    ctx = app.state.ctx
    result = locate_chunk(ctx, "p-seed", f"{fid}/parsed/full.md", 9999)
    assert result == {"error": "line_not_in_chunk"}


def test_search_ranked_wraps_search_project(seeded):
    app, _fid, _total = seeded
    ctx = app.state.ctx
    ranked = wrap_search_ranked(ctx, "p-seed")
    result = ranked(query="S12700E", top_k=3)
    hits = result["hits"]                                   # §6.3 形状：{"hits": [...]}
    assert hits and hits[0]["citation"]
    assert "S12700E" in hits[0]["text"]
    whitelist: dict = {}
    ranked2 = wrap_search_ranked(ctx, "p-seed", whitelist=whitelist)
    ranked2(query="S12700E")
    assert whitelist                                       # 命中的 citation 并入白名单


def test_locate_chunk_multi_file_returns_correct_file(seeded, make_app):
    # 审查修复 I4：多文件项目——file 参数首段 fid 决定 citation 归属文件，
    # 不得因 offset 相同命中另一文件的块
    app, fid, _total = seeded
    ctx = app.state.ctx
    # 第二个文件：同名 md、相同 offset 布局、不同内容
    fid2 = FileRepo(ctx.db).create(
        file_id="f-seed2", project_id="p-seed", category="template",
        original_filename="模板.docx", stored_path="x/模板.docx",
        file_size=1, mime_type="application/pdf")["id"]
    md2_path = (ctx.settings.data_dir / "projects" / "p-seed" / "files"
                / "f-seed2" / "parsed" / "full.md")
    md2_path.parent.mkdir(parents=True, exist_ok=True)
    md2_path.write_text("# 9 模板章节\n\n模板正文占位内容若干。\n", encoding="utf-8")
    ChunkRepo(ctx.db).bulk_insert("p-seed", fid2, [
        {"chunk_index": 0, "heading_path": "9 模板章节",
         "text": "# 9 模板章节\n\n模板正文占位内容若干。\n", "page_numbers": "",
         "char_start": 0, "char_end": 21}])

    r1 = locate_chunk(ctx, "p-seed", f"{fid}/parsed/full.md", 1)
    assert "需求书.pdf" in r1["citation"]
    r2 = locate_chunk(ctx, "p-seed", f"{fid2}/parsed/full.md", 1)
    assert "模板.docx" in r2["citation"] and r2["heading_path"] == "9 模板章节"


def test_locate_chunk_gap_between_chunks(seeded):
    # §16：行落在块间空隙（不属于任何块）→ line_not_in_chunk
    app, fid, _total = seeded
    ctx = app.state.ctx
    # 收窄块 0 的 char_end 制造空隙（直接 UPDATE 模拟切块未覆盖区域）
    ctx.db.conn().execute(
        "UPDATE chunks SET char_end = 10 WHERE source_file_id = ? AND chunk_index = 0",
        (fid,))
    # 第 3 行行首偏移 > 10 且 < 表格块 char_start → 空隙
    result = locate_chunk(ctx, "p-seed", f"{fid}/parsed/full.md", 3)
    assert result == {"error": "line_not_in_chunk"}


def test_locate_chunk_images_attached(seeded):
    # I4 连带：契约 images 字段——块关联图片经 ImageRepo 返回（不再恒 []）
    app, fid, _total = seeded
    ctx = app.state.ctx
    from solution_writer.repositories.images import ImageRepo
    chunk_rowid = ctx.db.conn().execute(
        "SELECT id FROM chunks WHERE source_file_id = ? AND chunk_index = 0",
        (fid,)).fetchone()[0]
    ImageRepo(ctx.db).bulk_create("p-seed", fid, [
        {"zip_entry_name": "images/topo.png", "stored_path": "/x/topo.png",
         "markdown_ref": "images/topo.png", "chunk_index": 0, "page_no": 3}],
        chunk_rowids={0: chunk_rowid})
    result = locate_chunk(ctx, "p-seed", f"{fid}/parsed/full.md", 1)
    assert result["images"] and result["images"][0]["zip_entry_name"] == "images/topo.png"
