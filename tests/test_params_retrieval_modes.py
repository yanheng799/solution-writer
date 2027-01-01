"""切片 8：抽取双通道装配（docs/m2-design.md §9.1/D28；裁决 1/2）。

param_retrieval 消费补位：ranked 不建 agentic 工具集；agentic 的 locate_chunk
引用过白名单（端到端）；both 双通道；未知值 → internal_error。
"""
import json

from agentscope.message import TextBlock, ToolCallBlock
from agentscope.model._model_response import ChatResponse
from fastapi.testclient import TestClient

from solution_writer.repositories.chunks import ChunkRepo
from solution_writer.repositories.files import FileRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.repositories.runs import RunsRepo
from solution_writer.services.retrieval_tools import locate_chunk, wrap_search_ranked
from tests.fakes_model import FakeModel

MD = ("# 2.1 网络架构\n\n核心交换机选用 S12700E，工期为 90 天。\n\n"
      "| 设备 | 数量 |\n|---|---|\n| S12700E | 2 |\n")
_TABLE_LINE = MD[: MD.index("| 设备")].count("\n") + 1


def _resp(text):
    return ChatResponse(content=[TextBlock(type="text", text=text)], is_last=True)


def _tool_call(name, input_dict, call_id="t1"):
    return ChatResponse(content=[ToolCallBlock(id=call_id, type="tool_call",
                                               name=name,
                                               input=json.dumps(input_dict))],
                        is_last=False)


def _seed(make_app, fake, mode):
    app = make_app(model_factory=lambda purpose: fake, dashscope_api_key="ds-tok",
                   param_retrieval=mode)
    ctx = app.state.ctx
    pid = ProjectRepo(ctx.db).create("P")["id"]
    fid = FileRepo(ctx.db).create(file_id="f1", project_id=pid,
                                  category="project_material",
                                  original_filename="需求书.pdf",
                                  stored_path="x/需求书.pdf", file_size=1,
                                  mime_type="application/pdf")["id"]
    md_path = (ctx.settings.data_dir / "projects" / pid / "files" / fid
               / "parsed" / "full.md")
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(MD, encoding="utf-8")
    ChunkRepo(ctx.db).bulk_insert(pid, fid, [
        {"chunk_index": 0, "heading_path": "2.1 网络架构",
         "text": MD[: MD.index("| 设备")].strip(),
         "page_numbers": "3", "char_start": 0, "char_end": MD.index("| 设备")},
        {"chunk_index": 1, "heading_path": "2.1 网络架构",
         "text": MD[MD.index("| 设备"):], "page_numbers": "3",
         "char_start": MD.index("| 设备"), "char_end": len(MD)}])
    return app, ctx, pid, fid


def _extract(app, pid):
    r = TestClient(app).post(f"/api/projects/{pid}/params/extract")
    assert r.status_code == 202
    return RunsRepo(app.state.ctx.db).get(r.json()["run_id"])


def test_ranked_mode_skips_agentic_toolkit(make_app, monkeypatch):
    calls = []

    async def spy(files_dir):
        calls.append(files_dir)
        raise AssertionError("ranked 模式不应装配 agentic 工具集")

    monkeypatch.setattr("solution_writer.services.params.build_project_toolkit", spy)
    fake = FakeModel(script=[_resp('{"params":[]}')])
    app, _ctx, pid, _fid = _seed(make_app, fake, "ranked")
    run = _extract(app, pid)
    assert run["status"] == "succeeded"
    assert calls == []


def test_agentic_mode_locate_citation_whitelisted(make_app):
    fake = FakeModel(script=[])
    app, ctx, pid, fid = _seed(make_app, fake, "agentic")
    rel = f"{fid}/parsed/full.md"
    citation = locate_chunk(ctx, pid, rel, 1)["citation"]
    fake._queue = [
        _tool_call("locate_chunk", {"file": rel, "line": 1}),
        _resp(json.dumps({"params": [
            {"kind": "item", "name": "工期", "value": "90", "unit": "天",
             "citations": [citation]}]}, ensure_ascii=False)),
    ]
    run = _extract(app, pid)
    assert run["status"] == "succeeded", run
    from solution_writer.repositories.params import ParamsRepo
    rows = ParamsRepo(ctx.db).list_by_project(pid)
    assert len(rows) == 1
    cites = json.loads(rows[0]["citations_json"])
    assert cites and cites[0]["citation"] == citation      # 白名单内 → 保留
    assert "citation_unverified" not in rows[0]["note"]


def test_both_mode_ranked_and_locate_available(make_app):
    fake = FakeModel(script=[])
    app, ctx, pid, fid = _seed(make_app, fake, "both")
    rel = f"{fid}/parsed/full.md"
    locate_cite = locate_chunk(ctx, pid, rel, _TABLE_LINE)["citation"]
    wl = {}
    wrap_search_ranked(ctx, pid, whitelist=wl)("工期", top_k=3)
    ranked_cite = next(iter(wl))
    assert ranked_cite != locate_cite            # 不同块，断言有区分度
    fake._queue = [
        _tool_call("search_ranked", {"query": "工期", "top_k": 3}, "t1"),
        _tool_call("locate_chunk", {"file": rel, "line": _TABLE_LINE}, "t2"),
        _resp(json.dumps({"params": [
            {"kind": "item", "name": "工期", "value": "90", "unit": "天",
             "citations": [ranked_cite, locate_cite]}]}, ensure_ascii=False)),
    ]
    run = _extract(app, pid)
    assert run["status"] == "succeeded", run
    from solution_writer.repositories.params import ParamsRepo
    rows = ParamsRepo(ctx.db).list_by_project(pid)
    cites = json.loads(rows[0]["citations_json"])
    assert {c["citation"] for c in cites} == {ranked_cite, locate_cite}
    assert "citation_unverified" not in rows[0]["note"]


def test_unknown_mode_fails_internal_error(make_app):
    fake = FakeModel(script=[_resp('{"params":[]}')])
    app, ctx, pid, _fid = _seed(make_app, fake, "bogus")
    run = _extract(app, pid)
    assert run["status"] == "failed"
    assert run["error_code"] == "internal_error"
    assert ProjectRepo(ctx.db).get_stage(pid) == "materials"   # 失败不迁移
    assert len(fake.calls) == 0                                # 未调模型


def test_prompt_lists_only_assembled_tools():
    """审查修复：提示词与装配同源，避免模型调用未注册工具污染 A/B 对照。"""
    from solution_writer.services.params import build_extract_prompt
    ranked = build_extract_prompt("ranked")
    assert "search_ranked" in ranked and "locate_chunk" not in ranked
    agentic = build_extract_prompt("agentic")
    assert "locate_chunk" in agentic and "search_ranked" not in agentic
    both = build_extract_prompt("both")
    assert "search_ranked" in both and "locate_chunk" in both
    assert '{"params"' in ranked                       # JSON 输出样例未被格式化破坏
