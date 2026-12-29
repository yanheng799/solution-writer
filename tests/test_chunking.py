"""chunking 七规则测试（docs/m1-design.md §8.1，逐字）。"""
from solution_writer.services.chunking import chunk_document
from tests.md_samples import LONG_MD, LONG_TABLE_MD, SAMPLE_MD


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


def test_rule4_images_registered_and_owned(tmp_path):
    from solution_writer.parser.mineru import extract_parsed_zip
    from tests.fakes import make_parsed_zip
    src = tmp_path / "r.zip"
    src.write_bytes(make_parsed_zip(images=(("images/topo.png", b"\x89PNG fake"),)))
    extract_parsed_zip(src, tmp_path / "parsed")
    middle = {"pdf_parse_result": [
        {"type": "text", "text": "本项目为园区网络建设方案，覆盖核心交换、汇聚与接入三层架构设计。", "page_idx": 0},
        {"type": "text", "text": "核心交换机选用 S12700E 系列，配置双引擎冗余与双电源模块。", "page_idx": 1},
        {"type": "image", "img_path": "images/topo.png", "page_idx": 1},
        {"type": "text", "text": "支撑层负责策略控制，转发层负责数据面高速交换。", "page_idx": 2},
    ]}
    chunks, images = chunk_document(SAMPLE_MD, middle=middle, images_dir=tmp_path / "parsed")
    img = next(r for r in images if r["zip_entry_name"] == "images/topo.png")
    assert img["stored_path"].endswith("topo.png")
    assert img["markdown_ref"] == "images/topo.png"
    owner = next(c for c in chunks if c["chunk_index"] == img["chunk_index"])
    assert "核心交换机" in owner["text"]                     # 引用所在块


def test_rule4_unreferenced_image_chunk_id_none(tmp_path):
    d = tmp_path / "images"; d.mkdir(); (d / "orphan.jpg").write_bytes(b"x")
    _, images = chunk_document("# 标题\n\n正文段落，内容充分一些以成块。", images_dir=tmp_path)
    assert images[0]["zip_entry_name"] == "images/orphan.jpg"
    assert images[0]["chunk_index"] is None


def test_pages_aligned_or_cleared():
    good = {"pdf_parse_result": [{"type": "text", "text": "段", "page_idx": i} for i in range(6)]}
    cs = _chunks(SAMPLE_MD, middle=good)
    assert any(c["page_numbers"] for c in cs)               # 对齐成功有页码
    bad = {"pdf_parse_result": [{"type": "text", "text": "x", "page_idx": 0}]}
    cs2 = _chunks(SAMPLE_MD, middle=bad)
    assert all(c["page_numbers"] == "" for c in cs2)        # 裁决 4：长度差异 >20% 置空
    weird = {"unexpected": "shape"}
    assert all(c["page_numbers"] == "" for c in _chunks(SAMPLE_MD, middle=weird))


def test_short_section_len_ignores_slash_in_body():
    # 审查修复 I2：正文含 / 的节不得被误判为短节（split("/") 截断 bug）
    md = ("# 第一节\n\n"
          "第一节正文内容，足够长以独立成块保持节语义完整不被合并处理。\n\n"
          "# 第二节\n\n"
          "详见 https://example.com/docs/network/design 规范中的完整描述与配图说明。\n")
    cs = _chunks(md)
    assert any(c["heading_path"] == "第二节" for c in cs)     # 第二节不被吸并
    assert any("example.com" in c["text"] for c in cs)


def test_table_shares_one_seq_for_page_alignment():
    # 审查修复 I3：整张表占一个 seq（与 content_list 元素一一对应），表后段落页码不错位。
    # 每段 ~460 可见字符（>400 聚合下限）→ 各自独立成块，页码可逐块断言。
    def para(head: str) -> str:
        return head + "填充内容。" * 90 + "\n\n"

    md = ("# 标题\n\n"
          + para("第一段内容，表格之前。")
          + para("第二段内容，表格之前。")
          + para("第三段内容，表格之前。")
          + "| a | b |\n|---|---|\n| 1 | 2 |\n\n"
          + para("第四段内容，表格之后。")
          + para("第五段内容，表格之后。")
          + para("第六段内容，表格之后。"))
    middle = {"pdf_parse_result": [
        {"type": "text", "text": "第一段", "page_idx": 0},
        {"type": "text", "text": "第二段", "page_idx": 1},
        {"type": "text", "text": "第三段", "page_idx": 2},
        {"type": "table", "table_body": "...", "page_idx": 3},
        {"type": "text", "text": "第四段", "page_idx": 4},
        {"type": "text", "text": "第五段", "page_idx": 5},
        {"type": "text", "text": "第六段", "page_idx": 6},
    ]}
    cs = _chunks(md, middle=middle)
    assert len(cs) == 7                                       # 6 段各一块 + 表 1 块
    assert cs[0]["page_numbers"] == "0"
    assert cs[1]["page_numbers"] == "1"
    assert cs[2]["page_numbers"] == "2"
    assert cs[3]["page_numbers"] == "3" and "|" in cs[3]["text"]
    assert cs[4]["page_numbers"] == "4"                       # 修复前错位为空/错值
    assert cs[6]["page_numbers"] == "6"
