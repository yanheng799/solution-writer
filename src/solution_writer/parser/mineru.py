"""MinerU 精准解析 Provider（docs/m1-design.md §10.2/§10.5/§10.6）。

MinerU 概念（batch_id/task_id）封装在本模块内，上层只见 provider_task_id
字符串（T-5）。zip 校验规则按 §10.5：R1/R2 必需（失败即拒绝），R3/R4 尽力
（middle.json 缺失 → degraded；图片引用悬空不校验）。
"""

import re
import zipfile
from pathlib import Path

__all__ = ["MinerUError", "MinerUProvider", "ParseValidationError", "extract_parsed_zip"]


class ParseValidationError(Exception):
    """zip 校验失败（R1/R2；R3/R4 尽力项不失败，§10.5）。"""


class MinerUError(Exception):
    """MinerU API 错误（code≠0 / HTTP 异常 / PUT 失败）。

    属性：code（业务码或 HTTP 状态码）、trace_id、batch_id——申请链接成功后
    失败的场景携带，编排层置 failed 时落库（issue #5「申请链接成功即落库」）。
    """

    def __init__(self, message: str, *, code: int | str | None = None,
                 trace_id: str | None = None, batch_id: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.trace_id = trace_id
        self.batch_id = batch_id


# ---------------------------------------------------------------- zip 校验（任务 2）

_TRAVERSAL_RE = re.compile(r"^[A-Za-z]:")


def _validate_entry_path(name: str) -> None:
    """防 zip 路径穿越（R2）：绝对路径 / '..' 段 / 反斜杠 / 盘符一律拒绝。"""
    if (name.startswith("/") or ".." in name.split("/") or "\\" in name
            or _TRAVERSAL_RE.match(name)):
        raise ParseValidationError(f"条目路径非法: {name}")


def extract_parsed_zip(zip_path: Path, dest_dir: Path) -> dict:
    """解包 MinerU 结果 zip 到 dest_dir（拍平），返回落盘路径字典。

    条目定位用 basename 策略（MinerU zip 内层目录 data/.../parsed/ 结构可能随
    版本变化，basename 最稳）：
    - full.md：basename 精确匹配；缺失或内容不合规 → ParseValidationError（R1）
    - middle.json：basename 匹配，找到才落盘；缺失属 degraded（R3 尽力）
    - images/<basename>：路径含 images 段的文件条目，全部落盘（R4 尽力）
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
            md_entries = [n for n in names if n.split("/")[-1] == "full.md"]
            if not md_entries:
                raise ParseValidationError("结果包缺少 full.md")
            for n in names:
                _validate_entry_path(n)

            raw = zf.read(md_entries[0])
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise ParseValidationError("full.md 不是有效 UTF-8") from None
            if len("".join(text.split())) < 10:
                raise ParseValidationError("full.md 可见字符不足")

            (dest_dir / "full.md").write_text(text, encoding="utf-8")

            middle_path: str | None = None
            middle_entries = [n for n in names if n.split("/")[-1] == "middle.json"]
            if middle_entries:
                dest = dest_dir / "middle.json"
                dest.write_bytes(zf.read(middle_entries[0]))
                middle_path = str(dest)

            for n in names:
                parts = n.split("/")
                if "images" in parts[:-1] and not n.endswith("/"):
                    dest = dest_dir / "images" / parts[-1]
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(zf.read(n))

    except zipfile.BadZipFile:
        raise ParseValidationError("结果包不是有效 zip") from None

    return {"markdown_path": str(dest_dir / "full.md"), "middle_json_path": middle_path}


# ---------------------------------------------------- Provider（任务 3：HTTP 调用链）
