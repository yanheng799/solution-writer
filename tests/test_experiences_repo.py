"""切片 6 仓储测试：经验召回（FTS/LIKE 回退/排序/global 限流）、去重读写、
经验 run 轻任务口径（不计在途，恢复仍中断）。docs/m2-design.md §12.3/§12.4。
"""
import pytest

from solution_writer.db import init_db
from solution_writer.repositories.experiences import ExperiencesRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.writing_recovery import reconcile_writing_on_startup


@pytest.fixture()
def db(tmp_path):
    return init_db(tmp_path / "data" / "exp.db")


@pytest.fixture()
def pid(db):
    return ProjectRepo(db).create("P")["id"]


def _ins(db, pid, content, *, scope="project", category="preference",
         source="edit", adopt=1):
    row = ExperiencesRepo(db).insert(
        scope=scope, category=category, content=content, source=source,
        project_id=pid if scope == "project" else None)
    if adopt > 1:
        db.conn().execute("UPDATE experiences SET adopt_count = ? WHERE id = ?",
                          (adopt, row["id"]))
    return row["id"]


# ── 召回 ──────────────────────────────────────────────


def test_recall_project_first_then_global_ordered_by_adopt(db, pid):
    repo = ExperiencesRepo(db)
    g = _ins(db, pid, "全局经验须标注单位", scope="global", source="review", adopt=9)
    p_low = _ins(db, pid, "项目经验须标注单位", adopt=1)
    p_high = _ins(db, pid, "项目高频须标注单位", adopt=5)
    got = repo.recall(pid, ["preference", "structure"], ["标注单位"])
    # 项目级 2 条 <3 → 全局补足；项目优先、同级 adopt_count 降序
    assert [r["id"] for r in got] == [p_high, p_low, g]


def test_recall_global_suppressed_when_project_ge_3(db, pid):
    repo = ExperiencesRepo(db)
    _ins(db, pid, "全局经验须标注单位", scope="global", source="review", adopt=9)
    pids = [_ins(db, pid, f"项目{i}须标注单位") for i in range(3)]
    got = repo.recall(pid, ["preference"], ["标注单位"])
    assert {r["id"] for r in got} == set(pids)          # 项目 ≥3 → 不注入全局


def test_recall_global_source_whitelist(db, pid):
    repo = ExperiencesRepo(db)
    bad = _ins(db, pid, "个人修改须标注单位", scope="global", source="edit", adopt=9)
    ok = _ins(db, pid, "评审共性须标注单位", scope="global", source="review")
    got = repo.recall(pid, ["preference"], ["标注单位"])
    assert [r["id"] for r in got] == [ok] and bad not in [r["id"] for r in got]


def test_recall_category_filter_and_limit(db, pid):
    repo = ExperiencesRepo(db)
    pref = _ins(db, pid, "偏好须标注单位", category="preference")
    _ins(db, pid, "评审须标注单位", category="review", source="review")
    got = repo.recall(pid, ["preference"], ["标注单位"])
    assert [r["id"] for r in got] == [pref]
    many = [_ins(db, pid, f"偏好{i}须标注单位") for i in range(6)]
    got = repo.recall(pid, ["preference"], ["标注单位"])
    assert len(got) == 5 and pref in [r["id"] for r in got]
    assert set(many) - {r["id"] for r in got}          # top-5 截断


def test_recall_like_fallback_when_fts_empty(db, pid):
    repo = ExperiencesRepo(db)
    e = _ins(db, pid, "表格须显式标注单位")
    db.conn().execute("DELETE FROM experiences_fts")   # FTS 无命中 → LIKE 回退
    got = repo.recall(pid, ["preference"], ["标注单位"])
    assert [r["id"] for r in got] == [e]


def test_recall_no_words_returns_by_rank(db, pid):
    repo = ExperiencesRepo(db)
    low = _ins(db, pid, "甲条目", adopt=1)
    high = _ins(db, pid, "乙条目", adopt=3)
    got = repo.recall(pid, ["preference"], [])
    assert [r["id"] for r in got] == [high, low]


