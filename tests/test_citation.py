"""citation 构造测试（docs/m1-design.md §8.3，格式逐字）。"""
from solution_writer.services.citation import build_citation, citation_display


def _cite(category="project_material"):
    return build_citation(
        source_file_id="f1", category=category, original_filename="需求书.pdf",
        heading_path="2.1 网络架构", chunk_index=5, page_numbers="3,4",
    )


def test_structured_fields():
    c = _cite()
    assert c == {"source_file_id": "f1", "category": "project_material",
                 "original_filename": "需求书.pdf", "heading_path": "2.1 网络架构",
                 "chunk_index": 5, "page_numbers": "3,4"}


def test_display_string_project_material():
    assert citation_display(_cite()) == "[来源: 项目资料/需求书.pdf > 2.1 网络架构 > #5]"


def test_display_string_template_and_exemplar():
    assert citation_display(_cite("template")).startswith("[来源: 模板/")
    assert citation_display(_cite("exemplar")).startswith("[来源: 优秀样例/")


def test_display_empty_heading_and_pages():
    c = build_citation(source_file_id="f", category="project_material",
                       original_filename="a.pdf", heading_path="", chunk_index=0,
                       page_numbers="")
    assert citation_display(c) == "[来源: 项目资料/a.pdf >  > #0]"
