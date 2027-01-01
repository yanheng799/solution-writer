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
    whitelist = set()
    ranked2 = wrap_search_ranked(ctx, "p-seed", whitelist=whitelist)
    ranked2(query="S12700E")
    assert whitelist                                       # 命中的 citation 并入白名单
