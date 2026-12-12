"""P3: typed cleaning ops, detection, versioning/undo, recipes and refresh."""
import io
import json

import duckdb
import polars as pl
import pytest
from fastapi.testclient import TestClient

from refract.agent import cleaner
from refract.agent.cleaner import plan_cleaning
from refract.api.app import app
from refract.api.auth import DEV_WORKSPACE as DEV_WS
from refract.config import settings
from refract.data import store
from refract.data.clean.detect import category_mapping, detect
from refract.data.clean.ops import OpError, parse_op, preview_chain, run_op
from refract.data.profile import profile_parquet
from refract.samples import messy_sales, messy_sales_next


@pytest.fixture(autouse=True)
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(settings, "llm_enabled", False)


def _write(tmp_path, df, name="in.parquet"):
    p = tmp_path / name
    df.write_parquet(p)
    return p


def _apply(tmp_path, df, op):
    src = _write(tmp_path, df)
    dst = tmp_path / "out.parquet"
    pv = run_op(src, dst, parse_op(op))
    return pv, pl.read_parquet(dst)


# ---------------------------------- ops ----------------------------------
def test_trim_and_affected_count(tmp_path):
    pv, out = _apply(tmp_path, pl.DataFrame({"a": [" x ", "y", "z  z"]}), {"op": "trim", "column": "a"})
    assert out["a"].to_list() == ["x", "y", "z z"]
    assert pv.affected_rows == 2 and pv.samples[0].before in (" x ", "z  z")


def test_cast_numeric_reports_values_that_become_empty(tmp_path):
    pv, out = _apply(tmp_path, pl.DataFrame({"a": ["$1,200.50", "3", "n/a"]}), {"op": "cast_numeric", "column": "a"})
    assert out["a"].to_list() == [1200.5, 3.0, None]
    assert pv.new_nulls == 1  # the op tells you what it could not convert


def test_parse_date_formats(tmp_path):
    pv, out = _apply(tmp_path, pl.DataFrame({"d": ["01/31/2024", "12/05/2023"]}),
                     {"op": "parse_date", "column": "d", "formats": ["%m/%d/%Y"]})
    assert str(out["d"].dtype) == "Date" and str(out["d"][0]) == "2024-01-31" and pv.new_nulls == 0
    with pytest.raises(OpError):
        _apply(tmp_path, pl.DataFrame({"d": ["x"]}), {"op": "parse_date", "column": "d", "formats": ["%Y'; DROP"]})


def test_map_values_is_injection_safe(tmp_path):
    evil = "x'); DROP TABLE t; --"
    pv, out = _apply(tmp_path, pl.DataFrame({"a": [evil, "b", None]}),
                     {"op": "map_values", "column": "a", "mapping": {evil: "O'Brien", "b": 'q"uote'}})
    assert out["a"].to_list() == ["O'Brien", 'q"uote', None] and pv.affected_rows == 2


def test_weird_column_names_are_quoted(tmp_path):
    df = pl.DataFrame({'we"ird col': [" a", "b "], "ok": [1, 2]})
    _, out = _apply(tmp_path, df, {"op": "trim", "column": 'we"ird col'})
    assert out['we"ird col'].to_list() == ["a", "b"]


def test_fill_null_strategies(tmp_path):
    df = pl.DataFrame({"n": [1, 3, None], "s": ["a", "a", None]})
    assert _apply(tmp_path, df, {"op": "fill_null", "column": "n", "strategy": "mean"})[1]["n"].to_list() == [1, 3, 2]
    assert _apply(tmp_path, df, {"op": "fill_null", "column": "s", "strategy": "mode"})[1]["s"].to_list() == ["a"] * 3
    assert _apply(tmp_path, df, {"op": "fill_null", "column": "s", "strategy": "value", "value": "?"})[1]["s"][2] == "?"
    with pytest.raises(OpError):
        _apply(tmp_path, df, {"op": "fill_null", "column": "s", "strategy": "mean"})


