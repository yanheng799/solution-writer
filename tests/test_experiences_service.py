"""切片 6 服务纯函数测试（docs/m2-design.md §12.2/§12.3/§13.7；裁决 4/5/6）。"""
import json

from solution_writer.services.experiences import (
    DISTILL_PROMPT,
    build_distill_user_text,
    edit_diff,
    is_merge_candidate,
    keyword_overlap,
    normalize_content,
    parse_distill_output,
    parse_merge_output,
    query_words,
)


def test_normalize_fullwidth_punct_whitespace():
    assert normalize_content("表格 须标注单位，谢谢！") == "表格须标注单位谢谢"
    assert normalize_content("ＡＢＣ　１２３，测试") == "ABC123测试"
    assert normalize_content("a-b_c.d") == "abcd"


def test_query_words_split_length_dedupe():
    words = query_words("总体设计", "网络拓扑、带宽估算；网络拓扑须一致")
    assert "总体设计" in words and "带宽估算" in words
    assert words.count("网络拓扑") == 1
    assert all(len(w) >= 3 for w in words)
    assert "ab" not in query_words("ab c", "de")          # <3 字丢弃


def test_keyword_overlap_bounds():
    assert keyword_overlap("表格须标注单位", "表格须标注单位") == 1.0
    assert keyword_overlap("甲乙丙丁", "戊己庚辛") == 0.0
    assert 0 < keyword_overlap("表格须标注单位", "表格须显式标注单位") < 1


def test_is_merge_candidate_thresholds():
    assert is_merge_candidate("表格须标注单位", "表格须标注单位")
    assert not is_merge_candidate("表格须标注单位", "图片须有编号与标题说明文字")
    # 重合高但字数差 >30% → 不合并
    assert not is_merge_candidate("表格须标注单位", "表格须标注单位" + "补充说明文字很多很多")


def test_parse_distill_happy_and_fence():
    text = '```json\n{"experiences":[{"category":"preference","content":"表格须标注单位"}]}\n```'
    items = parse_distill_output(text, allowed_categories={"preference", "structure"},
                                 source="edit")
    assert items == [{"category": "preference", "content": "表格须标注单位",
                      "scope": "project"}]


def test_parse_distill_filter_cap_truncate():
    text = json.dumps({"experiences": [
        {"category": "review", "content": "越权类别"},
        {"category": "preference", "content": "长" * 200},
        {"category": "structure", "content": "乙"},
        {"category": "preference", "content": "丙"},
        {"category": "preference", "content": "丁（超上限）"},
        {"category": "preference", "content": "  "},
    ]}, ensure_ascii=False)
    items = parse_distill_output(text, allowed_categories={"preference", "structure"},
                                 source="edit")
    assert len(items) == 3                               # 单次最多 3 条
    assert items[0]["content"] == "长" * 120             # 截断 120
    assert [i["content"] for i in items[1:]] == ["乙", "丙"]


def test_parse_distill_scope_enforcement():
    text = json.dumps({"experiences": [
        {"category": "preference", "content": "甲", "scope": "global"},
        {"category": "review", "content": "乙", "scope": "global"},
        {"category": "review", "content": "丙", "scope": "bogus"},
    ]}, ensure_ascii=False)
    edit = parse_distill_output(text, allowed_categories={"preference"}, source="edit")
    assert edit[0]["scope"] == "project"                 # edit/rewrite 不外溢
    review = parse_distill_output(text, allowed_categories={"review"}, source="review")
    assert review[0]["scope"] == "global"                # review 允许 global
    assert review[1]["scope"] == "project"               # 非法值回落 project


def test_parse_distill_invalid_returns_empty():
    assert parse_distill_output("不是 JSON", allowed_categories={"preference"},
                                source="edit") == []
    assert parse_distill_output('{"experiences":"x"}',
                                allowed_categories={"preference"}, source="edit") == []


def test_parse_merge_output():
    text = '```json\n{"merges":[{"id":3,"content":"合并后文本"}]}\n```'
    assert parse_merge_output(text) == {3: "合并后文本"}
    assert parse_merge_output("坏输出") == {}
    assert parse_merge_output('{"merges":[{"id":"x","content":"y"}]}') == {}


def test_edit_diff_truncates_2k():
    diff = edit_diff("旧" * 3000, "新" * 3000)
    assert len(diff) <= 2000
    assert "---" in diff and "+++" in diff


def test_build_distill_user_text_and_prompt():
    text = build_distill_user_text("总体设计", "编辑差异", "diff 内容",
                                   ["preference", "structure"], 3)
    assert "总体设计" in text and "编辑差异" in text and "diff 内容" in text
    assert "preference" in text
    assert "只提炼规律" in DISTILL_PROMPT                 # §13.7 逐字骨架