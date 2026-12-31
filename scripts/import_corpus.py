"""语料批量入库辅助（docs/m1-design.md §9.4 评测前置，issue #10 脚手架）。

对运行中的服务（真 token）批量上传语料目录并轮询终态，输出成功/失败/跳过
清单——供 queries.json 标注引用。只调 API 不直写库。

用法：
  uv run python scripts/import_corpus.py [--api http://127.0.0.1:8000] \
      --project 评测语料 [--category project_material] [--poll-timeout 300] \
      [--poll-interval 1] <语料目录>
"""

import argparse
import mimetypes
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from solution_writer.api.files import ALLOWED_SUFFIXES

_POLL_DEFAULT_TIMEOUT = 300.0
_POLL_DEFAULT_INTERVAL = 1.0

__all__ = ["main"]


def _mime(name: str) -> str:
    known = {".pdf": "application/pdf", ".doc": "application/msword",
             ".docx": "application/vnd.openxmlformats-officedocument."
                      "wordprocessingml.document",
             ".ppt": "application/vnd.ms-powerpoint",
             ".pptx": "application/vnd.openxmlformats-officedocument."
                      "presentationml.presentation",
             ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
    return known.get(Path(name).suffix.lower(),
                     mimetypes.guess_type(name)[0] or "application/octet-stream")


def main() -> int:
    parser = argparse.ArgumentParser(description="语料批量入库（评测前置）")
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--project", required=True, help="项目名（不存在则创建）")
    parser.add_argument("--category", default="project_material")
    parser.add_argument("--poll-timeout", type=float, default=_POLL_DEFAULT_TIMEOUT)
    parser.add_argument("--poll-interval", type=float, default=_POLL_DEFAULT_INTERVAL)
    parser.add_argument("corpus_dir", type=Path)
    args = parser.parse_args()

    if not args.corpus_dir.is_dir():
        print(f"语料目录不存在: {args.corpus_dir}")
        return 2
    files = sorted(p for p in args.corpus_dir.iterdir() if p.is_file())
    if not files:
        print(f"语料目录为空: {args.corpus_dir}")
        return 2

    client = httpx.Client(timeout=30.0)

    # 项目：按名查找，不存在则创建
    try:
        projects = client.get(f"{args.api}/api/projects").json()
        match = next((p for p in projects.get("items", []) if p["name"] == args.project), None)
        if match:
            pid = match["id"]
            print(f"使用已有项目: {args.project} ({pid})")
        else:
            resp = client.post(f"{args.api}/api/projects", json={"name": args.project})
            if resp.status_code != 201:
                print(f"创建项目失败: {resp.status_code} {resp.text}")
                return 2
            pid = resp.json()["id"]
            print(f"已创建项目: {args.project} ({pid})")
    except (httpx.HTTPError, ValueError) as e:
        print(f"失败: API 不可达或响应异常（{args.api}）: {e}")
        return 1

    ok = failed = skipped = 0
    for path in files:
        name = path.name
        if Path(name).suffix.lower() not in ALLOWED_SUFFIXES:
            print(f"跳过: {name}（后缀不在白名单 {sorted(ALLOWED_SUFFIXES)}）")
            skipped += 1
            continue
        try:
            resp = client.post(
                f"{args.api}/api/projects/{pid}/files",
                files={"file": (name, path.read_bytes(), _mime(name))},
                data={"category": args.category},
            )
        except httpx.HTTPError as e:
            print(f"失败: {name} — API 不可达: {e}")
            failed += 1
            continue
        if resp.status_code != 202:
            print(f"失败: {name} HTTP {resp.status_code} {resp.text[:120]}")
            failed += 1
            continue
        fid = resp.json()["id"]

        # 轮询终态
        deadline = time.monotonic() + args.poll_timeout
        status, err = "pending", None
        while time.monotonic() < deadline:
            try:
                detail = client.get(f"{args.api}/api/projects/{pid}/files/{fid}").json()
            except (httpx.HTTPError, ValueError) as e:
                print(f"失败: {name} — 轮询查询异常: {e}")
                failed += 1
                status = None
                break                                     # 终止该文件轮询（status None 标记）
            status = detail.get("parse_status", "pending")
            if status in ("completed", "failed"):
                err = detail.get("parse_error_code")
                break
            time.sleep(args.poll_interval)
        else:
            print(f"失败: {name} — 轮询超时（>{args.poll_timeout:.0f}s，最后状态 {status}）")
            failed += 1
            continue
        if status is None:
            continue                                      # 异常路径已计数（防双重计数）
        if status == "completed":
            print(f"成功: {name} → {fid} (completed)")
            ok += 1
        else:
            print(f"失败: {name} — 解析失败 (code={err})，详情见 "
                  f"GET /api/projects/{pid}/files/{fid}")
            failed += 1

    print(f"\n汇总：成功 {ok} / 失败 {failed} / 跳过 {skipped}")
    if failed == 0 and ok > 0:
        print("下一步：按 scripts/README_EVAL.md 标注 queries.json"
              "（expect_heading 需逐字等于块 heading_path）")
    return 1 if failed else 0


if __name__ == "__main__":
    import time

    sys.exit(main())