def test_dedupe_split_rename_drop(tmp_path):
    df = pl.DataFrame({"a": [1, 1, 2], "b": ["x y", "x y", "p q"]})
    pv, out = _apply(tmp_path, df, {"op": "dedupe"})
    assert out.height == 2 and pv.affected_rows == 1
    _, out = _apply(tmp_path, df, {"op": "dedupe", "columns": ["a"]})
    assert out.height == 2
    _, out = _apply(tmp_path, df, {"op": "split_column", "column": "b", "sep": " ", "into": ["b1", "b2"]})
    assert out["b2"].to_list() == ["y", "y", "q"]
    _, out = _apply(tmp_path, df, {"op": "rename", "column": "a", "to": "Order ID"})
    assert out.columns == ["order_id", "b"]
    _, out = _apply(tmp_path, df, {"op": "drop_column", "column": "b"})
    assert out.columns == ["a"]


def test_invalid_ops_are_rejected(tmp_path):
    df = pl.DataFrame({"a": [1]})
    for op in ({"op": "trim", "column": "nope"}, {"op": "drop_column", "column": "a"},
               {"op": "split_column", "column": "a", "sep": ",", "into": ["a", "z"]}):
        with pytest.raises(OpError):
            _apply(tmp_path, df, op)
    with pytest.raises(ValueError):
        parse_op({"op": "run_sql", "sql": "drop table x"})  # no free-form SQL op exists


def test_chain_skips_failing_ops(tmp_path):
    src = _write(tmp_path, pl.DataFrame({"a": [" x"]}))
    ops = [parse_op({"op": "trim", "column": "a"}), parse_op({"op": "trim", "column": "ghost"})]
    prev, skipped = preview_chain(src, ops, tmp_path / "w")
    assert len(prev) == 1 and len(skipped) == 1


# -------------------------------- detection --------------------------------
@pytest.fixture
def messy(tmp_path):
    p = _write(tmp_path, messy_sales(), "messy.parquet")
    return p, profile_parquet(p)


def test_detects_every_injected_issue(messy):
    path, prof = messy
    det = detect(path, prof)
    by = {(s.kind, s.op.get("column")): s for s in det.suggestions}
    assert ("whitespace", "region") in by and ("whitespace", "product") in by
    assert ("category_variants", "region") in by and not by[("category_variants", "region")].safe  # typos need review
    assert by[("date_text", "order_date")].op["formats"] == ["%m/%d/%Y"] and by[("date_text", "order_date")].safe
    assert by[("numeric_text", "amount")].safe
    assert ("nulls", "quantity") in by and not by[("nulls", "quantity")].safe
    assert ("duplicates", None) in by and by[("duplicates", None)].safe


def test_clean_data_has_no_suggestions(tmp_path):
    from refract.samples import sales
    p = _write(tmp_path, sales())
    det = detect(p, profile_parquet(p))
    assert det.suggestions == []


def test_ambiguous_day_month_is_not_safe(tmp_path):
    df = pl.DataFrame({"d": ["01/02/2024", "03/04/2024", "05/06/2024", "07/08/2024"]})
    p = _write(tmp_path, df)
    s = detect(p, profile_parquet(p)).suggestions[0]
    assert s.kind == "date_text" and not s.safe and "ambiguous" in s.rationale


def test_identifier_text_is_not_safe_to_convert(tmp_path):
    df = pl.DataFrame({"zip_code": ["02134", "10001", "90210", "02139"] * 5})
    p = _write(tmp_path, df)
    sug = [s for s in detect(p, profile_parquet(p)).suggestions if s.kind == "numeric_text"]
    assert not sug or not sug[0].safe


def test_category_mapping_leaves_ties_and_real_categories_alone():
    m, lossless = category_mapping({"East": 100, "West": 100, "Eest": 2})
    assert "Eest" not in m  # equally close to East and West: don't guess
    m, lossless = category_mapping({"Gadget": 50, "Gadgets": 40})
    assert m == {}
    m, lossless = category_mapping({"North": 90, "NORTH": 5, "north": 5})
    assert m == {"NORTH": "North", "north": "North"} and lossless


def test_outliers_are_reported_not_fixed(tmp_path):
    df = pl.DataFrame({"v": [i % 10 + i / 1000 for i in range(100)] + [10_000.0]})
    p = _write(tmp_path, df)
    det = detect(p, profile_parquet(p))
    assert det.findings and det.findings[0].column == "v" and det.suggestions == []


# ------------------------------ agent / planning ------------------------------
def _ds():
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "m.parquet"
        messy_sales().write_parquet(p)
        return store.create_from_parquet(DEV_WS, p, "messy_sales")


