"""计算书执行服务单测：种子幂等、依赖注入、失败码、版本与 stale 联动。"""

import pytest
from fastapi.testclient import TestClient

from solution_writer.repositories.calc import CalcRepo
from solution_writer.services.calc import runner


def _setup(make_app):
    app = make_app()
    client = TestClient(app)
    pid = client.post("/api/projects", json={"name": "P"}).json()["id"]
    return app.state.ctx, pid


def _view(ctx, pid, key):
    return next(v for v in runner.list_views(ctx, pid) if v["algorithm_key"] == key)


def test_seed_items_is_idempotent(make_app):
    """D41：只 seed ready 项，draft 不进默认集。"""
    ctx, pid = _setup(make_app)
    created = runner.seed_items(ctx, pid)
    assert len(created) == 6
    assert runner.seed_items(ctx, pid) == []
    assert len(runner.list_views(ctx, pid)) == 6
    keys = {v["algorithm_key"] for v in runner.list_views(ctx, pid)}
    assert "traction_force" not in keys and "anchor_capacity" in keys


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
    """draft 不 seed（D41）；若被显式纳入仍须报口径待补而非静默。"""
    ctx, pid = _setup(make_app)
    draft = CalcRepo(ctx.db).create_item(pid, algorithm_key="traction_force",
                                         title="牵引设备受力", order_index=99,
                                         inputs={}, note="公式待补")
    with pytest.raises(runner.CalcError) as exc:
        runner.compute_item(ctx, pid, draft["id"])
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
    """draft 不进默认集后，整体执行无失败项（D41）。"""
    ctx, pid = _setup(make_app)
    result = runner.compute_all(ctx, pid)
    assert result["computed"] == 6
    assert result["failed"] == []


def test_compute_all_skips_confirmed(make_app):
    """D41 P0：全部计算只执行 pending/stale/failed；confirmed/computed 跳过不重跑。"""
    ctx, pid = _setup(make_app)
    runner.compute_all(ctx, pid)
    repo = CalcRepo(ctx.db)
    rope = _view(ctx, pid, "lifting_rope_single")
    repo.update_item(rope["id"], status="confirmed",
                     confirmed_by="总工", confirmed_at="2027-01-02T00:00:00Z")
    result = runner.compute_all(ctx, pid)
    assert result["computed"] == 0
    assert len(result["skipped"]) == 6
    assert _view(ctx, pid, "lifting_rope_single")["run"]["version"] == 1
    assert _view(ctx, pid, "lifting_rope_double")["run"]["version"] == 1
    # stale 项才会被重跑
    double = _view(ctx, pid, "lifting_rope_double")
    repo.update_item(double["id"], status="stale")
    result = runner.compute_all(ctx, pid)
    assert result["computed"] == 1
    assert _view(ctx, pid, "lifting_rope_double")["run"]["version"] == 2


def test_explicit_recompute_drops_confirmation(make_app):
    """D41：显式重算已签核项 → 回到 computed，签核作废需重签。"""
    ctx, pid = _setup(make_app)
    runner.seed_items(ctx, pid)
    rope = _view(ctx, pid, "lifting_rope_single")
    runner.compute_item(ctx, pid, rope["id"])
    CalcRepo(ctx.db).update_item(rope["id"], status="confirmed",
                                 confirmed_by="总工", confirmed_at="2027-01-02T00:00:00Z")
    view = runner.compute_item(ctx, pid, rope["id"])
    assert view["status"] == "computed"
    assert view["run"]["version"] == 2
    assert view["confirmed_by"] is None and view["confirmed_at"] is None


def test_stale_upstream_blocks_downstream(make_app):
    """D41 P0：上游注入必须校验上游状态——stale/failed 的旧值不得当真值注入。"""
    ctx, pid = _setup(make_app)
    runner.compute_all(ctx, pid)
    repo = CalcRepo(ctx.db)
    volume = _view(ctx, pid, "anchor_volume")
    repo.update_item(volume["id"], status="stale")
    capacity = _view(ctx, pid, "anchor_capacity")
    with pytest.raises(runner.CalcError) as exc:
        runner.compute_item(ctx, pid, capacity["id"])
    assert exc.value.code == "calc_inputs_missing"
    assert "anchor_volume" in exc.value.message


def test_downstream_stale_is_transitive():
    """传递闭包（D41）：a→b→c 链上 a 重算须把 b、c 全标 stale。"""
    graph = {"a": ("b",), "b": ("c",), "c": ()}
    assert set(runner.downstream_keys("a", graph)) == {"b", "c"}
    assert runner.downstream_keys("c", graph) == []
    cyclic = {"a": ("b",), "b": ("a",)}
    assert set(runner.downstream_keys("a", cyclic)) == {"a", "b"}


def test_compute_item_writes_in_single_transaction(make_app, monkeypatch):
    """P0：add_run + 更新状态 + downstream stale 必须同事务，中途失败零残留。"""
    ctx, pid = _setup(make_app)
    runner.seed_items(ctx, pid)
    rope = _view(ctx, pid, "lifting_rope_single")

    real_update = CalcRepo.update_item

    def boom(self, item_id, **fields):
        if "latest_run_id" in fields:
            raise RuntimeError("模拟写库中断")
        return real_update(self, item_id, **fields)

    monkeypatch.setattr(CalcRepo, "update_item", boom)
    with pytest.raises(RuntimeError):
        runner.compute_item(ctx, pid, rope["id"])
    monkeypatch.undo()
    fresh = CalcRepo(ctx.db)
    assert fresh.latest_run(rope["id"]) is None
    assert fresh.get_item(rope["id"])["status"] == "pending"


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
