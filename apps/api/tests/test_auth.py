"""Auth modes, tenant isolation, durable runs, migrations."""
import time

import jwt
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from refract.agent import runs
from refract.api.app import app
from refract.api.auth import check_startup
from refract.config import settings
from refract.db import ensure_workspace, get_engine, migrate

SECRET = "x" * 40


@pytest.fixture(autouse=True)
def jwt_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "llm_enabled", False)
    monkeypatch.setattr(settings, "auth_jwt_secret", SECRET)
    runs._RUNS.clear()


def token(sub="alice", secret=SECRET, aud="authenticated", exp=3600):
    return jwt.encode({"sub": sub, "aud": aud, "exp": int(time.time()) + exp}, secret, algorithm="HS256")


def hdr(sub="alice", **kw):
    return {"Authorization": f"Bearer {token(sub, **kw)}"}


c = TestClient(app)


def test_health_is_public_and_reports_mode():
    assert c.get("/api/health").json()["auth"] == "secret"


@pytest.mark.parametrize("headers", [
    {},
    {"Authorization": "Bearer nonsense"},
    {"Authorization": "Basic abc"},
    hdr(secret="y" * 40),  # wrong signature
    hdr(exp=-10),  # expired
    hdr(aud="anon"),  # wrong audience
])
def test_rejects_missing_or_bad_tokens(headers):
    assert c.get("/api/datasets", headers=headers).status_code == 401
    assert c.post("/api/datasets/sample/sales", headers=headers).status_code == 401


def test_rejects_unsigned_none_algorithm_token():
    forged = jwt.encode({"sub": "alice", "aud": "authenticated", "exp": int(time.time()) + 99}, None, algorithm="none")
    assert c.get("/api/datasets", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_dev_mode_when_unconfigured(monkeypatch):
    monkeypatch.setattr(settings, "auth_jwt_secret", "")
    assert c.get("/api/health").json()["auth"] == "dev"
    assert c.get("/api/datasets").status_code == 200


def test_production_refuses_dev_mode(monkeypatch):
    monkeypatch.setattr(settings, "auth_jwt_secret", "")
    monkeypatch.setattr(settings, "env", "production")
    with pytest.raises(RuntimeError):
        check_startup()


def _ask(headers, ds_id, q="total revenue by region"):
    r = c.post(f"/api/datasets/{ds_id}/ask", json={"question": q}, headers=headers)
    return r


def _wait(headers, run_id):
    for _ in range(100):
        r = c.get(f"/api/runs/{run_id}/events", headers=headers)
        if "event: answer" in r.text or "event: error" in r.text or "event: refract" in r.text:
            return r.text
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_users_cannot_touch_each_others_datasets_or_runs():
    a, b = hdr("alice"), hdr("bob")
    ds = c.post("/api/datasets/sample/sales", headers=a).json()
    ds_id = ds["id"]
    assert "workspace_id" not in ds  # internal field never reaches clients
    run_id = _ask(a, ds_id).json()["run_id"]
    _wait(a, run_id)

    assert c.get("/api/datasets", headers=b).json() == []
    assert [d["id"] for d in c.get("/api/datasets", headers=a).json()] == [ds_id]
    # everything below must look exactly like "does not exist", never 403
    probes = [
        c.get(f"/api/datasets/{ds_id}", headers=b),
        c.get(f"/api/datasets/{ds_id}/recipe", headers=b),
        c.post(f"/api/datasets/{ds_id}/clean/plan", headers=b),
        c.post(f"/api/datasets/{ds_id}/clean/apply", json={"base_version": 0, "ops": [
            {"op": "trim", "column": "region"}]}, headers=b),
        c.post(f"/api/datasets/{ds_id}/undo", headers=b),
        c.post(f"/api/datasets/{ds_id}/redo", headers=b),
        c.post(f"/api/datasets/{ds_id}/refresh", files={"file": ("x.csv", b"a\n1\n")}, headers=b),
        _ask(b, ds_id),
        c.get(f"/api/runs/{run_id}/events", headers=b),
        c.post(f"/api/runs/{run_id}/choose", json={"index": 0}, headers=b),
    ]
    assert [r.status_code for r in probes] == [404] * len(probes)
    # and alice's data is untouched
    assert c.get(f"/api/datasets/{ds_id}", headers=a).json()["version"] == 0


def test_runs_survive_a_restart_and_stay_private():
    a = hdr("alice")
    ds_id = c.post("/api/datasets/sample/sales", headers=a).json()["id"]
    run_id = _ask(a, ds_id).json()["run_id"]
    before = _wait(a, run_id)
    runs._RUNS.clear()  # simulate a new process: memory is gone, the database remains
    after = c.get(f"/api/runs/{run_id}/events", headers=a).text
    assert "event: answer" in after and after.count("event:") == before.count("event:")
    assert c.get(f"/api/runs/{run_id}/events", headers=hdr("bob")).status_code == 404


def test_runs_with_dates_in_their_results_are_persisted():
    """Time-series answers hold date values; they must survive the JSON column (regression: found in the browser)."""
    a = hdr("alice")
    ds_id = c.post("/api/datasets/sample/sales", headers=a).json()["id"]
    run_id = _ask(a, ds_id, "total amount by month").json()["run_id"]
    live = _wait(a, run_id)
    assert "event: answer" in live
    runs._RUNS.clear()
    replay = c.get(f"/api/runs/{run_id}/events", headers=a).text
    assert replay.count("event:") == live.count("event:") and "event: answer" in replay
    assert "2025-01-01" in replay or "2024-01-01" in replay


def test_interrupted_runs_are_failed_on_startup():
    ensure_workspace("ws_x")
    run = runs.create("ws_x", "dsx", "q")  # created, never finished
    assert run.status == "running"
    runs._RUNS.clear()
    assert runs.recover() == 1
    got = runs.get("ws_x", run.id)
    assert got.done and got.events[-1].type == "error" and "restart" in got.events[-1].data["message"]


def test_migrations_upgrade_downgrade_upgrade():
    eng = get_engine()
    with eng.begin() as conn:  # the autouse fixture built tables with create_all; start from empty
        from refract.db import Base

        Base.metadata.drop_all(conn)
    migrate.upgrade()
    names = set(sa.inspect(eng).get_table_names())
    for t in ("workspaces", "datasets", "dataset_versions", "runs", "dashboards", "dashboard_versions", "share_links"):
        assert t in names
    migrate.downgrade()
    assert not {"datasets", "runs"} & set(sa.inspect(eng).get_table_names())
    migrate.upgrade()
    assert "datasets" in sa.inspect(eng).get_table_names()
    with eng.connect() as conn:  # tenant-owned tables are indexed by workspace
        for t in ("datasets", "runs", "dashboards", "share_links"):
            cols = [ix["column_names"] for ix in sa.inspect(conn).get_indexes(t)]
            assert ["workspace_id"] in cols
