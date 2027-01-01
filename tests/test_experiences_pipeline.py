"""切片 6 提炼编排测试（docs/m2-design.md §12.1/§12.3；裁决 1/2/5/8/9）。"""
import asyncio
import json

import pytest
from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse

from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.experiences import ExperiencesRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.experiences import (
    run_experience_distill,
    store_experiences,
    trigger_chapter_distill,
    trigger_template_anchors,
)
from tests.fakes_model import FakeModel


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


def _setup(make_app, fake=None, **overrides):
    kw = {"dashscope_api_key": "ds-tok"}
    kw.update(overrides)
    app = make_app(model_factory=lambda purpose: fake, **kw)
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    return ctx, pid


def _chapter(ctx, pid, content="正文", issues="[]"):
    cid = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": 1, "title": "总体设计", "level": 1}])[0]
    ChaptersRepo(ctx.db).update(cid, content_md=content, review_issues_json=issues,
                                status="confirmed")
    return ChaptersRepo(ctx.db).get(cid)


def _drain(ctx, pid, q):
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    return events


# ── store_experiences：去重 / 合并 / 新增 ─────────────


def test_store_exact_dedup_bumps_adopt(make_app):
    ctx, pid = _setup(make_app)
    repo = ExperiencesRepo(ctx.db)
    e = repo.insert(scope="project", category="preference", content="表格须标注单位",
                    source="edit", project_id=pid)
    created, merged = asyncio.run(store_experiences(
        ctx, pid, [{"category": "preference", "content": "表格须标注单位！",
                    "scope": "project"}], source="edit"))
    assert (created, merged) == (0, 0)
    assert repo.get(e["id"])["adopt_count"] == 2


def test_store_merge_keeps_id_and_sums_adopt(make_app):
    fake = FakeModel(script=[_resp('{"merges":[{"id":1,"content":"合并后文本"}]}')])
    ctx, pid = _setup(make_app, fake)
    repo = ExperiencesRepo(ctx.db)
    e = repo.insert(scope="project", category="preference", content="表格须标注单位",
                    source="edit", project_id=pid)
    created, merged = asyncio.run(store_experiences(
        ctx, pid, [{"category": "preference", "content": "表格须标注单位哦",
                    "scope": "project"}], source="edit"))
    assert (created, merged) == (0, 1)
    row = repo.get(e["id"])
    assert row["content"] == "合并后文本" and row["adopt_count"] == 2
    assert len(fake.calls) == 1                          # 每章 ≤1 次合并调用


def test_store_merge_failure_inserts_all(make_app):
    fake = FakeModel(script=[RuntimeError("merge down")])
    ctx, pid = _setup(make_app, fake)
    repo = ExperiencesRepo(ctx.db)
    repo.insert(scope="project", category="preference", content="表格须标注单位",
                source="edit", project_id=pid)
    created, merged = asyncio.run(store_experiences(
        ctx, pid, [{"category": "preference", "content": "表格须标注单位哦",
                    "scope": "project"}], source="edit"))
    assert (created, merged) == (1, 0)                   # 宁多勿漏
    assert len(repo.list_by_project(pid)) == 2


def test_store_new_and_intra_batch_dedup(make_app):
    ctx, pid = _setup(make_app)
    created, merged = asyncio.run(store_experiences(
        ctx, pid, [
            {"category": "preference", "content": "图片须有编号", "scope": "project"},
            {"category": "preference", "content": "图片须有编号！", "scope": "project"},
            {"category": "structure", "content": "小节须有结论", "scope": "global"},
        ], source="review"))
    assert (created, merged) == (2, 0)
    rows = ExperiencesRepo(ctx.db).list_for_dedup(pid)   # 含 global（project_id 为空）
    by_content = {r["content"]: r for r in rows}
    assert by_content["图片须有编号"]["adopt_count"] == 2
    assert by_content["小节须有结论"]["scope"] == "global"


def test_store_write_time_recheck_dedups_concurrent_insert(make_app, monkeypatch):
    """并发提炼：分类快照没看到、落地前已被别的 run 插入 → 写库时再判一次，改为 adopt+1。"""
    ctx, pid = _setup(make_app)
    repo = ExperiencesRepo(ctx.db)
    target = repo.insert(scope="project", category="preference",
                         content="表格须显式标注单位", source="edit", project_id=pid)
    calls = {"n": 0}

    def fake_list(self, project_id):                     # 首次=分类快照，其后=并发 run 已插入
        calls["n"] += 1
        return [] if calls["n"] == 1 else [repo.get(target["id"])]

    monkeypatch.setattr(ExperiencesRepo, "list_for_dedup", fake_list)
    created, merged = asyncio.run(store_experiences(
        ctx, pid, [{"category": "preference", "content": "表格须显式标注单位",
                    "scope": "project"}], source="edit"))
    assert (created, merged) == (0, 0)                   # 不再重复插入
    assert repo.get(target["id"])["adopt_count"] == 2    # 改为采纳 +1
    assert len(repo.list_by_project(pid)) == 1


