"""ChunkRepo.search 分流测试（docs/m1-design.md §9.1，逐字）。"""
import pytest

from solution_writer.repositories.chunks import ChunkRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.projects import ProjectRepo

DOCS = [  # (category, filename, chunks)
    ("project_material", "需求书.pdf", [
        (0, "1 概述", "本项目核心交换机选用 S12700E 系列，双引擎冗余，出口带宽余量充足。", ""),
        (1, "3 带宽规划", "出口带宽不低于 10Gbps，满足业务增长。", "4"),
    ]),
    ("template", "历史方案.docx", [
        (0, "2 网络设计", "带宽计算方法：并发数乘以单用户带宽。", ""),
    ]),
]


@pytest.fixture()
def seeded(app):
    db = app.state.db
    pid = ProjectRepo(db).create("P")["id"]
    for cat, fname, chunks in DOCS:
        fid = FileRepo(db).create(file_id=f"fid-{fname}", project_id=pid, category=cat,
                                  original_filename=fname, stored_path="/x", file_size=1,
                                  mime_type="application/pdf")["id"]
        ChunkRepo(db).bulk_insert(pid, fid, [
            {"chunk_index": i, "heading_path": h, "text": t, "page_numbers": p,
             "char_start": 0, "char_end": 0} for i, h, t, p in chunks])
    return db, pid


def _search(seeded, query, **kw):
    db, pid = seeded
    return ChunkRepo(db).search(pid, query, **kw)


def test_match_long_terms_ranked_by_bm25(seeded):
    hits = _search(seeded, "核心交换机")
    assert len(hits) == 1
    assert hits[0]["text"].startswith("本项目核心交换机")
    assert hits[0]["score"] > 0                              # score = -bm25


def test_match_multiple_terms_all_must_hit(seeded):
    assert len(_search(seeded, "核心交换机 S12700E")) == 1    # AND 语义
    assert _search(seeded, "核心交换机 10Gbps") == []         # 两词不同块 → 交集空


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
