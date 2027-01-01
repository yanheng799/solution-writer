"""写作流水线纯函数测试（docs/m2-design.md §11.5/§11.6/§13.3/§13.4/§6.3）。"""

import hashlib
import json

from solution_writer.services.writing import (
    REVIEW_PROMPT,
    build_review_input,
    build_writing_prompt,
    chapter_detail,
    chapter_list_item,
    parse_review_issues,
    strip_repeated_heading,
)


def _blocks(**over):
    base = {"project_name": "特高压工程", "order_index": 2, "total": 9, "level": 2,
            "title": "系统架构", "outline_note": "写网络架构", "outline_toc": "概述\n  系统架构",
            "params_block": "工期：90 天", "summaries": "前章摘要", "experience_block": "",
            "target_chars": 2000, "project_id": "p1", "files_dir": "D:/data/projects/p1/files",
            "rewrite_instruction": None}
    base.update(over)
    return base


# ------------------------------------------------------------ 写作提示词


def test_writing_prompt_contains_blocks_and_heading_prefix():
    prompt = build_writing_prompt(**_blocks())
    assert "特高压工程" in prompt and "第 2/9 章" in prompt
    assert "## 系统架构" in prompt                 # level 2 → heading_prefix
    assert "工期：90 天" in prompt and "前章摘要" in prompt
    assert "2000 字左右" in prompt
    assert "D:/data/projects/p1/files" in prompt   # Read 绝对路径基准
    assert "/api/projects/p1/images/" in prompt    # 图片 URL 规则（I6）
    assert "写作经验：（暂无）" in prompt           # 空块占位
    assert "用户重写意见" not in prompt


def test_writing_prompt_rewrite_instruction_appended():
    prompt = build_writing_prompt(**_blocks(rewrite_instruction="压缩到 800 字"))
    assert "用户重写意见" in prompt and "压缩到 800 字" in prompt


# ------------------------------------------------------------ 评审


def test_review_prompt_verbatim_contract():
    assert '"issues"' in REVIEW_PROMPT
    assert "param|structure|consistency|citation|style" in REVIEW_PROMPT
    assert '{"issues":[]}' in REVIEW_PROMPT


def test_review_input_carries_context():
    text = build_review_input("系统架构", "写网络架构", "# 正文", "工期：90 天", "", "前章摘要")
    assert "# 正文" in text and "工期：90 天" in text and "前章摘要" in text
    assert "系统架构" in text


def test_parse_review_issues_plain_and_fenced():
    issues = [{"severity": "high", "type": "param", "quote": "90", "suggestion": "改 120"}]
    ok, parsed = parse_review_issues(json.dumps({"issues": issues}))
    assert ok and parsed == issues
    ok2, parsed2 = parse_review_issues("```json\n" + json.dumps({"issues": []}) + "\n```")
    assert ok2 and parsed2 == []


def test_parse_review_failure_yields_single_medium_structure():
    for bad in ("不是 JSON", '{"no_issues": 1}', '{"issues": "x"}'):
        ok, issues = parse_review_issues(bad)
        assert not ok
        assert issues == [{"severity": "medium", "type": "structure",
                           "quote": "", "suggestion": "评审输出不可解析"}]


# ------------------------------------------------------------ 续写标题剥离


def test_strip_repeated_heading():
    assert strip_repeated_heading("## 系统架构\n续写正文", "系统架构") == "续写正文"
    assert strip_repeated_heading("续写正文", "系统架构") == "续写正文"
    assert strip_repeated_heading("## 别的章\n正文", "系统架构") == "## 别的章\n正文"


# ------------------------------------------------------------ API 序列化


def _row(**over):
    content = "# 章1\n正文 内容"
    base = {"id": "c1", "order_index": 1, "title": "章1", "level": 1,
            "status": "awaiting_confirm", "content_md": content,
            "summary": "摘要", "summary_source_hash": hashlib.sha256(
                content.encode()).hexdigest(),
            "review_issues_json": json.dumps([{"severity": "low"}]),
            "stale_reasons_json": "[]", "truncated": 0, "target_chars": None,
            "outline_note": "要点", "error_code": None, "error_message": None,
            "updated_at": "T"}
    base.update(over)
    return base


def test_chapter_list_item_derived_fields():
    item = chapter_list_item(_row())
    assert item["summary_stale"] is False
    assert item["word_count"] == len("#章1正文内容")    # 去空白字符数
    assert item["review_issue_count"] == 1
    assert item["stale_reasons"] == []
    assert item["truncated"] is False
    assert "content_md" not in item                     # 列表契约不含正文


def test_chapter_list_item_stale_and_empty():
    item = chapter_list_item(_row(summary_source_hash="old"))
    assert item["summary_stale"] is True
    empty = chapter_list_item(_row(content_md="", summary=None,
                                   summary_source_hash=None,
                                   review_issues_json=None, stale_reasons_json=None))
    assert empty["summary_stale"] is False and empty["word_count"] == 0
    assert empty["review_issue_count"] == 0 and empty["stale_reasons"] == []


def test_chapter_detail_reviews_shape():
    reviews = [{"round": 0, "issues_json": json.dumps([{"severity": "high"}]),
                "applied": 1, "created_at": "T0"},
               {"round": 1, "issues_json": "[]", "applied": 0, "created_at": "T1"}]
    detail = chapter_detail(_row(), reviews)
    assert detail["content_md"] == "# 章1\n正文 内容"
    assert detail["outline_note"] == "要点"
    assert detail["reviews"][0] == {"round": 0, "issues": [{"severity": "high"}],
                                    "applied": True, "created_at": "T0"}
    assert detail["reviews"][1]["applied"] is False