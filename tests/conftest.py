"""API 测试基建：隔离 data 目录的 app 工厂与 TestClient。"""

import pytest
from fastapi.testclient import TestClient

from solution_writer.config import Settings
from solution_writer.main import create_app


@pytest.fixture()
def make_app(tmp_path):
    def _make(*, provider_factory=None, **overrides) -> object:
        settings = Settings(data_dir=tmp_path / "data", _env_file=None, **overrides)
        return create_app(settings, parser_provider_factory=provider_factory)

    return _make


@pytest.fixture()
def app(make_app):
    return make_app()


@pytest.fixture()
def client(app):
    return TestClient(app)
