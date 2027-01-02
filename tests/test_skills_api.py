"""章节 skill 覆盖度：纯函数 + 只读端点。"""

from fastapi.testclient import TestClient

from solution_writer.services.skills import (
    DEFAULT_TEMPLATE_ROOT,
    SkillStore,
    build_coverage,
    chapter_titles_from_outline,
)

OUTLINE = "## 6 施工方案\n\n### 6.5 抱杆组装\n\n### 6.6 内拉线安装\n"


def test_coverage_marks_chapter_and_section_hits():
    store = SkillStore.load(DEFAULT_TEMPLATE_ROOT, "tower-erection")
    row = build_coverage(store, OUTLINE, ["6 施工方案"])[0]
    assert row["matched"] == "06-施工方案"
    assert row["missing"] is False
    sections = {item["title"]: item for item in row["sections"]}
    assert sections["6.5 抱杆组装"]["matched"] == "06-施工方案/05-抱杆组装"
    assert sections["6.5 抱杆组装"]["layers"] == 1
    assert sections["6.6 内拉线安装"]["missing"] is True


def test_coverage_marks_missing_chapter():
    store = SkillStore.load(DEFAULT_TEMPLATE_ROOT, "tower-erection")
    row = build_coverage(store, "", ["09 现场应急处置措施"])[0]
    assert row["missing"] is True
    assert row["matched"] is None
    assert row["sections"] == []


def test_chapter_titles_from_outline():
    md = "# 方案\n\n## 一 前言\n\n### 1.1\n\n## 二 概况\n"
    assert chapter_titles_from_outline(md) == ["一 前言", "二 概况"]


def test_api_disabled_when_template_not_configured(make_app):
    app = make_app()
    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
        body = client.get(f"/api/projects/{pid}/skills").json()
    assert body["enabled"] is False
    assert body["items"] == []


def test_api_reports_coverage_when_enabled(make_app):
    app = make_app(skills_template="tower-erection", skills_procedure="落地双摇臂抱杆")
    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
        body = client.get(f"/api/projects/{pid}/skills").json()
    assert body["enabled"] is True
    assert body["template"] == "tower-erection"
    assert body["procedure"] == "落地双摇臂抱杆"
    assert body["items"] == []  # 尚未生成大纲与章节


def test_api_project_not_found(make_app):
    app = make_app(skills_template="tower-erection")
    with TestClient(app) as client:
        response = client.get("/api/projects/nope/skills")
    assert response.status_code == 404
