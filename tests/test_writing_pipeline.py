"""写作流水线编排测试（docs/m2-design.md §11.1/§11.5/§11.6；FakeModel 零网络）。"""

import asyncio
import hashlib
import json

from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse, FinishedReason

from solution_writer.events import subscribe, unsubscribe
from solution_writer.repositories.chapters import ChaptersRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.writing import (
    accept_chapter_generate,
    run_chapter_generate,
)
from tests.fakes_model import FakeModel, stream_script


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


_ISSUE = {"severity": "high", "type": "param", "quote": "90", "suggestion": "改 120"}


def _setup(make_app, fake, stage="writing", n_chapters=2, **overrides):
    app = make_app(model_factory=lambda purpose: fake,
                   dashscope_api_key="ds-tok", **overrides)
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    ProjectRepo(ctx.db).set_stage(pid, stage)
    ids = ChaptersRepo(ctx.db).bulk_create(pid, [
        {"order_index": i, "title": f"章{i}", "level": 1, "outline_note": "要点"}
        for i in range(1, n_chapters + 1)])
    return ctx, pid, ids


def _accept(ctx, pid, cid, **kw):
    return accept_chapter_generate(ctx.db, pid, cid, **kw)


async def _drive(ctx, pid, cid, run_id):
    q = subscribe(ctx, pid)
    await run_chapter_generate(ctx, pid, cid, run_id)
    events = []
    while not q.empty():
        events.append(q.get_nowait())
    unsubscribe(ctx, pid, q)
    return events


def _run_pipeline(ctx, pid, cid, **accept_kw):
    accepted = _accept(ctx, pid, cid, **accept_kw)
    assert accepted is not None
    events = asyncio.run(_drive(ctx, pid, cid, accepted["run"]["id"]))
    return accepted["run"]["id"], events


# ------------------------------------------------------------ 受理事务


def test_accept_sets_writing_clears_reviews_and_stores_meta(make_app):
    fake = FakeModel(script=[])
    ctx, pid, ids = _setup(make_app, fake)
    repo = ChaptersRepo(ctx.db)
    repo.add_review(ids[0], 0, "[]", "旧稿")
    repo.update(ids[0], error_code="model_error", error_message="旧错误", truncated=1,
                review_issues_json='[{"severity":"high"}]',
                summary="旧摘要", summary_source_hash="old")
    accepted = _accept(ctx, pid, ids[0], target_chars=1234,
                       rewrite_instruction="压缩篇幅")
    run = accepted["run"]
    assert run["kind"] == "chapter" and run["chapter_id"] == ids[0]
    assert json.loads(run["meta_json"])["rewrite_instruction"] == "压缩篇幅"
    row = repo.get(ids[0])
    assert row["status"] == "writing" and row["target_chars"] == 1234
    assert row["error_code"] is None and row["truncated"] == 0
    assert repo.list_reviews(ids[0]) == []
    assert row["review_issues_json"] == "[]"           # 列表派生字段与 reviews 同步
    assert row["summary"] == "" and row["summary_source_hash"] is None
    assert accepted["stage_changed"] is False


def test_accept_busy_returns_none_and_completed_stage_migrates(make_app):
    fake = FakeModel(script=[])
    ctx, pid, ids = _setup(make_app, fake, stage="completed")
    accepted = _accept(ctx, pid, ids[0])
    assert accepted["stage_changed"] is True
    assert ProjectRepo(ctx.db).get_stage(pid) == "writing"
    assert _accept(ctx, pid, ids[1]) is None                 # 在途拒绝


# ------------------------------------------------------------ 正常链


def test_pipeline_happy_path_events_and_state(make_app):
    fake = FakeModel(script=[_resp("# 章1\n正文内容"), _resp('{"issues":[]}'),
                             _resp("结论：摘要。")])
    ctx, pid, ids = _setup(make_app, fake)
    run_id, events = _run_pipeline(ctx, pid, ids[0])
    names = [e for e, _ in events]
    assert names == ["chapter.started", "chapter.delta", "chapter.review",
                     "chapter.awaiting_confirm"]
    assert events[0][1]["title"] == "章1" and events[0][1]["order_index"] == 1
    assert events[1][1]["delta"] == "# 章1\n正文内容"
    assert events[2][1] == {"chapter_id": ids[0], "round": 0, "issue_count": 0}
    final = events[3][1]
    assert final["issues"] == [] and final["truncated"] is False
    assert final["summary_stale"] is False
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["status"] == "awaiting_confirm"
    assert row["content_md"] == "# 章1\n正文内容"
    assert row["summary"] == "结论：摘要。"
    assert row["summary_source_hash"] == hashlib.sha256(
        "# 章1\n正文内容".encode()).hexdigest()
    run = RunsRepo(ctx.db).get(run_id)
    assert run["status"] == "succeeded"
    meta = json.loads(run["meta_json"])
    assert meta["rounds"] == 1 and meta["rewrites"] == 0 and meta["issue_count"] == 0
    assert len(fake.calls) == 3                              # 写作+评审+摘要