def test_store_failure_rolls_back_all_writes(make_app, monkeypatch):
    """落库多语句同一事务：中途失败不得留下已提交的部分写入。"""
    ctx, pid = _setup(make_app)
    repo = ExperiencesRepo(ctx.db)
    repo.insert(scope="project", category="preference", content="既有条目甲",
                source="edit", project_id=pid)
    real_insert = ExperiencesRepo.insert
    state = {"n": 0}

    def flaky_insert(self, **kwargs):
        state["n"] += 1
        if state["n"] == 2:
            raise RuntimeError("写入失败")
        return real_insert(self, **kwargs)

    monkeypatch.setattr(ExperiencesRepo, "insert", flaky_insert)
    with pytest.raises(RuntimeError):
        asyncio.run(store_experiences(
            ctx, pid, [
                {"category": "preference", "content": "图片须有编号", "scope": "project"},
                {"category": "structure", "content": "小节须有结论", "scope": "project"},
            ], source="review"))
    assert [r["content"] for r in repo.list_by_project(pid)] == ["既有条目甲"]


# ── run_experience_distill ────────────────────────────


def _distill_run(ctx, pid, **meta_over):
    meta = {"action": "edit", "title": "总体设计", "body": "diff",
            "allowed_categories": ["preference", "structure"], "source": "edit",
            "chapter_id": None, "max_items": 3}
    meta.update(meta_over)
    return RunsRepo(ctx.db).create(pid, "experience",
                                   meta_json=json.dumps(meta, ensure_ascii=False))


def test_run_distill_success_publishes_event(make_app):
    fake = FakeModel(script=[_resp(json.dumps({"experiences": [
        {"category": "preference", "content": "表格须标注单位"},
        {"category": "structure", "content": "小节须有结论"}]}, ensure_ascii=False))])
    ctx, pid = _setup(make_app, fake)
    run = _distill_run(ctx, pid)
    q = subscribe(ctx, pid)
    asyncio.run(run_experience_distill(ctx, pid, run["id"]))
    events = _drain(ctx, pid, q)
    assert ("experience.distilled",
            {"run_id": run["id"], "created": 2, "merged": 0,
             "scope": "project"}) in events
    row = RunsRepo(ctx.db).get(run["id"])
    assert row["status"] == "succeeded"
    assert json.loads(row["meta_json"])["created"] == 2
    assert len(ExperiencesRepo(ctx.db).list_by_project(pid)) == 2


def test_run_distill_failure_logs_only(make_app):
    fake = FakeModel(script=[RuntimeError("model down")])
    ctx, pid = _setup(make_app, fake)
    run = _distill_run(ctx, pid)
    q = subscribe(ctx, pid)
    asyncio.run(run_experience_distill(ctx, pid, run["id"]))
    assert _drain(ctx, pid, q) == []                     # 失败不发 SSE（裁决 9）
    row = RunsRepo(ctx.db).get(run["id"])
    assert row["status"] == "failed" and row["error_code"] == "model_error"
    assert ExperiencesRepo(ctx.db).list_by_project(pid) == []


def test_run_distill_unparseable_output_succeeds_zero(make_app):
    fake = FakeModel(script=[_resp("不是 JSON")])
    ctx, pid = _setup(make_app, fake)
    run = _distill_run(ctx, pid)
    asyncio.run(run_experience_distill(ctx, pid, run["id"]))
    row = RunsRepo(ctx.db).get(run["id"])
    assert row["status"] == "succeeded"
    assert json.loads(row["meta_json"])["created"] == 0


# ── trigger_chapter_distill：动作分流（裁决 2）────────


def test_trigger_edit_priority_over_rewrite(make_app):
    ctx, pid = _setup(make_app)
    ch = _chapter(ctx, pid, content="新稿")
    run = RunsRepo(ctx.db).create(pid, "chapter", chapter_id=ch["id"],
                                  meta_json=json.dumps({"rewrite_instruction": "改短"}))
    RunsRepo(ctx.db).mark_finished(run["id"], "succeeded")
    got = trigger_chapter_distill(ctx, pid, ch, edited_old_content="旧稿")
    meta = json.loads(got["meta_json"])
    assert got["kind"] == "experience"
    assert meta["action"] == "edit" and meta["source"] == "edit"
    assert "旧稿" in meta["body"] and "新稿" in meta["body"]


