"""zip 校验与解包测试（docs/m1-design.md §10.5 R1–R4）。"""
import pytest

from solution_writer.parser.mineru import ParseValidationError, extract_parsed_zip
from tests.fakes import make_parsed_zip


def _extract(zip_bytes, tmp_path):
    src = tmp_path / "result.zip"
    src.write_bytes(zip_bytes)
    dest = tmp_path / "parsed"
    return extract_parsed_zip(src, dest)


def test_happy_path_extracts_md_middle_images(tmp_path):
    result = _extract(make_parsed_zip(), tmp_path)
    assert (tmp_path / "parsed" / "full.md").is_file()
    assert (tmp_path / "parsed" / "middle.json").is_file()
    assert (tmp_path / "parsed" / "images" / "a.jpg").is_file()
    assert result["markdown_path"].endswith("full.md")
    assert result["middle_json_path"] is not None


def test_missing_middle_json_degraded(tmp_path):
    result = _extract(make_parsed_zip(middle=False), tmp_path)
    assert result["middle_json_path"] is None
    assert (tmp_path / "parsed" / "full.md").is_file()


def test_bad_zip_rejected(tmp_path):
    with pytest.raises(ParseValidationError, match="zip"):
        _extract(b"not a zip at all........", tmp_path)


def test_full_md_too_short_rejected(tmp_path):
    with pytest.raises(ParseValidationError, match="full.md"):
        _extract(make_parsed_zip(md="# t\n\n短"), tmp_path)


def test_full_md_invalid_utf8_rejected(tmp_path):
    with pytest.raises(ParseValidationError, match="full.md"):
        _extract(make_parsed_zip(md=b"\xff\xfe\x00broken"), tmp_path)


@pytest.mark.parametrize("evil", [
    "data/../evil.txt",                       # 相对穿越
    "/abs/evil.txt",                          # 绝对路径
    "data\\..\\evil.txt",                     # Windows 反斜杠
    "C:/evil.txt",                            # 盘符
])
def test_path_traversal_entries_rejected(tmp_path, evil):
    with pytest.raises(ParseValidationError, match="路径"):
        _extract(make_parsed_zip(extra_entries=[(evil, b"x")]), tmp_path)


def test_images_without_references_still_extracted(tmp_path):
    # R4 尽力：图片落盘与 md 引用无关
    _extract(make_parsed_zip(images=(("images/x.png", b"png"), ("images/y.jpg", b"j"))), tmp_path)
    assert (tmp_path / "parsed" / "images" / "x.png").is_file()
    assert (tmp_path / "parsed" / "images" / "y.jpg").is_file()