def test_pipeline_one_rewrite_round(make_app):
    fake = FakeModel(script=[_resp("v1"), _resp(json.dumps({"issues": [_ISSUE]})),
                             _resp("v2"), _resp('{"issues":[]}'), _resp("摘要")])
    ctx, pid, ids = _setup(make_app, fake)
    run_id, events = _run_pipeline(ctx, pid, ids[0])
    reviews = ChaptersRepo(ctx.db).list_reviews(ids[0])
    assert [r["round"] for r in reviews] == [0, 1]
    assert [r["applied"] for r in reviews] == [1, 0]
    assert reviews[0]["revised_md"] == "v1" and reviews[1]["revised_md"] == "v2"
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["content_md"] == "v2" and row["review_issues_json"] == "[]"
    meta = json.loads(RunsRepo(ctx.db).get(run_id)["meta_json"])
    assert meta["rewrites"] == 1 and meta["rounds"] == 2
    assert [p["round"] for e, p in events if e == "chapter.review"] == [0, 1]
    assert len(fake.calls) == 5


def test_pipeline_rewrite_cap_stops_with_issues(make_app):
    issues_json = json.dumps({"issues": [_ISSUE]})
    fake = FakeModel(script=[_resp("v1"), _resp(issues_json), _resp("v2"),
                             _resp(issues_json), _resp("v3"), _resp(issues_json),
                             _resp("摘要")])
    ctx, pid, ids = _setup(make_app, fake)
    run_id, _events = _run_pipeline(ctx, pid, ids[0])
    reviews = ChaptersRepo(ctx.db).list_reviews(ids[0])
    assert len(reviews) == 3 and [r["applied"] for r in reviews] == [1, 1, 0]
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["status"] == "awaiting_confirm"               # 有 issues 不阻断
    assert json.loads(row["review_issues_json"]) == [_ISSUE]
    meta = json.loads(RunsRepo(ctx.db).get(run_id)["meta_json"])
    assert meta["rewrites"] == 2 and meta["rounds"] == 3 and meta["issue_count"] == 1


def test_pipeline_review_parse_failure_stops_rewrites(make_app):
    fake = FakeModel(script=[_resp("v1"), _resp("不是 JSON"), _resp("摘要")])
    ctx, pid, ids = _setup(make_app, fake)
    _run_id, _events = _run_pipeline(ctx, pid, ids[0])
    reviews = ChaptersRepo(ctx.db).list_reviews(ids[0])
    assert len(reviews) == 1 and reviews[0]["applied"] == 0
    issues = json.loads(reviews[0]["issues_json"])
    assert issues == [{"severity": "medium", "type": "structure",
                       "quote": "", "suggestion": "评审输出不可解析"}]
    assert ChaptersRepo(ctx.db).get(ids[0])["status"] == "awaiting_confirm"
    assert len(fake.calls) == 3                              # 不重试评审


# ------------------------------------------------------------ 续写与截断


def test_pipeline_continuations_strip_repeated_heading(make_app):
    fake = FakeModel(script=[
        stream_script(["# 章1\n第一段"], finished_reason=FinishedReason.LENGTH),
        stream_script(["# 章1\n第二段"], finished_reason=FinishedReason.LENGTH),
        stream_script(["第三段"]),
        _resp('{"issues":[]}'), _resp("摘要")])
    ctx, pid, ids = _setup(make_app, fake)
    run_id, events = _run_pipeline(ctx, pid, ids[0])
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["content_md"] == "# 章1\n第一段第二段第三段"
    assert row["truncated"] == 0
    meta = json.loads(RunsRepo(ctx.db).get(run_id)["meta_json"])
    assert meta["continuations"] == 2 and meta["truncated"] is False
    deltas = "".join(p["delta"] for e, p in events if e == "chapter.delta")
    assert deltas == "# 章1\n第一段# 章1\n第二段第三段"      # delta 含原始续写块


