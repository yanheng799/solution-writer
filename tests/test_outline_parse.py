"""大纲解析纯函数测试（docs/m2-design.md §10.1 逐字）。"""
import pytest

from solution_writer.services.outline import (
    OutlineParseError,
    extract_template_outline,
    parse_outline_md,
)


def test_parse_levels_and_notes():
    md = ("# 一章\n要点A\n要点A2\n\n## 二章\n要点B\n\n### 三章\n要点C\n\n"
          "#### 四章\n要点D\n")
    secs = parse_outline_md(md)
    assert [(s["title"], s["level"]) for s in secs] == [
        ("一章", 1), ("二章", 2), ("三章", 3), ("四章", 4)]
    assert secs[0]["note"] == "要点A\n要点A2"        # 多段换行连接、去首尾空白


def test_deep_heading_merged_into_section():
    md = "# 一章\n正文\n\n##### 深层\n深层内容\n"
    secs = parse_outline_md(md)
    assert len(secs) == 1                            # ##### 不新增章节
    assert "深层" in secs[0]["note"] and "深层内容" in secs[0]["note"]


def test_code_fence_hash_not_heading():
    # 审查重点 3：围栏内 # 不算标题，内容并入当前章 note
    md = "# 一章\n```bash\n# 这是注释\necho hi\n```\n尾注\n"
    secs = parse_outline_md(md)
    assert len(secs) == 1
    assert "# 这是注释" in secs[0]["note"] and "尾注" in secs[0]["note"]


def test_empty_raises_outline_empty():
    with pytest.raises(OutlineParseError) as ei:
        parse_outline_md("   \n\n")
    assert ei.value.code == "outline_empty"


def test_no_heading_raises_parse_failed():
    with pytest.raises(OutlineParseError) as ei:
        parse_outline_md("只有正文没有标题\n")
    assert ei.value.code == "outline_parse_failed"


def test_leading_text_before_first_heading_dropped():
    md = "开头的孤儿文本\n\n# 一章\n要点\n"
    secs = parse_outline_md(md)
    assert len(secs) == 1 and "孤儿" not in secs[0]["note"]


def test_duplicate_titles_kept_in_order():
    # 审查重点 5 前置：同名章按出现序平铺（匹配在确认事务中按 (title, k)）
    md = "# 小结\n甲\n\n# 中间\n乙\n\n# 小结\n丙\n"
    secs = parse_outline_md(md)
    assert [(s["title"], s["note"]) for s in secs] == [
        ("小结", "甲"), ("中间", "乙"), ("小结", "丙")]


def test_extract_template_outline():
    md = "# 模板章\n\n## 模板节\n正文\n\n### 深层\nx\n"
    out = extract_template_outline(md)
    assert "模板章" in out and "模板节" in out and "深层" in out
    lines = [ln for ln in out.splitlines() if ln.strip()]
    assert lines[1].startswith("  ")                 # 二级缩进（level-1 个两空格）
    assert not lines[0].startswith(" ")              # 一级无缩进
    # ≤40 标题截断
    big = "\n\n".join(f"## 标题{i}\n内容" for i in range(50))
    assert len(extract_template_outline(big).splitlines()) <= 40


def test_fence_content_indentation_preserved():
    # 审查修复 M-2：note 保留原行缩进（段级 strip，不逐行 strip）——围栏代码/
    # 嵌套列表的缩进是切片 5 写作提示词的输入，不得损毁
    md = "# 一章\n```yaml\nkey:\n  nested: value\n```\n"
    secs = parse_outline_md(md)
    assert "  nested: value" in secs[0]["note"]      # 缩进保留
