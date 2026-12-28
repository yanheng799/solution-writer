"""路由层依赖：从 app.state 取 db 与 settings。"""

from fastapi import Request

from solution_writer.config import Settings
from solution_writer.db import Database


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_settings(request: Request) -> Settings:
    return request.app.state.settings
