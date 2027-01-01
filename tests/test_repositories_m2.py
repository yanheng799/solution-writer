"""M2 repositories 测试（docs/m2-design.md §4 职责划分；切片 1 最小方法集）。"""
import sqlite3

import pytest

from solution_writer.db import init_db, new_id
from solution_writer.repositories.chapters import ChaptersRepo, RollupsRepo
from solution_writer.repositories.experiences import ExperiencesRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.outlines import OutlinesRepo
from solution_writer.repositories.params import ParamsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo

T = "2026-12-31T00:00:00Z"


@pytest.fixture()
def db(tmp_path):
    return init_db(tmp_path / "data" / "m2repo.db")


@pytest.fixture()
def pid(db):
    return ProjectRepo(db).create("P")["id"]


def _file(db, pid, fid="f1"):
    return FileRepo(db).create(file_id=fid, project_id=pid,
                               category="project_material", original_filename="需求书.pdf",
                               stored_path="x/需求书.pdf", file_size=1,
                               mime_type="application/pdf")["id"]


def _chapter(db, pid, order=1, status="pending"):
    cid = new_id()
    db.conn().execute(
        "INSERT INTO chapters (id, project_id, order_index, title, level, status,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (cid, pid, order, f"章{order}", 1, status, T, T))
    return cid


# ── ParamsRepo ────────────────────────────────────────


def test_params_bulk_insert_list_order_and_counts(db, pid):
    _file(db, pid)
    ids = ParamsRepo(db).bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"},
        {"canonical_name": "工期", "unit": "天", "value": "120"},
        {"canonical_name": "带宽", "unit": "Gbps", "value": "10"},
    ])
    assert len(ids) == 3
    items = ParamsRepo(db).list_by_project(pid)
    names = [(r["canonical_name"], r["value"]) for r in items]
    # SQLite UTF-8 二进序（非拼音）：工(U+5DE5) < 带(U+5E26)
    # value 亦二进序："120" < "90"（字符 1 < 9）
    assert names == [("工期", "120"), ("工期", "90"), ("带宽", "10")]
    counts = ParamsRepo(db).counts_by_status(pid)
    assert counts == {"candidate": 3, "confirmed": 0, "modified": 0, "rejected": 0}


def test_params_find_suppressed_and_delete_candidates(db, pid):
    _file(db, pid)
    repo = ParamsRepo(db)
    ids = repo.bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"},
        {"canonical_name": "工期", "unit": "天", "value": "120"},
    ])
    repo.update_item(ids[0], status="rejected")
    suppressed = repo.find_suppressed_keys(pid)
    assert ("工期", "天", "90") in suppressed
    assert ("工期", "天", "120") not in suppressed
    deleted = repo.delete_candidates(pid)
    assert deleted == 1                                     # rejected 行保留（§9.4）


def test_params_update_whitelist(db, pid):
    _file(db, pid)
    repo = ParamsRepo(db)
    item_id = repo.bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"}])[0]
    row = repo.update_item(item_id, status="confirmed")
    assert row["status"] == "confirmed"
    with pytest.raises(ValueError):
        repo.update_item(item_id, bogus_field="x")


# ── OutlinesRepo ──────────────────────────────────────


def test_outlines_upsert_single_row(db, pid):
    repo = OutlinesRepo(db)
    repo.upsert(pid, "# 大纲 v1", "draft", 1)
    repo.upsert(pid, "# 大纲 v2", "draft", 2)
    row = repo.get(pid)
    assert row["content_md"] == "# 大纲 v2" and row["version"] == 2
    assert db.conn().execute("SELECT COUNT(*) FROM outlines").fetchone()[0] == 1
    row2 = repo.set_status_version(pid, "confirmed", 3)
    assert row2["status"] == "confirmed" and row2["version"] == 3


def test_outlines_get_missing(db, pid):
    assert OutlinesRepo(db).get(pid) is None


# ── ChaptersRepo / RollupsRepo ────────────────────────


def test_chapters_create_list_get_update(db, pid):
    repo = ChaptersRepo(db)
    ids = repo.bulk_create(pid, [
        {"order_index": 1, "title": "概述", "level": 1, "outline_note": "要点一"},
        {"order_index": 2, "title": "设计", "level": 2, "outline_note": "要点二"},
    ])
    repo.update(ids[0], status="confirmed", summary="结论：…",
                summary_source_hash="abc", truncated=1)
    listing = repo.list_by_project(pid)
    assert [r["order_index"] for r in listing] == [1, 2]
    assert all("content_md" not in r for r in listing)      # §6.3 列表契约：不含正文
    detail = repo.get(ids[0])
    assert detail["status"] == "confirmed" and detail["truncated"] == 1
    assert detail["content_md"] == ""                       # 详情含正文（默认空）
    repo.update(ids[1], content_md="## 设计\n正文")
    assert repo.get(ids[1])["content_md"] == "## 设计\n正文"


def test_reviews_add_list_delete_unique(db, pid):
    repo = ChaptersRepo(db)
    cid = _chapter(db, pid)
    repo.add_review(cid, 0, "[]", "v0", applied=1)
    repo.add_review(cid, 1, '[{"severity": "high"}]', "v1", applied=0)
    reviews = repo.list_reviews(cid)
    assert [r["round"] for r in reviews] == [0, 1]
    with pytest.raises(sqlite3.IntegrityError):
        repo.add_review(cid, 0, "[]", "dup", applied=0)     # UNIQUE (chapter_id, round)
    repo.delete_reviews(cid)
    assert repo.list_reviews(cid) == []