def test_pipeline_still_length_after_cap_marks_truncated(make_app):
    fake = FakeModel(script=[
        stream_script(["a"], finished_reason=FinishedReason.LENGTH),
        stream_script(["b"], finished_reason=FinishedReason.LENGTH),
        stream_script(["c"], finished_reason=FinishedReason.LENGTH),
        _resp('{"issues":[]}'), _resp("摘要")])
    ctx, pid, ids = _setup(make_app, fake)
    run_id, events = _run_pipeline(ctx, pid, ids[0])
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["content_md"] == "abc" and row["truncated"] == 1
    assert row["status"] == "awaiting_confirm"               # 截断照常评审摘要
    final = next(p for e, p in events if e == "chapter.awaiting_confirm")
    assert final["truncated"] is True
    meta = json.loads(RunsRepo(ctx.db).get(run_id)["meta_json"])
    assert meta["continuations"] == 2 and meta["truncated"] is True


# ------------------------------------------------------------ 失败路径


def test_pipeline_model_failure_writes_back_partial(make_app):
    fake = FakeModel(script=[_resp("部分正文"), RuntimeError("model down")])
    ctx, pid, ids = _setup(make_app, fake)
    run_id, events = _run_pipeline(ctx, pid, ids[0])
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["status"] == "failed" and row["error_code"] == "model_error"
    assert row["content_md"] == "部分正文"                   # 部分正文写回
    run = RunsRepo(ctx.db).get(run_id)
    assert run["status"] == "failed" and run["error_code"] == "model_error"
    assert json.loads(run["meta_json"])["retryable"] is True
    assert events[-1] == ("chapter.failed", {"chapter_id": ids[0],
                                             "error_code": "model_error",
                                             "retryable": True})


def test_pipeline_stream_failure_writes_back_streamed_text(make_app):
    # §11.1：流式过程中断 → 已推送的增量写回 content_md（不是空正文）
    from agentscope.message import TextBlock

    async def broken():
        yield ChatResponse(content=[TextBlock(type="text", text="半截正文", id="t1")],
                           is_last=False)
        raise RuntimeError("connection lost")

    fake = FakeModel(script=[broken()])
    ctx, pid, ids = _setup(make_app, fake)
    _run_pipeline(ctx, pid, ids[0])
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["status"] == "failed" and row["error_code"] == "model_error"
    assert row["content_md"] == "半截正文"


def test_pipeline_truncates_long_outline_note(make_app):
    # §11.2：本章要点按 300 字截断后进入提示词与评审输入
    fake = FakeModel(script=[_resp("正文"), _resp('{"issues":[]}'), _resp("摘要")])
    ctx, pid, ids = _setup(make_app, fake)
    ChaptersRepo(ctx.db).update(ids[0], outline_note="长" * 400)
    _run_pipeline(ctx, pid, ids[0])
    prompt_text = str(fake.calls[0]["messages"])
    review_text = str(fake.calls[1]["messages"])
    assert "长" * 300 in prompt_text and "长" * 301 not in prompt_text
    assert "长" * 300 in review_text and "长" * 301 not in review_text


def test_pipeline_summary_failure_marks_stale_not_blocked(make_app):
    fake = FakeModel(script=[_resp("正文"), _resp('{"issues":[]}'),
                             RuntimeError("summary down")])
    ctx, pid, ids = _setup(make_app, fake)
    _run_id, events = _run_pipeline(ctx, pid, ids[0])
    row = ChaptersRepo(ctx.db).get(ids[0])
    assert row["status"] == "awaiting_confirm" and not row["summary"]
    final = next(p for e, p in events if e == "chapter.awaiting_confirm")
    assert final["summary_stale"] is True


# ------------------------------------------------------------ 重写意见 / 目标字数


def test_rewrite_instruction_in_prompt_and_meta_kept(make_app):
    fake = FakeModel(script=[_resp("正文"), _resp('{"issues":[]}'), _resp("摘要")])
    ctx, pid, ids = _setup(make_app, fake)
    run_id, _events = _run_pipeline(ctx, pid, ids[0],
                                    rewrite_instruction="压缩到 800 字",
                                    target_chars=800)
    system_text = str(fake.calls[0]["messages"])
    assert "压缩到 800 字" in system_text
    assert "800 字左右" in system_text
    meta = json.loads(RunsRepo(ctx.db).get(run_id)["meta_json"])
    assert meta["rewrite_instruction"] == "压缩到 800 字"    # 终态 meta 保留（切片 6 用）
    assert ChaptersRepo(ctx.db).get(ids[0])["target_chars"] == 800