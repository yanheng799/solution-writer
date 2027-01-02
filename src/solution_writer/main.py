"""FastAPI 应用组装。

后端 API 按 docs/m1-design.md §5/§6 分里程碑实现：
- M1-1：项目/文件 CRUD（本文件）
- M1-5：SSE 事件流（待接入）
"""

import argparse

from fastapi import FastAPI

from solution_writer import __version__
from solution_writer.agents.models import build_model
from solution_writer.api import files as files_api
from solution_writer.api import projects as projects_api
from solution_writer.api.errors import install_error_handlers
from solution_writer.app_context import AppContext
from solution_writer.config import Settings
from solution_writer.db import init_db
from solution_writer.parser.mineru import MinerUProvider


def create_app(settings: Settings | None = None, parser_provider_factory=None,
               model_factory=None) -> FastAPI:
    """组装 app；parser_provider_factory 供测试注入 FakeProvider（issue #5）。"""
    from contextlib import asynccontextmanager

    settings = settings or Settings()
    db = init_db(settings.data_dir / "solution_writer.db")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from solution_writer.services.ingest import reconcile_on_startup
        from solution_writer.services.writing_recovery import reconcile_writing_on_startup

        reconcile_writing_on_startup(app.state.ctx)       # §5.5：先写作恢复
        reconcile_on_startup(app.state.ctx)               # M1 解析对账（不变）
        yield

    app = FastAPI(
        title="solution-writer",
        description="AgentScope 驱动的技术方案写作智能体",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.ctx = AppContext(
        db=db, settings=settings,
        parser_provider_factory=parser_provider_factory or (
            lambda: MinerUProvider(settings)),
        model_factory=model_factory or (lambda purpose: build_model(settings, purpose)))
    install_error_handlers(app)
    app.include_router(projects_api.router, prefix="/api/projects", tags=["projects"])
    app.include_router(
        files_api.router, prefix="/api/projects/{project_id}/files", tags=["files"]
    )
    from solution_writer.api import chapters as chapters_api
    from solution_writer.api import document as document_api
    from solution_writer.api import experiences as experiences_api
    from solution_writer.api import outline as outline_api
    from solution_writer.api import params as params_api
    from solution_writer.api import search as search_api
    from solution_writer.api import skills as skills_api
    from solution_writer.api import sse as sse_api

    app.include_router(
        search_api.router, prefix="/api/projects/{project_id}/search", tags=["search"]
    )
    app.include_router(
        sse_api.router, prefix="/api/projects/{project_id}/events", tags=["sse"]
    )
    app.include_router(
        params_api.router, prefix="/api/projects/{project_id}/params", tags=["params"]
    )
    app.include_router(
        outline_api.router, prefix="/api/projects/{project_id}/outline", tags=["outline"]
    )
    app.include_router(
        chapters_api.router, prefix="/api/projects/{project_id}/chapters",
        tags=["chapters"]
    )
    app.include_router(experiences_api.router, prefix="/api", tags=["experiences"])
    app.include_router(document_api.router, prefix="/api", tags=["document"])
    app.include_router(skills_api.router, prefix="/api", tags=["skills"])

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    return app


def main() -> None:
    """本地启动入口：uv run solution-writer。

    经 uvicorn factory 调用 create_app()，避免 import 即建库的副作用。
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    import uvicorn

    uvicorn.run("solution_writer.main:create_app", factory=True,
                host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