def test_trigger_rewrite_from_run_meta(make_app):
    ctx, pid = _setup(make_app)
    ch = _chapter(ctx, pid, content="重写后正文")
    ChaptersRepo(ctx.db).add_review(ch["id"], 0, "[]", "重写前正文")
    run = RunsRepo(ctx.db).create(pid, "chapter", chapter_id=ch["id"],
                                  meta_json=json.dumps({"rewrite_instruction": "压缩篇幅"},
                                                       ensure_ascii=False))
    RunsRepo(ctx.db).mark_finished(run["id"], "succeeded")
    got = trigger_chapter_distill(ctx, pid, ch)
    meta = json.loads(got["meta_json"])
    assert meta["action"] == "rewrite" and meta["source"] == "rewrite"
    assert "压缩篇幅" in meta["body"] and "重写前正文" in meta["body"]
    assert meta["allowed_categories"] == ["preference", "structure"]


def test_trigger_review_issues(make_app):
    ctx, pid = _setup(make_app)
    issues = [{"severity": "high", "type": "param", "quote": "90", "suggestion": "改 120"}]
    ch = _chapter(ctx, pid, issues=json.dumps(issues, ensure_ascii=False))
    got = trigger_chapter_distill(ctx, pid, ch)
    meta = json.loads(got["meta_json"])
    assert meta["action"] == "review" and meta["source"] == "review"
    assert meta["allowed_categories"] == ["review"]
    assert "改 120" in meta["body"] and "quote" not in meta["body"]


def test_trigger_none_when_no_action_or_no_key(make_app):
    ctx, pid = _setup(make_app)
    ch = _chapter(ctx, pid)
    assert trigger_chapter_distill(ctx, pid, ch) is None
    ctx2, pid2 = _setup(make_app, dashscope_api_key="")
    ch2 = _chapter(ctx2, pid2, issues='[{"severity":"high"}]')
    assert trigger_chapter_distill(ctx2, pid2, ch2) is None


# ── 模板锚点（裁决 8）─────────────────────────────────


def _template(ctx, pid, tmp_path, md="# 模板\n风格正文"):
    dest = tmp_path / "tpl.md"
    dest.write_text(md, encoding="utf-8")
    FileRepo(ctx.db).create(file_id="tpl", project_id=pid, category="template",
                            original_filename="tpl.docx", stored_path=str(dest),
                            file_size=1, mime_type="application/msword")
    FileRepo(ctx.db).update("tpl", parse_status="completed", markdown_path=str(dest))


def test_template_anchors_once_and_requires_template(make_app, tmp_path):
    ctx, pid = _setup(make_app)
    assert trigger_template_anchors(ctx, pid) is None    # 无模板 → 不触发
    _template(ctx, pid, tmp_path)
    run = trigger_template_anchors(ctx, pid)
    meta = json.loads(run["meta_json"])
    assert meta["action"] == "template" and meta["source"] == "template"
    assert meta["max_items"] == 5 and "风格正文" in meta["body"]
    ExperiencesRepo(ctx.db).insert(scope="project", category="preference",
                                   content="已有锚点", source="template",
                                   project_id=pid)
    assert trigger_template_anchors(ctx, pid) is None    # 一次性


def test_template_distill_forces_project_cap5(make_app, tmp_path):
    items = [{"category": "preference", "content": f"风格规律{i}", "scope": "global"}
             for i in range(6)]
    fake = FakeModel(script=[_resp(json.dumps({"experiences": items},
                                              ensure_ascii=False))])
    ctx, pid = _setup(make_app, fake)
    _template(ctx, pid, tmp_path)
    run = trigger_template_anchors(ctx, pid)
    asyncio.run(run_experience_distill(ctx, pid, run["id"]))
    rows = ExperiencesRepo(ctx.db).list_by_project(pid)
    assert len(rows) == 5                                # ≤5 条
    assert all(r["scope"] == "project" and r["source"] == "template" for r in rows)


def test_template_anchors_skips_bad_encoding(make_app, tmp_path):
    """模板 md 非 UTF-8：解码失败不得冒泡（提炼失败不影响确认）。"""
    ctx, pid = _setup(make_app)
    dest = tmp_path / "bad.md"
    dest.write_bytes(b"\xff\xfe\x00bad")
    FileRepo(ctx.db).create(file_id="tpl", project_id=pid, category="template",
                            original_filename="bad.docx", stored_path=str(dest),
                            file_size=5, mime_type="application/msword")
    FileRepo(ctx.db).update("tpl", parse_status="completed", markdown_path=str(dest))
    assert trigger_template_anchors(ctx, pid) is None    # 跳过而非抛出