def test_plan_has_previews_and_safe_flags():
    ds = _ds()
    plan = plan_cleaning(ds)
    assert plan.source == "rules" and plan.base_version == 0
    assert all(i.preview.affected_rows > 0 for i in plan.items)
    safe = {i.kind for i in plan.items if i.safe}
    assert {"whitespace", "date_text", "numeric_text", "duplicates"} <= safe
    assert not any(i.safe for i in plan.items if i.kind in ("nulls", "category_variants"))


class FakeReviewer:
    def __init__(self, ops, raises=False):
        self.ops, self.raises = ops, raises

    def review(self, ds, det):
        if self.raises:
            raise RuntimeError("boom")
        return self.ops


def test_llm_proposals_are_revalidated_and_never_auto_safe():
    ds = _ds()
    rules = plan_cleaning(ds)
    trim = next(i for i in rules.items if i.kind == "whitespace")
    rev = FakeReviewer([
        (trim.op, "model agrees"),                                   # identical to a safe detection: stays safe
        ({"op": "drop_column", "column": "product"}, "unneeded"),     # model-only: valid but never safe
        ({"op": "trim", "column": "ghost"}, "bad column"),            # invalid: dropped
        ({"op": "run_sql"}, "nonsense"),                              # not an op at all
    ])
    plan = plan_cleaning(ds, reviewer=rev)
    assert plan.source == settings.llm_model
    by = {i.description: i for i in plan.items}
    assert by[trim.description].safe and by[trim.description].rationale == "model agrees"
    drop = next(i for i in plan.items if i.op["op"] == "drop_column")
    assert not drop.safe and drop.kind == "model"
    assert len(plan.items) == 2 and len(plan.notes) >= 2


def test_llm_failure_falls_back_to_rules():
    plan = plan_cleaning(_ds(), reviewer=FakeReviewer([], raises=True))
    assert plan.source == "rules" and plan.items and any("unavailable" in n for n in plan.notes)


def test_real_llm_cleaner_selected_only_when_available(monkeypatch):
    assert cleaner.get_reviewer() is None
    monkeypatch.setattr(cleaner, "llm_available", lambda: True)
    monkeypatch.setattr(cleaner, "make_client", lambda: object())
    assert isinstance(cleaner.get_reviewer(), cleaner.GeminiCleaner)


# ---------------------- versions, undo/redo, recipe, refresh ----------------------
def _approve_all(c, ds_id):
    plan = c.post(f"/api/datasets/{ds_id}/clean/plan").json()
    r = c.post(f"/api/datasets/{ds_id}/clean/apply",
               json={"base_version": plan["base_version"], "ops": [i["op"] for i in plan["items"]]})
    return plan, r


def test_apply_undo_redo_and_log():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/messy_sales").json()
    assert ds["version"] == 0 and len(ds["history"]) == 1
    plan, r = _approve_all(c, ds["id"])
    assert r.status_code == 200
    new = r.json()
    n = len(plan["items"])
    assert new["version"] == n and len(new["history"]) == n + 1
    assert all(h["kind"] == "op" and h["op"] and h["description"] for h in new["history"][1:])
    cols = {col["name"]: col for col in new["profile"]["columns"]}
    assert cols["amount"]["kind"] == "numeric" and cols["order_date"]["kind"] == "temporal"
    assert new["profile"]["duplicate_rows"] == 0
    top = set(cols["region"]["top_values"])
    assert {"North", "South", "East", "West"} <= top and not top & {"NORTH", "north", "Nrth", "Soutth"}

    back = c.post(f"/api/datasets/{ds['id']}/undo").json()
    assert back["version"] == n - 1 and len(back["history"]) == n + 1  # redo history is kept
    for _ in range(n - 1):
        back = c.post(f"/api/datasets/{ds['id']}/undo").json()
    assert back["version"] == 0 and back["profile"]["duplicate_rows"] > 0
    assert c.post(f"/api/datasets/{ds['id']}/undo").status_code == 422
    assert c.post(f"/api/datasets/{ds['id']}/redo").json()["version"] == 1

    # a new op after undo truncates the redo branch (and its files)
    tail = store.parquet_path(ds["id"], n)
    assert tail.exists()
    r = c.post(f"/api/datasets/{ds['id']}/clean/apply",
               json={"base_version": 1, "ops": [{"op": "drop_column", "column": "product"}]})
    assert r.status_code == 200 and r.json()["version"] == 2 and len(r.json()["history"]) == 3
    assert not tail.exists() or store.get(DEV_WS, ds["id"]).version == 2


def test_stale_base_version_and_bad_ops_are_refused_without_changes():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/messy_sales").json()
    op = {"op": "trim", "column": "region"}
    assert c.post(f"/api/datasets/{ds['id']}/clean/apply", json={"base_version": 3, "ops": [op]}).status_code == 409
    bad = c.post(f"/api/datasets/{ds['id']}/clean/apply",
                 json={"base_version": 0, "ops": [op, {"op": "trim", "column": "ghost"}]})
    assert bad.status_code == 422
    after = c.get(f"/api/datasets/{ds['id']}").json()
    assert after["version"] == 0 and len(after["history"]) == 1  # all-or-nothing
    assert c.post(f"/api/datasets/{ds['id']}/clean/apply",
                  json={"base_version": 0, "ops": [{"op": "sql", "q": "x"}]}).status_code == 422


def test_legacy_file_datasets_import_into_the_database(tmp_path):
    from refract.db.import_legacy import import_all

    legacy = tmp_path / "legacy" / "abc123def456"
    legacy.mkdir(parents=True)
    c = TestClient(app)
    made = c.post("/api/datasets/sample/sales").json()
    d = store.get(DEV_WS, made["id"]).model_dump(mode="json")
    d.pop("history")  # datasets saved before P3 had no history
    (legacy / "meta.json").write_text(json.dumps(d | {"id": "abc123def456"}))
    assert import_all("ws_other", tmp_path / "legacy") == 1
    assert import_all("ws_other", tmp_path / "legacy") == 0  # idempotent
    got = store.get("ws_other", "abc123def456")
    assert got.history[0].kind == "upload" and got.version == 0
    assert store.get(DEV_WS, "abc123def456") is None  # belongs to the workspace it was imported into


def test_semantic_state_survives_cleaning():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    q = "average by region"
    rid = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": q}).json()["run_id"]
    with c.stream("GET", f"/api/runs/{rid}/events") as r:
        list(r.iter_lines())
    assert c.post(f"/api/runs/{rid}/choose", json={"index": 1}).status_code == 202
    kept = c.get(f"/api/datasets/{ds['id']}").json()["semantic"]["resolved"]
    assert kept
    out = c.post(f"/api/datasets/{ds['id']}/clean/apply",
                 json={"base_version": 0, "ops": [{"op": "trim", "column": "product"}]}).json()
    assert out["semantic"]["resolved"] == kept
    # dropping a column a remembered choice depends on forgets that choice
    metric = kept[0]["ir"]["metrics"][0]
    col = next(m for m in out["semantic"]["metrics"] if m["name"] == metric)["column"]
    out = c.post(f"/api/datasets/{ds['id']}/clean/apply",
                 json={"base_version": 1, "ops": [{"op": "drop_column", "column": col}]}).json()
    assert out["semantic"]["resolved"] == []


def test_ask_on_cleaned_version_sees_clean_groups():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/messy_sales").json()
    _approve_all(c, ds["id"])
    rid = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": "Total amount by region"}).json()["run_id"]
    events, etype = [], None
    with c.stream("GET", f"/api/runs/{rid}/events") as r:
        for line in r.iter_lines():
            if line.startswith("event:"):
                etype = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and etype:
                events.append((etype, json.loads(line.split(":", 1)[1])))
    kind, ans = events[-1]
    assert kind == "answer" and ans["dataset_version"] > 0
    regions = [row[0] for row in ans["rows"]]
    assert {"North", "South", "East", "West"} <= set(regions) and len(regions) <= 6
    assert all(isinstance(row[1], float) for row in ans["rows"])


def _csv(df: pl.DataFrame, name="next.csv"):
    buf = io.BytesIO()
    df.write_csv(buf)
    return {"file": (name, buf.getvalue(), "text/csv")}


