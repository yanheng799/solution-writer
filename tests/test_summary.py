"""章节摘要与 rollup 压缩测试（docs/m2-design.md §11.3/§11.4；FakeModel 零网络）。"""

import asyncio
import hashlib

from agentscope.message import TextBlock
from agentscope.model._model_response import ChatResponse

from solution_writer.repositories.chapters import ChaptersRepo, RollupsRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.summary import (
    build_summaries_block,
    hard_truncate_summaries,
    regenerate_summary,
)
from tests.fakes_model import FakeModel


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


class _BrokenModel(FakeModel):
    """类级重写 __call__ 才能真正让模型调用抛错（审查发现 3：
    对实例赋值 fake.__call__ 不影响 fake(...) 的特殊方法查找）。"""

    async def __call__(self, *args, **kwargs):
        raise RuntimeError("model down")


def _seed(make_app, fake_model, summaries=None, budget=3600):
    app = make_app(model_factory=lambda purpose: fake_model,
                   dashscope_api_key="ds-tok", context_summary_budget=budget)
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    repo = ChaptersRepo(ctx.db)
    ids = repo.bulk_create(pid, [
        {"order_index": i, "title": f"章{i}", "level": 1}
        for i in range(1, (len(summaries) if summaries else 0) + 2)])
    for cid, s in zip(ids, summaries or []):
        repo.update(cid, content_md=f"# 正文{cid[:4]}", summary=s,
                    summary_source_hash="old-hash", status="confirmed")
    return ctx, pid, ids


def test_regenerate_summary_stores_text_and_hash(make_app):
    fake = FakeModel(script=[_resp("结论：采用双机热备。")])
    ctx, _pid, ids = _seed(make_app, fake)
    repo = ChaptersRepo(ctx.db)
    repo.update(ids[0], content_md="# 正文\n双机热备方案。")
    chapter = repo.get(ids[0])
    stale = asyncio.run(regenerate_summary(ctx, chapter))
    assert stale is False
    row = repo.get(ids[0])
    assert row["summary"] == "结论：采用双机热备。"
    assert row["summary_source_hash"] == hashlib.sha256(
        "# 正文\n双机热备方案。".encode()).hexdigest()
    assert len(fake.calls) == 1


def test_regenerate_summary_truncates_to_300_chars(make_app):
    fake = FakeModel(script=[_resp("字" * 500)])
    ctx, _pid, ids = _seed(make_app, fake)
    chapter = ChaptersRepo(ctx.db).get(ids[0])
    asyncio.run(regenerate_summary(ctx, chapter))
    assert len(ChaptersRepo(ctx.db).get(ids[0])["summary"]) == 300


def test_regenerate_summary_invalidates_rollups_from_chapter(make_app):
    fake = FakeModel(script=[_resp("结论：新。")])
    ctx, pid, ids = _seed(make_app, fake, summaries=["旧摘要一", "旧摘要二"])
    RollupsRepo(ctx.db).put(pid, 1, "缓存1", [ids[0]])
    RollupsRepo(ctx.db).put(pid, 2, "缓存2", ids[:2])
    chapter = ChaptersRepo(ctx.db).get(ids[1])          # order_index=2
    asyncio.run(regenerate_summary(ctx, chapter))
    assert RollupsRepo(ctx.db).get(pid, 1) is not None   # upto < 2 保留
    assert RollupsRepo(ctx.db).get(pid, 2) is None       # upto >= 2 失效


def test_regenerate_summary_failure_keeps_old_and_marks_stale(make_app):
    fake = _BrokenModel(script=[])
    ctx, _pid, ids = _seed(make_app, fake, summaries=["旧摘要"])
    repo = ChaptersRepo(ctx.db)
    chapter = repo.get(ids[0])
    stale = asyncio.run(regenerate_summary(ctx, chapter))
    assert stale is True
    row = repo.get(ids[0])
    assert row["summary"] == "旧摘要" and row["summary_source_hash"] == "old-hash"


