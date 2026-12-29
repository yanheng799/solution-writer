"""chunking 七规则测试（docs/m1-design.md §8.1，逐字）。"""
from solution_writer.services.chunking import chunk_document
from tests.md_samples import SAMPLE_MD, LONG_MD, LONG_TABLE_MD


def _chunks(text, **kw):
    return chunk_document(text, **kw)[0]


def test_rule1_heading_tree_and_path():
    # 三级标题树：各节正文 ≥50 字符（不被短节合并干扰，三级 heading_path 可见）
    md = ("# 1 概述\n\n"
          "概述正文内容写足五十个可见字符以上，保证本节独立成块不会被短节合并语义吸并掉。\n"
          "再补一句确保长度充分越过阈值线，本节标题语义完整保留在切块结果里。\n\n"
          "## 2.1 网络架构\n\n"
          "架构正文内容同样写足五十个可见字符以上，保证二级标题语义完整独立成块。\n"
          "再补一句确保长度充分越过阈值线，二级标题完整保留在切块结果里。\n\n"
          "### 2.1.1 拓扑说明\n\n"
          "拓扑正文内容也写足五十个可见字符以上，保证三级标题 heading_path 完整可见。\n"
          "再补一句确保长度充分越过阈值线，三级标题完整保留在切块结果里。\n")
    paths = {c["heading_path"] for c in _chunks(md)}
    assert "1 概述" in paths
    assert "1 概述 > 2.1 网络架构" in paths
    assert "1 概述 > 2.1 网络架构 > 2.1.1 拓扑说明" in paths


def test_rule1_deep_titles_folded_into_section():
    # ##### 及更深并入当前节，不新增层级（规则 1）
    md = ("# 标题\n\n正文内容，足够长以独立成块保持节语义完整不被合并处理。\n\n"
          "##### 深层小标题\n\n深层小标题正文并入当前节文本，不新增层级结构。\n")
    cs = _chunks(md)
    assert all(not c["heading_path"].startswith("#####") for c in cs)


def test_rule2_paragraph_aggregation_400_800():
    cs = _chunks(SAMPLE_MD)
    # 「2.1 网络架构」节的两个段落（中间隔图片行）聚合进同一块
    merged = [c for c in cs if c["heading_path"] == "1 概述 > 2.1 网络架构"]
    assert len(merged) == 1
    assert "核心交换机" in merged[0]["text"] and "转发层" in merged[0]["text"]


def test_rule2_long_paragraph_split_by_sentence():
    cs = _chunks(LONG_MD)
    assert len(cs) >= 2
    assert all(len("".join(c["text"].split())) <= 1100 for c in cs)


def test_rule3_table_standalone_with_sharding():
    cs = _chunks(LONG_TABLE_MD)
    table_chunks = [c for c in cs if "|" in c["text"]]
    assert len(table_chunks) >= 2                          # >1000 字符按行切分
    assert any("[表格分片" in c["text"] for c in table_chunks)


def test_rule4_image_line_removed_from_text():
    cs = _chunks(SAMPLE_MD)
    assert all("![拓扑图]" not in c["text"] for c in cs)   # 独立行整行剔除


def test_rule5_short_section_merged_into_previous():
    cs = _chunks(SAMPLE_MD)
    # 「短节。」（<50 字符）并入前块，heading_path 沿用前块（2.1 网络架构），不出现 2.1.1 块
    assert not any(c["heading_path"].endswith("2.1.1 拓扑说明") for c in cs)
    assert any("环组网" in c["text"] and
               c["heading_path"] == "1 概述 > 2.1 网络架构" for c in cs)


def test_rule6_no_heading_doc_is_implicit_section():
    cs = _chunks("无标题段落一，内容若干。.\n\n无标题段落二，内容若干。")
    assert cs and cs[0]["heading_path"] == ""
    assert len(cs) == 1                                    # 短内容聚合为一块


def test_rule7_chunk_fields_sequential_and_char_range():
    cs = _chunks(SAMPLE_MD)
    assert [c["chunk_index"] for c in cs] == list(range(len(cs)))
    for c in cs:
        assert 0 <= c["char_start"] < c["char_end"] <= len(SAMPLE_MD)
        assert SAMPLE_MD[c["char_start"]:c["char_end"]].find(c["text"][:20]) >= 0


def test_empty_md_yields_no_chunks():
    assert _chunks("") == []
