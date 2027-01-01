"""API 测试基建：隔离 data 目录的 app 工厂与 TestClient。"""

import os

import pytest
from fastapi.testclient import TestClient

from solution_writer.config import Settings
from solution_writer.main import create_app


@pytest.fixture(autouse=True)
def _isolated_mineru_env(monkeypatch):
    """隔离开发者/CI 机器的 OS 环境变量（审查修复）。

    M1-2 起上传即触发解析：若 MINERU_API_TOKEN 从环境泄入，测试会对
    mineru.net 发起真实请求、消耗每日额度。显式 setenv 的测试不受影响
    （fixture 先删、测试体内后设）。
    """
    for key in ("MINERU_API_TOKEN", "DASHSCOPE_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    for key in [k for k in os.environ if k.startswith("SOLUTION_WRITER_")]:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture()
def make_app(tmp_path):
    def _make(*, provider_factory=None, model_factory=None, **overrides) -> object:
        # 显式空密钥兜底：构造参数优先级高于 os.environ，挡住开发者环境变量泄入测试
        settings_kwargs = {"mineru_api_token": "", "dashscope_api_key": ""}
        settings_kwargs.update(overrides)
        settings = Settings(data_dir=tmp_path / "data", _env_file=None, **settings_kwargs)
        return create_app(settings, parser_provider_factory=provider_factory,
                          model_factory=model_factory)

    return _make


@pytest.fixture()
def app(make_app):
    return make_app()


@pytest.fixture()
def client(app):
    return TestClient(app)