def test_recall_isolated_across_projects(db, pid):
    repo = ExperiencesRepo(db)
    other = ProjectRepo(db).create("Q")["id"]
    mine = _ins(db, pid, "本项目须标注单位")
    _ins(db, other, "他项目须标注单位")
    got = repo.recall(pid, ["preference"], ["标注单位"])
    assert [r["id"] for r in got] == [mine]


# ── 去重读写 ──────────────────────────────────────────


def test_bump_adopt_and_merge_into(db, pid):
    repo = ExperiencesRepo(db)
    e = _ins(db, pid, "表格须标注单位")
    repo.bump_adopt(e)
    assert repo.get(e)["adopt_count"] == 2
    repo.merge_into(e, "表格须显式标注单位并保留出处", add_count=2)
    row = repo.get(e)
    assert row["content"] == "表格须显式标注单位并保留出处"
    assert row["adopt_count"] == 4                     # 2 + 2
    # FTS 同步（UPDATE 触发器）：新词可召回、旧词不再命中
    assert [r["id"] for r in repo.recall(pid, ["preference"], ["保留出处"])] == [e]
    assert repo.recall(pid, ["preference"], ["表格须标注"]) == []


def test_list_for_dedup_project_plus_global(db, pid):
    repo = ExperiencesRepo(db)
    other = ProjectRepo(db).create("Q")["id"]
    p = _ins(db, pid, "项目条目")
    g = _ins(db, pid, "全局条目", scope="global", source="review")
    _ins(db, other, "他项目条目")
    got = {r["id"] for r in repo.list_for_dedup(pid)}
    assert got == {p, g}


# ── 经验 run 轻任务口径（裁决 1）──────────────────────


def test_experience_run_not_counted_as_running(db, pid):
    repo = RunsRepo(db)
    exp = repo.create(pid, "experience")
    assert repo.find_running(pid) == []                # 门禁不计轻任务
    assert repo.try_create(pid, "chapter") is not None  # 提炼在途仍可受理写作
    assert exp["id"] in [r["id"] for r in repo.list_running()]  # 恢复视角仍可见


def test_heavy_run_still_blocks_try_create(db, pid):
    repo = RunsRepo(db)
    repo.create(pid, "experience")
    repo.create(pid, "chapter")
    assert repo.try_create(pid, "outline") is None


def test_recovery_interrupts_experience_run(db, pid, tmp_path):
    from solution_writer.app_context import AppContext
    from solution_writer.config import Settings
    repo = RunsRepo(db)
    exp = repo.create(pid, "experience")
    settings = Settings(data_dir=tmp_path / "data", _env_file=None,
                        mineru_api_token="", dashscope_api_key="")
    ctx = AppContext(db=db, settings=settings,
                     parser_provider_factory=lambda: None,
                     model_factory=lambda purpose: None)
    reconcile_writing_on_startup(ctx)
    row = repo.get(exp["id"])
    assert row["status"] == "failed" and row["error_code"] == "interrupted"


def test_latest_succeeded_for_chapter(db, pid):
    import json
    repo = RunsRepo(db)
    from tests.test_repositories_m2 import _chapter
    c1 = _chapter(db, pid, order=1)
    c2 = _chapter(db, pid, order=2)
    r1 = repo.create(pid, "chapter", chapter_id=c1,
                     meta_json=json.dumps({"rewrite_instruction": "旧"}))
    repo.mark_finished(r1["id"], "succeeded")
    r2 = repo.create(pid, "chapter", chapter_id=c1,
                     meta_json=json.dumps({"rewrite_instruction": "新"}))
    repo.mark_finished(r2["id"], "succeeded")
    r3 = repo.create(pid, "chapter", chapter_id=c2)
    repo.mark_finished(r3["id"], "succeeded")
    r4 = repo.create(pid, "chapter", chapter_id=c1)   # running 不算
    assert repo.latest_succeeded_for_chapter(pid, c1)["id"] == r2["id"]
    assert repo.latest_succeeded_for_chapter(pid, c2)["id"] == r3["id"]
    repo.mark_finished(r4["id"], "failed")
    assert repo.latest_succeeded_for_chapter(pid, c1)["id"] == r2["id"]