def test_rollups_put_get_invalidate_delete_all(db, pid):
    repo = RollupsRepo(db)
    repo.put(pid, 1, "卷一", ["c1"])
    repo.put(pid, 2, "卷一二", ["c1", "c2"])
    assert repo.get(pid, 2)["content"] == "卷一二"
    assert repo.invalidate_from(pid, 2) == 1                # upto>=2 删
    assert repo.get(pid, 2) is None and repo.get(pid, 1) is not None
    repo.put(pid, 2, "再次", ["c1", "c2"])
    assert repo.delete_all(pid) == 2
    assert repo.get(pid, 1) is None


# ── ExperiencesRepo ───────────────────────────────────


def test_experiences_insert_list_and_cascade(db, pid):
    repo = ExperiencesRepo(db)
    _file(db, pid)
    cid = _chapter(db, pid)
    proj = repo.insert(scope="project", category="preference", content="表格须标注单位",
                       source="edit", project_id=pid, source_chapter_id=cid)
    glob = repo.insert(scope="global", category="review", content="评审先查参数",
                       source="review")
    assert repo.list_by_project(pid)[0]["id"] == proj["id"]
    assert repo.list_global()[0]["id"] == glob["id"]
    assert repo.get(proj["id"])["adopt_count"] == 1
    # 删项目 → 项目级级联消失、global 保留
    ProjectRepo(db).delete(pid)
    assert repo.list_by_project(pid) == []
    assert repo.list_global()[0]["id"] == glob["id"]


# ── RunsRepo ──────────────────────────────────────────


def test_runs_lifecycle(db, pid):
    repo = RunsRepo(db)
    run = repo.create(pid, "chapter", model="qwen-plus")
    assert run["status"] == "running"
    assert repo.find_running(pid)[0]["id"] == run["id"]
    repo.mark_finished(run["id"], "succeeded")
    assert repo.find_running(pid) == []
    assert repo.get(run["id"])["status"] == "succeeded"


def test_runs_chapter_id_set_null_on_chapter_delete(db, pid):
    repo = RunsRepo(db)
    cid = _chapter(db, pid)
    run = repo.create(pid, "chapter", chapter_id=cid)
    ChaptersRepo(db).delete(cid)
    assert repo.get(run["id"])["chapter_id"] is None        # ON DELETE SET NULL


def test_runs_try_create_chapter_meta_and_busy(db, pid):
    # M2-5：try_create 携带 chapter_id/meta_json；在途时第二次返回 None（单事务）
    import json
    repo = RunsRepo(db)
    cid = _chapter(db, pid)
    run = repo.try_create(pid, "chapter", chapter_id=cid,
                          meta_json=json.dumps({"rewrite_instruction": "改短"}))
    assert run["chapter_id"] == cid
    assert json.loads(run["meta_json"])["rewrite_instruction"] == "改短"
    assert repo.try_create(pid, "chapter") is None
    repo.mark_finished(run["id"], "succeeded")
    assert repo.try_create(pid, "outline") is not None


def test_chapters_list_full_counts_and_review_applied(db, pid):
    # M2-5：list_full 含正文供 API 派生；counts 统计；mark_review_applied
    repo = ChaptersRepo(db)
    c1 = _chapter(db, pid, order=1, status="confirmed")
    c2 = _chapter(db, pid, order=2, status="pending")
    repo.update(c1, content_md="# 章1\n正文", summary="摘要")
    rows = repo.list_full(pid)
    assert [r["id"] for r in rows] == [c1, c2]
    assert rows[0]["content_md"] == "# 章1\n正文"
    assert repo.counts(pid) == {"chapters_total": 2, "chapters_confirmed": 1}
    rev = repo.add_review(c2, 0, "[]", "v0", applied=0)
    repo.mark_review_applied(rev["id"])
    assert repo.list_reviews(c2)[0]["applied"] == 1


# ── ProjectsRepo stage ────────────────────────────────


def test_projects_stage_read_write(db, pid):
    repo = ProjectRepo(db)
    assert repo.get_stage(pid) == "materials"
    repo.set_stage(pid, "params_pending")
    assert repo.get_stage(pid) == "params_pending"


def test_params_bulk_insert_roundtrip_declared_fields(db, pid):
    # 审查修复 Important-1：rows 声明的 kind/occurrences/citations_json/note 必须往返
    _file(db, pid)
    repo = ParamsRepo(db)
    ids = repo.bulk_insert_candidates(pid, [
        {"canonical_name": "设备清单", "unit": "", "value": "列: 设备/数量",
         "kind": "table", "occurrences": 3,
         "citations_json": '[{"citation": "[来源: 项目资料/需求书.pdf > 2.1 > #7]"}]',
         "note": "同构表格要点"},
    ])
    row = repo.get(ids[0])
    assert row["kind"] == "table"
    assert row["occurrences"] == 3
    assert "需求书.pdf" in row["citations_json"]
    assert row["note"] == "同构表格要点"
    # 未声明字段仍走默认（切片 2 抽取主路径）
    ids2 = repo.bulk_insert_candidates(pid, [{"canonical_name": "工期", "unit": "天",
                                              "value": "90"}])
    row2 = repo.get(ids2[0])
    assert row2["kind"] == "item" and row2["occurrences"] == 1
    assert row2["citations_json"] == "[]" and row2["note"] == ""
