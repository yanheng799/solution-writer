"""路由层依赖：从 AppContext 取跨层依赖（组合根见 main.create_app）。"""

from fastapi import Request

from solution_writer.app_context import AppContext
from solution_writer.config import Settings
from solution_writer.db import Database


def get_db(request: Request) -> Database:
    return request.app.state.ctx.db


def get_settings(request: Request) -> Settings:
    return request.app.state.ctx.settings


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx
