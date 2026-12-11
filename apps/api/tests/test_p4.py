"""P4: spec patches, filters, tile evaluation, chat edits, share links, what-changed, isolation."""
import io
import time
from datetime import UTC, datetime, timedelta

import duckdb
import jwt
import pytest
from fastapi.testclient import TestClient

from refract.api.app import app
from refract.config import settings
from refract.dashboards import query as query_mod
from refract.dashboards.edit import plan_edit, rules_intents
from refract.dashboards.filters import CrossFilter, FilterError, merge_filters
from refract.data import store
from refract.data.profile import profile_parquet
from refract.data.semantic import infer_semantic_layer
from refract.db import session
from refract.db.models import ShareLinkRow
from refract.samples import SAMPLES, messy_sales_next
from refract.spec import DashboardSpec, QueryIR
from refract.spec.patch import PatchError, apply_patches, parse_patches

c = TestClient(app)


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "llm_enabled", False)
    query_mod.clear_cache()


@pytest.fixture
def layer(tmp_path):
    p = tmp_path / "s.parquet"
    SAMPLES["sales"]().write_parquet(p)
    return infer_semantic_layer("sales", profile_parquet(p))


def tile(id="t1", metrics=("total_amount",), dims=("region",), mark="bar", **kw):
    ir = {"metrics": list(metrics), "dimensions": list(dims), **kw}
    x = dims[0] if dims else None
    return {"id": id, "query": ir, "chart": {"mark": mark, "x": x, "y": metrics[0]}, "question": "q"}


def add(t, **kw):
    return {"op": "add_tile", "tile": t, **kw}


def P(*ops):
    return parse_patches(list(ops))


# ------------------------------------ patch engine ------------------------------------
def test_add_tile_places_without_overlap_and_dedupes_ids(layer):
    spec = DashboardSpec(title="d")
    for _ in range(3):
        spec = apply_patches(spec, P(add(tile("t"))), layer)
    assert [t.id for t in spec.tiles] == ["t", "t_2", "t_3"]
    rects = [(t.layout.x, t.layout.y, t.layout.w, t.layout.h) for t in spec.tiles]
    assert rects[0][:2] == (0, 0) and rects[1][:2] == (6, 0) and rects[2][:2] == (0, 4)


def test_patches_are_validated_against_the_layer(layer):
    spec = DashboardSpec(title="d")
    with pytest.raises(PatchError, match="unknown metric"):
        apply_patches(spec, P(add(tile(metrics=("nope",)))), layer)
    with pytest.raises(PatchError, match="unknown dimension"):
        apply_patches(spec, P(add(tile(dims=("nope",)))), layer)
    with pytest.raises(PatchError):
        parse_patches([{"op": "set_sql", "sql": "DROP TABLE x"}])  # no raw-SQL op exists
    with pytest.raises(PatchError):
        parse_patches([{"op": "add_tile", "tile": {**tile(), "query": "SELECT 1"}}])


def test_set_mark_rules(layer):
    spec = apply_patches(DashboardSpec(title="d"), P(add(tile("a")), add(tile("m", dims=("order_date",),
                         mark="line")), add(tile("k", dims=()))), layer)
    with pytest.raises(PatchError, match="date"):
        apply_patches(spec, P({"op": "set_mark", "id": "a", "mark": "line"}), layer)  # no date to put on x
    s2 = apply_patches(spec, P({"op": "set_mark", "id": "m", "mark": "bar"}), layer)
    assert next(t for t in s2.tiles if t.id == "m").chart.mark == "bar"
    s3 = apply_patches(spec, P({"op": "set_mark", "id": "a", "mark": "table"}), layer)
    assert next(t for t in s3.tiles if t.id == "a").chart.mark == "table"
    with pytest.raises(PatchError, match="one metric and no grouping"):
        apply_patches(spec, P({"op": "set_mark", "id": "a", "mark": "kpi"}), layer)
    with pytest.raises(PatchError, match="no tile"):
        apply_patches(spec, P({"op": "set_mark", "id": "zzz", "mark": "bar"}), layer)


def test_set_query_rederives_the_chart(layer):
    spec = apply_patches(DashboardSpec(title="d"), P(add(tile("a"))), layer)
    q = QueryIR(metrics=["avg_amount"], dimensions=["order_date"], time_grain="month").model_dump()
    spec = apply_patches(spec, P({"op": "set_query", "id": "a", "query": q}), layer)
    ch = spec.tiles[0].chart
    assert (ch.mark, ch.x, ch.y) == ("line", "order_date", "avg_amount")


def test_filter_patches(layer):
    spec = DashboardSpec(title="d")
    f = {"id": "f1", "field": "region", "type": "multiselect", "default": ["West"]}
    spec = apply_patches(spec, P({"op": "add_filter", "filter": f}), layer)
    for bad, msg in [({**f, "id": "f2"}, "already a filter"), ({**f, "id": "f2", "field": "nope"}, "not a dimension"),
                     ({"id": "f2", "field": "region", "type": "daterange"}, "already a filter|not a date"),
                     ({"id": "f2", "field": "order_date", "type": "select"}, "date"),
                     ({"id": "f2", "field": "product", "type": "range"}, "not supported")]:
        with pytest.raises(PatchError, match=msg):
            apply_patches(spec, P({"op": "add_filter", "filter": bad}), layer)
    with pytest.raises(PatchError, match="\\[from, to\\]"):
        apply_patches(spec, P({"op": "add_filter", "filter": {"id": "d", "field": "order_date",
                      "type": "daterange", "default": "2025"}}), layer)
    spec = apply_patches(spec, P({"op": "set_filter_default", "id": "f1", "value": ["East"]}), layer)
    assert spec.filters[0].default == ["East"]
    assert apply_patches(spec, P({"op": "remove_filter", "id": "f1"}), layer).filters == []


def test_only_touched_tiles_are_validated(layer):
    """A tile broken by a data change must not stop the user editing (or removing) other things."""
    spec = DashboardSpec.model_validate({"title": "d", "tiles": [tile("ok"), tile("broken", metrics=("gone",))]})
    spec = apply_patches(spec, P({"op": "set_title", "title": "new"}), layer)
    assert spec.title == "new"
    assert [t.id for t in apply_patches(spec, P({"op": "remove_tile", "id": "broken"}), layer).tiles] == ["ok"]


# ------------------------------------ filters ------------------------------------
def spec_with_filters(*fs):
    return DashboardSpec.model_validate({"title": "d", "filters": list(fs)})


def test_merge_filters_cases(layer):
    ir = QueryIR(metrics=["total_amount"], dimensions=["product"],
                 filters=[{"field": "region", "op": "neq", "value": "East"}])
    spec = spec_with_filters(
        {"id": "r", "field": "region", "type": "multiselect"},
        {"id": "d", "field": "order_date", "type": "daterange"},
        {"id": "p", "field": "product", "type": "select", "default": "Widget"},
        {"id": "x", "field": "missing_col", "type": "select"})
    out, notes = merge_filters(ir, spec, {"r": ["West", "North"], "d": ["2025-01-01", "2025-03-31"],
                                          "x": "v"}, layer)
    kinds = [(f.field, f.op) for f in out.filters]
    assert kinds == [("region", "neq"), ("region", "in"), ("order_date", "gte"), ("order_date", "lte"),
                     ("product", "eq")]  # tile's own filter kept; saved default used for 'p'
    assert out.filters[3].value == "2025-03-31 23:59:59.999999"  # the end date is inclusive
    assert any("missing_col" in n for n in notes)
    out2, _ = merge_filters(ir, spec, {"p": None, "r": []}, layer)  # null clears a default; empty list = unset
    assert [f.field for f in out2.filters] == ["region"]


def test_cross_filter_skips_its_source_tile(layer):
    ir = QueryIR(metrics=["total_amount"], dimensions=["region"])
    cf = [CrossFilter(source_tile="a", field="region", values=["West"])]
    spec = DashboardSpec(title="d")
    assert merge_filters(ir, spec, {}, layer, cf, tile_id="a")[0].filters == []
    assert merge_filters(ir, spec, {}, layer, cf, tile_id="b")[0].filters[0].value == ["West"]
    notes = merge_filters(ir, spec, {}, layer, [CrossFilter(source_tile="a", field="nope", values=[1])], "b")[1]
    assert notes and "does not apply" in notes[0]


def test_filter_value_shapes_are_checked(layer):
    ir = QueryIR(metrics=["row_count"])
    spec = spec_with_filters({"id": "d", "field": "order_date", "type": "daterange"},
                             {"id": "s", "field": "region", "type": "select"})
    with pytest.raises(FilterError):
        merge_filters(ir, spec, {"d": "2025"}, layer)
    with pytest.raises(FilterError):
        merge_filters(ir, spec, {"s": ["a", "b"]}, layer)


# ------------------------------------ API: dashboards ------------------------------------
def make(c_=c, headers=None, sample="sales"):
    h = headers or {}
    ds = c_.post(f"/api/datasets/sample/{sample}", headers=h).json()
    d = c_.post("/api/dashboards", json={"dataset_id": ds["id"], "title": "Board"}, headers=h).json()
    return ds, d


def do_patch(d, *ops, h=None, c_=c):
    r = c_.post(f"/api/dashboards/{d['id']}/patch", json={"base_version": d["version"], "ops": list(ops)},
                headers=h or {})
    assert r.status_code == 200, r.text
    return r.json()


def sql(ds, q):
    p = store.parquet_path(ds["id"], ds["version"])
    return duckdb.connect().execute(q.replace("T", f"read_parquet('{p}')")).fetchall()


def test_dashboard_lifecycle_undo_redo_and_conflicts():
    ds, d = make()
    assert d["version"] == 0 and d["spec"]["tiles"] == [] and not d["can_undo"]
    d1 = do_patch(d, add(tile("a")))
    d2 = do_patch(d1, add(tile("b", dims=("product",))))
    assert d2["version"] == 2 and [t["id"] for t in d2["spec"]["tiles"]] == ["a", "b"]
    stale = c.post(f"/api/dashboards/{d['id']}/patch", json={"base_version": 1, "ops": [add(tile("z"))]})
    assert stale.status_code == 409
    u = c.post(f"/api/dashboards/{d['id']}/undo").json()
    assert u["version"] == 1 and u["can_redo"] and len(u["spec"]["tiles"]) == 1
    assert c.post(f"/api/dashboards/{d['id']}/redo").json()["version"] == 2
    c.post(f"/api/dashboards/{d['id']}/undo")
    d3 = do_patch(u, add(tile("c")))  # a new edit after undo drops the redo branch
    assert d3["version"] == 2 and not d3["can_redo"] and [t["id"] for t in d3["spec"]["tiles"]] == ["a", "c"]
    assert c.post(f"/api/dashboards/{d['id']}/redo").status_code == 422
    bad = c.post(f"/api/dashboards/{d['id']}/patch", json={"base_version": 2, "ops": [add(tile(metrics=("x",)))]})
    assert bad.status_code == 422 and c.get(f"/api/dashboards/{d['id']}").json()["version"] == 2
    assert c.post(f"/api/dashboards/{d['id']}/patch",
                  json={"base_version": 2, "ops": [{"op": "drop_table"}]}).status_code == 422
    assert [x["id"] for x in c.get("/api/dashboards", params={"dataset_id": ds["id"]}).json()] == [d["id"]]
    assert c.delete(f"/api/dashboards/{d['id']}").status_code == 204
    assert c.get(f"/api/dashboards/{d['id']}").status_code == 404


def q(d, **body):
    r = c.post(f"/api/dashboards/{d['id']}/query", json=body)
    assert r.status_code == 200, r.text
    return {t["id"]: t for t in r.json()["tiles"]}


def test_tiles_match_hand_written_sql_with_filters():
    ds, d = make()
    d = do_patch(d, add(tile("by_region")), add(tile("total", dims=("region",)) | {"query": {
        "metrics": ["total_amount"]}, "chart": {"mark": "kpi", "y": "total_amount"}}),
        {"op": "add_filter", "filter": {"id": "r", "field": "region", "type": "multiselect"}},
        {"op": "add_filter", "filter": {"id": "d", "field": "order_date", "type": "daterange"}})
    base = q(d)
    assert base["total"]["rows"][0][0] == pytest.approx(sql(ds, "select sum(amount) from T")[0][0])
    assert base["by_region"]["verification"]["status"] in ("verified", "caveat")
    got = q(d, filters={"r": ["West", "East"], "d": ["2025-01-01", "2025-06-30"]})
    want = sql(ds, "select sum(amount) from T where region in ('West','East') "
                   "and order_date between '2025-01-01' and '2025-06-30'")[0][0]
    assert got["total"]["rows"][0][0] == pytest.approx(want)
    assert {r[0] for r in got["by_region"]["rows"]} == {"West", "East"}
    # cross-filter: clicking West in by_region narrows the other tile but never its own
    x = q(d, cross=[{"source_tile": "by_region", "field": "region", "values": ["West"]}])
    assert x["total"]["rows"][0][0] == pytest.approx(sql(ds, "select sum(amount) from T where region='West'")[0][0])
    assert len(x["by_region"]["rows"]) == 4
    # an injection attempt in a filter value is just a string
    evil = q(d, filters={"r": ["West'; DROP TABLE sales; --"]})
    assert evil["total"]["rows"][0][0] in (None, 0)
    assert c.post(f"/api/dashboards/{d['id']}/query", json={"filters": {"d": "nope"}}).status_code == 422


def test_filter_values_endpoint():
    _, d = make()
    r = c.get(f"/api/dashboards/{d['id']}/values/region").json()
    assert sorted(r["values"]) == ["East", "North", "South", "West"]
    r = c.get(f"/api/dashboards/{d['id']}/values/order_date").json()
    assert r["kind"] == "temporal" and r["min"] <= r["max"] and len(r["min"]) == 10
    assert c.get(f"/api/dashboards/{d['id']}/values/total_amount").status_code == 422  # not a dimension


def test_broken_tile_degrades_alone_and_can_be_fixed():
    ds, d = make()
    d = do_patch(d, add(tile("good", dims=("region",))), add(tile("bad", dims=("product",))))
    # cleaning drops the column the 'bad' tile groups by
    r = c.post(f"/api/datasets/{ds['id']}/clean/apply",
               json={"base_version": 0, "ops": [{"op": "drop_column", "column": "product"}]})
    assert r.status_code == 200, r.text
    res = q(d)
    assert res["good"]["error"] is None and res["good"]["rows"]
    assert res["bad"]["error"] and "unknown dimension" in res["bad"]["error"]
    d = do_patch(d, {"op": "remove_tile", "id": "bad"})  # the user can still repair the dashboard
    assert [t["id"] for t in d["spec"]["tiles"]] == ["good"]


# ------------------------------------ chat edits ------------------------------------
@pytest.fixture
def board(layer):
    return apply_patches(DashboardSpec(title="Sales"), P(
        add(tile("t1")),
        add(tile("t2", dims=("order_date",), mark="line", time_grain="month")),
        add(tile("t3", dims=("product",)))), layer)


@pytest.mark.parametrize("text,check", [
    ("make chart 2 a bar", lambda p: p.kind == "patch" and p.ops[0] == {"op": "set_mark", "id": "t2", "mark": "bar"}),
    ("Change the third chart to a table", lambda p: p.ops[0]["id"] == "t3" and p.ops[0]["mark"] == "table"),
    ("turn chart 1 into a number card", lambda p: p.kind == "unknown" and "one metric" in p.description),
    ("make chart 1 a line", lambda p: p.kind == "unknown" and "date" in p.description),
    ("remove chart 3", lambda p: p.ops == [{"op": "remove_tile", "id": "t3"}]),
    ("delete chart 9", lambda p: p.kind == "unknown" and "no chart 9" in p.description),
    ("rename chart 1 to Revenue by Region", lambda p: p.ops[0]["title"] == "Revenue by Region"
        and p.ops[0]["id"] == "t1"),
    ("rename the dashboard to Q1 review", lambda p: p.ops[0] == {"op": "set_title", "id": None, "title": "Q1 review"}),
    ("only 2025", lambda p: p.ops[0]["filter"]["type"] == "daterange"
        and p.ops[0]["filter"]["default"] == ["2025-01-01", "2025-12-31"]),
    ("only West", lambda p: p.ops[0]["filter"]["field"] == "region" and p.ops[0]["filter"]["default"] == ["West"]),
    ("just west and north", lambda p: p.ops[0]["filter"]["default"] == ["North", "West"]
        or set(p.ops[0]["filter"]["default"]) == {"West", "North"}),
    ("show chart 2 by quarter", lambda p: p.ops[0]["query"]["time_grain"] == "quarter"),
    ("add average amount by region", lambda p: p.kind == "ask" and p.question == "average amount by region"),
    ("clear filters", lambda p: p.kind == "unknown" and "no filters" in p.description),
    ("only Atlantis", lambda p: p.kind == "unknown"),
    ("do a barrel roll", lambda p: p.kind == "unknown"),
])
def test_rule_based_chat_edits(board, layer, text, check):
    plan = plan_edit(text, board, layer)
    assert check(plan), plan
    if plan.kind == "patch":  # every plan the planner makes must also be applicable
        apply_patches(board, parse_patches(plan.ops), layer)


def test_filter_edit_updates_existing_filter_and_clear_removes(board, layer):
    s1 = apply_patches(board, parse_patches(plan_edit("only West", board, layer).ops), layer)
    p2 = plan_edit("only East", s1, layer)
    assert p2.ops[0]["op"] == "set_filter_default" and p2.ops[0]["value"] == ["East"]
    s2 = apply_patches(s1, parse_patches(p2.ops), layer)
    assert len(s2.filters) == 1
    s3 = apply_patches(s2, parse_patches(plan_edit("clear all filters", s2, layer).ops), layer)
    assert s3.filters == []


def test_edit_endpoint_applies_and_is_undoable():
    _, d = make()
    d = do_patch(d, add(tile("t1")), add(tile("t2", dims=("order_date",), mark="line")))
    r = c.post(f"/api/dashboards/{d['id']}/edit", json={"instruction": "make chart 2 a bar",
                                                        "base_version": d["version"]}).json()
    assert r["plan"]["kind"] == "patch" and r["dashboard"]["spec"]["tiles"][1]["chart"]["mark"] == "bar"
    assert r["dashboard"]["description"] == "Chart 2 is now a bar"
    u = c.post(f"/api/dashboards/{d['id']}/undo").json()
    assert u["spec"]["tiles"][1]["chart"]["mark"] == "line"
    nope = c.post(f"/api/dashboards/{d['id']}/edit", json={"instruction": "make chart 1 a line",
                                                           "base_version": u["version"]}).json()
    assert nope["plan"]["kind"] == "unknown" and nope["dashboard"] is None


def test_llm_intents_cannot_bypass_validation(board, layer):
    """Whatever a model returns goes through the same deterministic conversion + patch validation."""
    from refract.dashboards.edit import EditIntent, to_plan

    for it in [EditIntent(action="filter", field="not_a_column", values=["x"]),
               EditIntent(action="set_mark", tile=2, mark="pie"),
               EditIntent(action="set_time_grain", tile=1, time_grain="decade")]:
        with pytest.raises(PatchError):
            to_plan([it], board, layer, "test")
    assert rules_intents("only 2025", board, layer)[0].field == "order_date"


