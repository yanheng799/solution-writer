"""冒烟测试：验证包可导入、依赖可用、FastAPI 应用可加载。"""


def test_package_metadata() -> None:
    import solution_writer

    assert solution_writer.__version__ == "0.1.0"


def test_agentscope_importable() -> None:
    import agentscope

    version = getattr(agentscope, "__version__", None)
    assert version is not None
    assert version.startswith("2.")


def test_fastapi_app_loads() -> None:
    from fastapi.testclient import TestClient

    from solution_writer.main import create_app

    client = TestClient(create_app())
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