def test_summaries_block_within_budget_no_model_call(make_app):
    fake = FakeModel(script=[])
    ctx, pid, _ids = _seed(make_app, fake, summaries=["摘要一", "摘要二"])
    text = asyncio.run(build_summaries_block(ctx, pid, 2))
    assert text == "摘要一\n摘要二"
    assert fake.calls == []


def test_summaries_block_rollup_cache_hit_zero_model(make_app):
    fake = FakeModel(script=[])
    ctx, pid, ids = _seed(make_app, fake, summaries=["长" * 100, "长" * 100], budget=50)
    RollupsRepo(ctx.db).put(pid, 2, "压缩缓存", ids)
    text = asyncio.run(build_summaries_block(ctx, pid, 2))
    assert text == "压缩缓存"
    assert fake.calls == []


def test_summaries_block_compress_and_cache_write(make_app):
    fake = FakeModel(script=[_resp("压缩后的摘要")])
    ctx, pid, ids = _seed(make_app, fake, summaries=["长" * 100, "长" * 100], budget=50)
    text = asyncio.run(build_summaries_block(ctx, pid, 2))
    assert text == "压缩后的摘要"
    assert len(fake.calls) == 1
    cached = RollupsRepo(ctx.db).get(pid, 2)
    assert cached["content"] == "压缩后的摘要"
    import json
    assert json.loads(cached["source_chapter_ids"]) == ids[:2]  # 仅含有摘要的前 2 章


def test_summaries_block_still_over_hard_truncates_recent(make_app):
    # 压缩产物仍超预算 → 硬截断原始序列，保留最近章；且不写无效缓存（审查发现 5）
    fake = FakeModel(script=[_resp("压" * 200)])
    ctx, pid, _ids = _seed(make_app, fake,
                           summaries=["早" * 60, "中" * 60, "近" * 30], budget=50)
    text = asyncio.run(build_summaries_block(ctx, pid, 3))
    assert text == "近" * 30
    assert "早" not in text
    assert RollupsRepo(ctx.db).get(pid, 3) is None


def test_hard_truncate_keeps_most_recent():
    entries = [(1, "a" * 40), (2, "b" * 40), (3, "c" * 20)]
    text, dropped = hard_truncate_summaries(entries, 70)
    assert text == "b" * 40 + "\n" + "c" * 20
    assert dropped == 1


def test_hard_truncate_single_over_budget_entry_kept():
    text, dropped = hard_truncate_summaries([(1, "x" * 100)], 50)
    assert text == "x" * 100 and dropped == 0   # 至少保留最近一章


def test_assemble_writing_context_blocks(make_app):
    from solution_writer.repositories.params import ParamsRepo
    from solution_writer.services.context import assemble_writing_context

    fake = FakeModel(script=[])
    ctx, pid, ids = _seed(make_app, fake, summaries=["前章摘要"])
    repo = ChaptersRepo(ctx.db)
    repo.update(ids[1], outline_note="本章写网络架构", target_chars=2600)
    ParamsRepo(ctx.db).bulk_insert_candidates(pid, [
        {"canonical_name": "工期", "unit": "天", "value": "90"}])
    ParamsRepo(ctx.db).accept_all_candidates(pid)
    chapter = repo.get(ids[1])
    blocks = asyncio.run(assemble_writing_context(ctx, pid, chapter))
    assert "章1" in blocks["outline_toc"]
    assert "本章写网络架构" in blocks["outline_toc"]     # 审查发现 1：目录须带章节要点
    assert blocks["chapter_block"].startswith("章2")
    assert "网络架构" in blocks["chapter_block"]
    assert "工期：90 天" in blocks["params_block"]
    assert blocks["summaries"] == "前章摘要"
    assert blocks["experience_block"] == ""
    assert blocks["target_chars"] == 2600