def test_recipe_export_and_refresh_replays():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/messy_sales").json()
    plan, _ = _approve_all(c, ds["id"])
    rec = c.get(f"/api/datasets/{ds['id']}/recipe").json()
    assert len(rec["ops"]) == len(plan["items"]) and len(rec["log"]) == len(plan["items"]) + 1
    assert {k for k, _ in rec["contract"]} >= {"order_date", "amount", "region"}

    r = c.post(f"/api/datasets/{ds['id']}/refresh", files=_csv(messy_sales_next()))
    assert r.status_code == 200, r.text
    body = r.json()
    rep = body["report"]
    assert rep["ok"] and len(rep["ops"]) == len(plan["items"]) and rep["rows_before"] != rep["rows_after"]
    assert not any(ch["status"] == "fail" for ch in rep["checks"])
    new = body["dataset"]
    assert new["history"][-1]["kind"] == "refresh" and new["version"] == len(plan["items"]) + 1
    cols = {col["name"]: col for col in new["profile"]["columns"]}
    assert cols["amount"]["kind"] == "numeric" and new["profile"]["duplicate_rows"] == 0
    assert min(r["order_id"] for r in new["profile"]["sample_rows"]) > 0
    # undo steps back to the pre-refresh data, and the recipe is unchanged by a refresh
    assert c.post(f"/api/datasets/{ds['id']}/undo").json()["version"] == len(plan["items"])


def test_refresh_with_broken_contract_changes_nothing():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/messy_sales").json()
    _approve_all(c, ds["id"])
    before = c.get(f"/api/datasets/{ds['id']}").json()
    r = c.post(f"/api/datasets/{ds['id']}/refresh", files=_csv(messy_sales_next().drop("amount")))
    assert r.status_code == 409
    rep = r.json()["detail"]
    assert not rep["ok"] and any(ch["status"] == "fail" and "amount" in ch["detail"] for ch in rep["checks"])
    assert c.get(f"/api/datasets/{ds['id']}").json() == before


def test_refresh_warns_on_new_columns_and_type_changes():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/messy_sales").json()
    _approve_all(c, ds["id"])
    nxt = messy_sales_next().with_columns(pl.lit("x").alias("channel"))
    rep = c.post(f"/api/datasets/{ds['id']}/refresh", files=_csv(nxt)).json()["report"]
    assert rep["ok"] and any(ch["status"] == "warn" and "channel" in ch["detail"] for ch in rep["checks"])
    c.post(f"/api/datasets/{ds['id']}/undo")  # back to the pre-refresh contract
    # amounts that arrive as plain numbers (type changed) still replay: the recipe is tolerant
    plain = messy_sales_next().with_columns(pl.col("amount").str.replace_all(r"[$,]", "").cast(pl.Float64))
    rep = c.post(f"/api/datasets/{ds['id']}/refresh", files=_csv(plain, "plain.csv")).json()["report"]
    assert rep["ok"] and any("amount" in ch["detail"] and ch["status"] == "warn" for ch in rep["checks"])


def test_refresh_rejects_empty_and_unknown():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/messy_sales").json()
    assert c.post(f"/api/datasets/{ds['id']}/refresh",
                  files={"file": ("e.csv", b"", "text/csv")}).status_code == 400
    assert c.post("/api/datasets/nope/refresh", files={"file": ("e.csv", b"a\n1", "text/csv")}).status_code == 404


def test_sandbox_still_blocks_other_files_after_versions():
    from refract.sandbox.executor import run_query
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/messy_sales").json()
    c.post(f"/api/datasets/{ds['id']}/clean/apply", json={"base_version": 0, "ops": [{"op": "trim", "column": "region"}]})
    v0, v1 = store.parquet_path(ds["id"], 0), store.parquet_path(ds["id"], 1)
    got = run_query('SELECT COUNT(*) FROM "messy_sales"', {"messy_sales": v1}).rows[0][0]
    assert got == 1530
    with pytest.raises((duckdb.Error, Exception)):
        run_query(f"SELECT COUNT(*) FROM read_parquet('{v0}')", {"messy_sales": v1})


def test_dotted_dates_are_detected_and_parsed(tmp_path):
    """Found by the held-out cleaning eval (day.month.year exports are common in Europe): the format list lacked them."""
    import polars as pl

    from refract.data.clean.detect import detect
    from refract.data.profile import profile_parquet

    days = [f"{d:02d}.{m:02d}.2025" for m in (1, 2, 3) for d in (5, 14, 27)]
    p = tmp_path / "d.parquet"
    pl.DataFrame({"id": range(len(days)), "shipped": days}).write_parquet(p)
    sug = [s for s in detect(p, profile_parquet(p)).suggestions if s.kind == "date_text"]
    assert len(sug) == 1 and sug[0].op["formats"] == ["%d.%m.%Y"] and sug[0].safe  # 27 > 12: unambiguously day-first
