"""文件端点（docs/m1-design.md §5.3 文件上传与解析相关资源）。

M1-1 交付 CRUD 与校验链；解析触发由 M1-2 接入（上传后文件保持 pending）。
"""

import shutil
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from starlette.background import BackgroundTask

from solution_writer.api.deps import get_db, get_settings
from solution_writer.api.errors import ApiError
from solution_writer.config import Settings
from solution_writer.db import Database, new_id
from solution_writer.repositories.files import NON_TERMINAL_STATUSES, FileRepo
from solution_writer.repositories.projects import ProjectRepo
from solution_writer.services.ingest import schedule_parse

router = APIRouter()

CATEGORIES = {"project_material", "template", "exemplar"}
ALLOWED_SUFFIXES = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".jpg", ".jpeg", ".png"}
_LIST_FIELDS = (
    "id", "category", "original_filename", "parse_status", "file_size",
    "chunk_count", "image_count", "created_at", "updated_at",
)


def _require_project(db: Database, project_id: str) -> None:
    if ProjectRepo(db).get(project_id) is None:
        raise ApiError(404, "project_not_found", f"项目不存在: {project_id}")


def _list_item(row: dict) -> dict:
    return {k: row[k] for k in _LIST_FIELDS}


def _detail(row: dict) -> dict:
    return {
        **_list_item(row),
        "parse_error_code": row["parse_error_code"],
        "parse_error_message": row["parse_error_message"],
        "middle_json_available": row["middle_json_path"] is not None,
        "mineru_batch_id": row["mineru_batch_id"],
    }


@router.post("", status_code=202)
def upload_file(
    project_id: str,
    request: Request,
    file: UploadFile,
    category: Annotated[str, Form()],
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> JSONResponse:
    _require_project(db, project_id)
    if category not in CATEGORIES:
        raise ApiError(422, "invalid_category", f"category 必须是 {sorted(CATEGORIES)} 之一")

    # 文件名净化：剥离路径成分（防目录穿越），净化后为空即拒绝（§5.3）
    safe_name = Path(file.filename or "").name.strip()
    if not safe_name or safe_name in {".", ".."}:
        raise ApiError(422, "invalid_filename", "文件名无效")
    suffix = Path(safe_name).suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ApiError(415, "unsupported_type", f"不支持的文件类型: {suffix or '(无后缀)'}")

    file_id = new_id()
    dest_dir = settings.data_dir / "projects" / project_id / "files" / file_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / safe_name

    def _cleanup_failed_upload() -> None:
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass  # 非法字符路径连 unlink 都会失败（Windows）；文件本就未写成功，尽力清理即可
        if dest_dir.is_dir() and not any(dest_dir.iterdir()):
            dest_dir.rmdir()

    size = 0
    try:
        with dest.open("wb") as out:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    raise ApiError(413, "file_too_large", "上传超过大小上限（200MB）")
                out.write(chunk)
    except ApiError:
        _cleanup_failed_upload()
        raise
    except OSError:
        # Windows 非法字符（< > : " | ? *）等写盘失败 → 422 而非 500
        _cleanup_failed_upload()
        raise ApiError(422, "invalid_filename", "文件名包含非法字符") from None

    row = FileRepo(db).create(
        file_id=file_id,
        project_id=project_id,
        category=category,
        original_filename=safe_name,
        stored_path=str(dest),
        file_size=size,
        mime_type=file.content_type or "application/octet-stream",
    )
    body = {
        "id": row["id"], "project_id": row["project_id"], "category": row["category"],
        "original_filename": row["original_filename"], "parse_status": row["parse_status"],
        "file_size": row["file_size"], "mime_type": row["mime_type"],
        "markdown_path": row["markdown_path"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }
    # 上传即触发解析（issue #5）：202 响应发出后由 BackgroundTask 调度后台协程
    return JSONResponse(status_code=202, content=body,
                        background=BackgroundTask(schedule_parse, request.app, file_id))


@router.get("")
def list_files(project_id: str, db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    items = FileRepo(db).list_by_project(project_id)
    return {"items": [_list_item(r) for r in items], "total": len(items)}


@router.get("/{file_id}")
def get_file(project_id: str, file_id: str, db: Annotated[Database, Depends(get_db)]) -> dict:
    _require_project(db, project_id)
    row = FileRepo(db).get(file_id)
    if row is None or row["project_id"] != project_id:
        raise ApiError(404, "file_not_found", f"文件不存在: {file_id}")
    return _detail(row)


@router.post("/{file_id}/reparse", status_code=202)
def reparse_file(
    project_id: str,
    file_id: str,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
) -> JSONResponse:
    """失败文件重新解析（§5.3）：重置状态与产物字段后重走全流程；新 batch_id
    在 submit 后天然覆写；仅 failed 可重解析（409 parse_not_failed）。"""
    _require_project(db, project_id)
    row = FileRepo(db).get(file_id)
    if row is None or row["project_id"] != project_id:
        raise ApiError(404, "file_not_found", f"文件不存在: {file_id}")
    if row["parse_status"] != "failed":
        raise ApiError(409, "parse_not_failed", "仅 failed 状态可重新解析")
    FileRepo(db).update(file_id, parse_status="pending", parse_error_code=None,
                        parse_error_message=None, markdown_path=None,
                        middle_json_path=None, full_zip_url=None)
    fresh = FileRepo(db).get(file_id)
    body = {"id": fresh["id"], "project_id": fresh["project_id"],
            "category": fresh["category"], "original_filename": fresh["original_filename"],
            "parse_status": fresh["parse_status"], "file_size": fresh["file_size"],
            "mime_type": fresh["mime_type"], "markdown_path": fresh["markdown_path"],
            "created_at": fresh["created_at"], "updated_at": fresh["updated_at"]}
    return JSONResponse(status_code=202, content=body,
                        background=BackgroundTask(schedule_parse, request.app, file_id))


@router.delete("/{file_id}", status_code=204)
def delete_file(
    project_id: str,
    file_id: str,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    _require_project(db, project_id)
    row = FileRepo(db).get(file_id)
    if row is None or row["project_id"] != project_id:
        raise ApiError(404, "file_not_found", f"文件不存在: {file_id}")
    if row["parse_status"] in NON_TERMINAL_STATUSES:
        raise ApiError(409, "file_busy", "文件解析非终态，不能删除")
    shutil.rmtree(settings.data_dir / "projects" / project_id / "files" / file_id,
                  ignore_errors=True)
    FileRepo(db).delete(file_id)


@router.get("/{file_id}/markdown")
def get_markdown(
    project_id: str,
    file_id: str,
    db: Annotated[Database, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Any:
    _require_project(db, project_id)
    row = FileRepo(db).get(file_id)
    if row is None or row["project_id"] != project_id:
        raise ApiError(404, "file_not_found", f"文件不存在: {file_id}")
    if row["parse_status"] != "completed":
        raise ApiError(409, "parse_not_completed", "解析未完成，markdown 不可用")
    path = Path(row["markdown_path"] or "")
    if not path.is_file():
        raise ApiError(404, "file_not_found", "markdown 文件缺失")
    # 防越界：markdown_path 必须位于 data 目录内
    if not path.resolve().is_relative_to(settings.data_dir.resolve()):
        raise ApiError(404, "file_not_found", "markdown 路径非法")
    return FileResponse(path, media_type="text/markdown", filename="full.md")
