"""计算书执行服务单测：种子幂等、依赖注入、失败码、版本与 stale 联动。"""

import pytest
from fastapi.testclient import TestClient

from solution_writer.services.calc import runner


def _setup(make_app):
    app = make_app()
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    return app.state.ctx, pid


def _view(ctx, pid, key):
    return next(v for v in runner.list_views(ctx, pid) if v["algorithm_key"] == key)


def test_seed_items_is_idempotent(make_app):
    ctx, pid = _setup(make_app)
    created = runner.seed_items(ctx, pid)
    assert len(created) == 12
    assert runner.seed_items(ctx, pid) == []
    assert len(runner.list_views(ctx, pid)) == 12


def test_compute_anchor_chain_injects_upstream_value(make_app):
    ctx, pid = _setup(make_app)
    runner.seed_items(ctx, pid)
    volume = _view(ctx, pid, "anchor_volume")
    capacity = _view(ctx, pid, "anchor_capacity")

    runner.compute_item(ctx, pid, volume["id"])
    view = runner.compute_item(ctx, pid, capacity["id"])

    assert view["status"] == "computed"
    assert view["run"]["version"] == 1
    assert view["run"]["inputs"]["V"] == pytest.approx(11.69, abs=0.01)
    assert view["run"]["value"] == pytest.approx(64.82, abs=0.05)
    assert view["run"]["passed"] is True
    assert view["run"]["substituted"]
    assert r"\frac" in view["run"]["latex"]


def test_compute_without_upstream_reports_missing(make_app):
    ctx, pid = _setup(make_app)
    runner.seed_items(ctx, pid)
    capacity = _view(ctx, pid, "anchor_capacity")
    with pytest.raises(runner.CalcError) as exc:
        runner.compute_item(ctx, pid, capacity["id"])
    assert exc.value.code == "calc_inputs_missing"
    assert "anchor_volume" in exc.value.message
    assert _view(ctx, pid, "anchor_capacity")["status"] == "failed"


def test_draft_algorithm_reports_incomplete(make_app):
    ctx, pid = _setup(make_app)
    runner.seed_items(ctx, pid)
    item = _view(ctx, pid, "traction_force")
    with pytest.raises(runner.CalcError) as exc:
        runner.compute_item(ctx, pid, item["id"])
    assert exc.value.code == "algorithm_incomplete"
    assert _view(ctx, pid, "traction_force")["status"] == "failed"


def test_recompute_bumps_version_and_marks_downstream_stale(make_app):
    ctx, pid = _setup(make_app)
    runner.seed_items(ctx, pid)
    volume = _view(ctx, pid, "anchor_volume")
    capacity = _view(ctx, pid, "anchor_capacity")
    runner.compute_item(ctx, pid, volume["id"])
    runner.compute_item(ctx, pid, capacity["id"])

    runner.compute_item(ctx, pid, volume["id"])
    assert _view(ctx, pid, "anchor_volume")["run"]["version"] == 2
    assert _view(ctx, pid, "anchor_capacity")["status"] == "stale"


def test_compute_all_reports_ready_and_draft(make_app):
    ctx, pid = _setup(make_app)
    result = runner.compute_all(ctx, pid)
    assert result["computed"] == 6
    assert len(result["failed"]) == 6
    codes = {row["code"] for row in result["failed"]}
    assert codes == {"algorithm_incomplete"}


def test_view_exposes_algorithm_metadata(make_app):
    ctx, pid = _setup(make_app)
    runner.seed_items(ctx, pid)
    view = _view(ctx, pid, "lifting_rope_double")
    assert view["unit"] == "kN"
    assert view["source"].startswith("附件1-1")
    assert any(spec["name"] == "theta2" for spec in view["inputs_spec"])
    assert view["latex_symbolic"]


def test_compute_item_not_found(make_app):
    ctx, pid = _setup(make_app)
    with pytest.raises(runner.CalcError) as exc:
        runner.compute_item(ctx, pid, "nope")
    assert exc.value.code == "calc_item_not_found"
