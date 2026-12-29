"""search 端点测试（docs/m1-design.md §5.3；验收 2 三类查询）。"""
import asyncio

from fastapi.testclient import TestClient

from solution_writer.services.ingest import parse_file
from tests.fakes import FakeProvider, make_parsed_zip

MD = """# 1 概述

本项目核心交换机选用 S12700E 系列，配置双引擎冗余与双电源模块，满足园区全场景组网需求。

## 2 带宽规划

出口带宽不低于 10Gbps，并预留 90 天业务增长余量。
"""


def _seed(make_app, fake=None):
    fake = fake or FakeProvider(zip_bytes=make_parsed_zip(md=MD))
    app = make_app(provider_factory=lambda: fake, mineru_api_token="tok",
                   poll_base_interval=0.01)
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    fid = client.post(f"/api/projects/{pid}/files",
                      files={"file": ("需求书.pdf", b"%PDF", "application/pdf")},
                      data={"category": "project_material"}).json()["id"]
    asyncio.run(parse_file(app.state.ctx, fid))
    assert client.get(f"/api/projects/{pid}/files/{fid}").json()["parse_status"] == "completed"
    return app, client, pid


def test_chinese_term_match_with_citation(make_app):
    _app, client, pid = _seed(make_app)
    r = client.post(f"/api/projects/{pid}/search", json={"query": "核心交换机"})
    assert r.status_code == 200
    hit = r.json()["hits"][0]
    assert hit["score"] > 0
    assert hit["heading_path"] == "1 概述"
    assert hit["citation"] == "[来源: 项目资料/需求书.pdf > 1 概述 > #0]"
    assert hit["source_file_id"] and hit["original_filename"] == "需求书.pdf"
    assert hit["category"] == "project_material"


def test_short_word_like_fallback(make_app):
    _app, client, pid = _seed(make_app)
    r = client.post(f"/api/projects/{pid}/search", json={"query": "带宽"})
    assert r.status_code == 200 and len(r.json()["hits"]) >= 1


def test_model_number_match(make_app):
    _app, client, pid = _seed(make_app)
    r = client.post(f"/api/projects/{pid}/search", json={"query": "S12700E"})
    assert r.status_code == 200 and len(r.json()["hits"]) >= 1


def test_hit_images_metadata_attached(make_app):
    _app, client, pid = _seed(make_app)
    r = client.post(f"/api/projects/{pid}/search",
                    json={"query": "核心交换机", "top_k": 5})
    hits = r.json()["hits"]
    assert all("images" in h for h in hits)                  # 关联图片数组（可为空）


def test_top_k_default_5_cap_20(make_app):
    _app, client, pid = _seed(make_app)
    assert client.post(f"/api/projects/{pid}/search",
                       json={"query": "核心交换机", "top_k": 20}).status_code == 200
    assert client.post(f"/api/projects/{pid}/search",
                       json={"query": "核心交换机", "top_k": 21}).status_code == 422   # 审查重点 5
    assert client.post(f"/api/projects/{pid}/search",
                       json={"query": "核心交换机", "top_k": 0}).status_code == 422
    assert client.post(f"/api/projects/{pid}/search",
                       json={"query": "核心交换机", "top_k": 3}).json()["hits"]  # 默认排序可用


def test_query_required_and_project_404(make_app):
    _app, client, pid = _seed(make_app)
    assert client.post(f"/api/projects/{pid}/search", json={"query": ""}).status_code == 422
    assert client.post(f"/api/projects/{pid}/search", json={}).status_code == 422
    assert client.post("/api/projects/missing/search",
                       json={"query": "核心交换机"}).status_code == 404
    assert client.post("/api/projects/missing/search",
                       json={"query": "核心交换机"}).json()["error"]["code"] == "project_not_found"


def test_invalid_category_422(make_app):
    _app, client, pid = _seed(make_app)
    r = client.post(f"/api/projects/{pid}/search",
                    json={"query": "核心交换机", "category": "wrong"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_category"