# ------------------------------------ share links ------------------------------------
def share(d, **body):
    r = c.post(f"/api/dashboards/{d['id']}/share", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_share_link_is_a_frozen_read_only_snapshot():
    ds, d = make()
    d = do_patch(d, add(tile("a")), {"op": "add_filter", "filter": {"id": "r", "field": "region",
                                                                      "type": "multiselect"}})
    s = share(d)
    tok = s["token"]
    assert len(tok) >= 40 and s["path"] == f"/s/{tok}"
    first = c.get(f"/api/share/{tok}").json()
    assert first["read_only"] and first["title"] == "Board" and "workspace_id" not in first
    before = c.post(f"/api/share/{tok}/query", json={}).json()["tiles"][0]["rows"]
    assert before == q(d)["a"]["rows"]
    # the owner keeps editing and cleaning: the link must not move
    d = do_patch(d, {"op": "remove_tile", "id": "a"})
    c.post(f"/api/datasets/{ds['id']}/clean/apply",
           json={"base_version": 0, "ops": [{"op": "drop_column", "column": "region"}]})
    snap = c.get(f"/api/share/{tok}").json()
    assert [t["id"] for t in snap["spec"]["tiles"]] == ["a"]
    after = c.post(f"/api/share/{tok}/query", json={}).json()["tiles"][0]
    assert after["rows"] == before and after["error"] is None
    # viewers can still use the dashboard's own filters, on the snapshot
    f = c.post(f"/api/share/{tok}/query", json={"filters": {"r": ["West"]}}).json()["tiles"][0]["rows"]
    assert [r[0] for r in f] == ["West"]
    assert c.get(f"/api/share/{tok}/values/region").json()["values"]
    assert c.get(f"/api/share/{tok}/values/product").status_code == 404  # not a filter on this dashboard
    # no write path exists on the public router
    assert c.post(f"/api/share/{tok}/patch", json={}).status_code in (404, 405)
    assert c.delete(f"/api/share/{tok}").status_code in (404, 405)


def test_public_viewers_can_only_slice_by_what_the_dashboard_shows():
    _, d = make()
    d = do_patch(d, add(tile("a")), {"op": "add_filter", "filter": {"id": "r", "field": "region", "type": "multiselect"}})
    tok = share(d)["token"]
    ok = {"source_tile": "a", "field": "region", "values": ["West"]}
    assert c.post(f"/api/share/{tok}/query", json={"cross": [ok]}).status_code == 200
    sneaky = {"source_tile": "a", "field": "product", "values": ["Gizmo"]}  # a column the dashboard never shows
    r = c.post(f"/api/share/{tok}/query", json={"cross": [sneaky]})
    assert r.status_code == 422 and "product" in r.text
    # the owner is not restricted
    assert c.post(f"/api/dashboards/{d['id']}/query", json={"cross": [sneaky]}).status_code == 200


def test_share_link_rejects_unknown_expired_and_revoked():
    _, d = make()
    d = do_patch(d, add(tile("a")))
    s = share(d, days=7)
    tok = s["token"]
    assert c.get("/api/share/" + "x" * 43).status_code == 404 and c.get("/api/share/short").status_code == 404
    assert c.get(f"/api/share/{tok[:-1]}A").status_code == 404 or tok.endswith("A")
    listed = c.get(f"/api/dashboards/{d['id']}/shares").json()
    assert len(listed) == 1 and "token" not in listed[0] and "token_hash" not in listed[0]
    with session() as sess:  # expire it
        row = sess.get(ShareLinkRow, s["share"]["id"])
        row.expires_at = (datetime.now(UTC) - timedelta(seconds=1)).isoformat(timespec="seconds")
    assert c.get(f"/api/share/{tok}").status_code == 404
    s2 = share(d)
    assert c.get(f"/api/share/{s2['token']}").status_code == 200
    assert c.delete(f"/api/shares/{s2['share']['id']}").status_code == 204
    assert c.get(f"/api/share/{s2['token']}").status_code == 404
    assert c.post(f"/api/share/{s2['token']}/query", json={}).status_code == 404
    s3 = share(d)
    c.delete(f"/api/dashboards/{d['id']}")  # deleting the dashboard kills its links
    assert c.get(f"/api/share/{s3['token']}").status_code == 404


# ------------------------------------ what changed ------------------------------------
def _csv(df, name="next.csv"):
    buf = io.BytesIO()
    df.write_csv(buf)
    return {"file": (name, buf.getvalue(), "text/csv")}


def test_changes_after_refresh_and_seen():
    ds, _ = make(sample="messy_sales")
    plan = c.post(f"/api/datasets/{ds['id']}/clean/plan").json()
    ds = c.post(f"/api/datasets/{ds['id']}/clean/apply",
                json={"base_version": 0, "ops": [i["op"] for i in plan["items"] if i["safe"]]}).json()
    d = c.post("/api/dashboards", json={"dataset_id": ds["id"], "title": "M"}).json()
    d = do_patch(d, add(tile("rev", dims=("region",))), add(tile("n", dims=()) | {
        "query": {"metrics": ["row_count"]}, "chart": {"mark": "kpi", "y": "row_count"}}))
    assert c.get(f"/api/dashboards/{d['id']}/changes").json()["changed"] is False
    r = c.post(f"/api/datasets/{ds['id']}/refresh", files=_csv(messy_sales_next()))
    assert r.status_code == 200
    ch = c.get(f"/api/dashboards/{d['id']}/changes").json()
    assert ch["changed"] and ch["to_version"] > ch["from_version"]
    assert any(e["kind"] == "refresh" and e["report"]["ok"] for e in ch["entries"])
    kpi = next(t for t in ch["tiles"] if t["tile_id"] == "n")
    assert kpi["kind"] == "value" and kpi["after"] == r.json()["report"]["rows_after"] and kpi["before"] != kpi["after"]
    assert c.post(f"/api/dashboards/{d['id']}/changes/seen").status_code == 200
    assert c.get(f"/api/dashboards/{d['id']}/changes").json()["changed"] is False


# ------------------------------------ tenancy ------------------------------------
SECRET = "s" * 40


def hdr(sub):
    tok = jwt.encode({"sub": sub, "aud": "authenticated", "exp": int(time.time()) + 600}, SECRET, "HS256")
    return {"Authorization": f"Bearer {tok}"}


def test_dashboards_are_isolated_between_users(monkeypatch):
    monkeypatch.setattr(settings, "auth_jwt_secret", SECRET)
    a, b = hdr("alice"), hdr("bob")
    ds, d = make(headers=a)
    d = do_patch(d, add(tile("t")), h=a)
    s = c.post(f"/api/dashboards/{d['id']}/share", json={}, headers=a).json()
    base = f"/api/dashboards/{d['id']}"
    probes = [
        c.get(base, headers=b), c.delete(base, headers=b),
        c.post(f"{base}/patch", json={"base_version": 1, "ops": [{"op": "set_title", "title": "pwn"}]}, headers=b),
        c.post(f"{base}/undo", headers=b), c.post(f"{base}/redo", headers=b),
        c.post(f"{base}/query", json={}, headers=b), c.get(f"{base}/values/region", headers=b),
        c.post(f"{base}/edit", json={"instruction": "remove chart 1", "base_version": 1}, headers=b),
        c.get(f"{base}/changes", headers=b), c.post(f"{base}/changes/seen", headers=b),
        c.post(f"{base}/share", json={}, headers=b), c.get(f"{base}/shares", headers=b),
        c.delete(f"/api/shares/{s['share']['id']}", headers=b),
        c.post("/api/dashboards", json={"dataset_id": ds["id"], "title": "mine now"}, headers=b),
    ]
    assert [r.status_code for r in probes] == [404] * len(probes)
    assert c.get("/api/dashboards", headers=b).json() == []
    assert c.get(base).status_code == 401  # and no token is no access
    # alice's dashboard is intact and her share link still works for anonymous viewers
    assert c.get(base, headers=a).json()["spec"]["title"] == "Board"
    assert c.get(f"/api/share/{s['token']}").status_code == 200
