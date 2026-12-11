"""P5: driver analysis ("Why?"), narration guard, suggestions, feedback -> eval candidates, tenancy."""
import json
import time
from datetime import date

import jwt
import polars as pl
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from refract.agent import runs
from refract.agent.interpreter import RuleInterpreter
from refract.analysis import narrate as narrate_mod
from refract.analysis.drivers import (
    WhyError,
    analyse,
    asked_direction,
    bucket,
    is_why_question,
    resolve_periods,
    strip_why,
)
from refract.analysis.suggest import suggest
from refract.api.app import app
from refract.config import settings
from refract.data.profile import profile_parquet
from refract.data.semantic import infer_semantic_layer
from refract.db import Base, get_engine, migrate
from refract.samples import SAMPLES
from refract.spec import QueryIR

c = TestClient(app)


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "llm_enabled", False)
    runs._RUNS.clear()


def prep(tmp_path, df: pl.DataFrame, table="t"):
    p = tmp_path / f"{table}.parquet"
    df.write_parquet(p)
    prof = profile_parquet(p)
    return p, prof, infer_semantic_layer(table, prof)


def story() -> pl.DataFrame:
    """Hand-computed: Jan total 300, Feb total 210. South fell 150 -> 60 (-90 = 100% of the change), all in Gold."""
    rows = [
        (date(2025, 1, 1), "North", "Gold", 100), (date(2025, 1, 6), "North", "Basic", 50),
        (date(2025, 1, 7), "South", "Gold", 100), (date(2025, 1, 8), "South", "Basic", 50),
        (date(2025, 2, 5), "North", "Gold", 100), (date(2025, 2, 6), "North", "Basic", 50),
        (date(2025, 2, 7), "South", "Gold", 20), (date(2025, 2, 8), "South", "Basic", 40),
        (date(2025, 3, 5), "North", "Gold", 10),  # March is partial: it must be left out
    ]
    return pl.DataFrame(rows, schema=["d", "region", "tier", "amount"], orient="row")


def test_hand_computed_drivers(tmp_path):
    p, prof, layer = prep(tmp_path, story())
    r = analyse(ir=QueryIR(metrics=["total_amount"]), layer=layer, profile=prof, path=p, grain="month")
    assert (r.previous.label, r.current.label) == ("Jan 2025", "Feb 2025")
    assert (r.before, r.after, r.delta) == (300, 210, -90) and r.direction == "down"
    assert r.pct == pytest.approx(-0.3)
    assert any("incomplete" in n for n in r.notes)
    top = r.drivers[0]
    assert (top.dimension, top.value, top.delta) == ("region", "South", -90)
    assert top.share == pytest.approx(1.0)
    assert top.drill and (top.drill.dimension, top.drill.value) == ("tier", "Gold")
    assert top.drill.delta == -80 and top.drill.share == pytest.approx(80 / 90)
    assert r.verdict.status == "verified"  # leaving a trailing partial period out is correct, not a caveat
    assert all(c.status != "fail" for c in r.verdict.checks)
    # every claim carries the queries that produced it, and those queries are real SQL over the table
    assert {c.id for c in r.claims} >= {"total", "d:region:South", "d:region:South/tier:Gold"}
    assert all(q.sql.startswith("SELECT") and 'FROM "t"' in q.sql for cl in r.claims for q in cl.queries)


def test_segment_changes_reconcile_to_the_total(tmp_path):
    p, prof, layer = prep(tmp_path, story())
    for metric in ("total_amount", "avg_amount", "row_count"):
        r = analyse(ir=QueryIR(metrics=[metric]), layer=layer, profile=prof, path=p, grain="month")
        for t in r.tables:
            assert sum(s.delta for s in t.segments) == pytest.approx(r.delta), (metric, t.dimension)


def test_average_is_split_into_mix_and_rate(tmp_path):
    p, prof, layer = prep(tmp_path, story())
    r = analyse(ir=QueryIR(metrics=["avg_amount"]), layer=layer, profile=prof, path=p, grain="month")
    assert (r.before, r.after) == (75, 52.5)
    for t in r.tables:
        for s in t.segments:
            assert s.mix is not None and s.rate is not None
            assert s.mix + s.rate == pytest.approx(s.delta)


def test_non_additive_metric_gets_no_shares_and_a_caveat(tmp_path):
    df = story().with_columns(pl.Series("uid", range(9)))
    p, prof, layer = prep(tmp_path, df)
    r = analyse(ir=QueryIR(metrics=["distinct_uid"]), layer=layer, profile=prof, path=p, grain="month")
    assert not r.additive and r.verdict.status == "caveat"
    assert all(s.share is None for t in r.tables for s in t.segments)


def test_a_fixed_filter_is_respected_and_pins_its_dimension(tmp_path):
    p, prof, layer = prep(tmp_path, story())
    ir = QueryIR(metrics=["total_amount"], filters=[{"field": "region", "op": "eq", "value": "North"}])
    r = analyse(ir=ir, layer=layer, profile=prof, path=p, grain="month")
    assert (r.before, r.after) == (150, 150) and r.direction == "flat" and r.drivers == []
    assert "region" not in [t.dimension for t in r.tables]


def test_no_time_column_and_single_period_are_honest_errors(tmp_path):
    p, prof, layer = prep(tmp_path, story().drop("d"))
    with pytest.raises(WhyError, match="no date column"):
        analyse(ir=QueryIR(metrics=["total_amount"]), layer=layer, profile=prof, path=p)
    one = story().filter(pl.col("d") < date(2025, 2, 1))
    p, prof, layer = prep(tmp_path, one, "one")
    with pytest.raises(WhyError):
        analyse(ir=QueryIR(metrics=["total_amount"]), layer=layer, profile=prof, path=p, grain="month")


def test_period_resolution_edges():
    g, cur, prev, notes = resolve_periods(date(2024, 1, 1), date(2025, 12, 12), None)
    assert (g, cur.label, prev.label) == ("month", "Nov 2025", "Oct 2025") and notes
    g, cur, prev, _ = resolve_periods(date(2024, 1, 1), date(2025, 12, 31), None)
    assert cur.label == "Dec 2025"  # complete: kept
    g, cur, prev, _ = resolve_periods(date(2024, 1, 1), date(2025, 12, 31), None, point="2025-03-17")
    assert (cur.label, prev.label) == ("Mar 2025", "Feb 2025")
    assert bucket(date(2025, 3, 5), "week") == (date(2025, 3, 3), date(2025, 3, 9))  # Monday-based
    with pytest.raises(WhyError):
        resolve_periods(date(2025, 1, 1), date(2025, 3, 1), "month", point="2030-01-01")


def test_a_clicked_unfinished_period_is_flagged_as_a_caveat(tmp_path):
    p, prof, layer = prep(tmp_path, story())
    r = analyse(ir=QueryIR(metrics=["total_amount"]), layer=layer, profile=prof, path=p, grain="month",
                point="2025-03-05")
    assert r.current.label == "Mar 2025" and r.verdict.status == "caveat"


def test_why_phrases():
    assert is_why_question("Why did revenue drop last month?") and not is_why_question("Revenue by month")
    assert asked_direction("why did sales fall") == "down" and asked_direction("why did sales rise") == "up"
    assert asked_direction("why did sales change") is None
    assert strip_why("Why did revenue drop last month?") == "revenue"
    assert strip_why("what drove the decline in total amount") == "total amount"


# ------------------------------------ the planted story ------------------------------------
@pytest.fixture
def retail(tmp_path):
    return prep(tmp_path, SAMPLES["retail"](), "retail")


def test_retail_planted_driver_is_found(retail):
    p, prof, layer = retail
    r = analyse(ir=QueryIR(metrics=["total_amount"]), layer=layer, profile=prof, path=p)
    assert (r.previous.label, r.current.label) == ("Oct 2025", "Nov 2025") and r.direction == "down"
    top = r.drivers[0]
    assert (top.dimension, top.value) == ("region", "West")
    assert top.drill is not None and (top.drill.dimension, top.drill.value) == ("segment", "Enterprise")
    assert top.share is not None and top.share > 0.9
    assert r.verdict.status == "verified"


def test_why_question_runs_through_ask_with_keyword_mode(retail):
    ds = c.post("/api/datasets/sample/retail").json()
    rid = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": "Why did revenue drop?"}).json()["run_id"]
    ev = _events(rid)
    last = ev[-1]
    assert last[0] == "why"
    res = last[1]["result"]
    assert res["metric"] == "total_amount" and res["drivers"][0]["value"] == "West"
    assert res["narration_source"] == "template" and len(res["narration"]) >= 2
    assert all(n["claims"] for n in res["narration"])
    assert res["asked_direction"] == "down" and res["direction"] == "down"


def test_asked_direction_mismatch_is_called_out(retail):
    ds = c.post("/api/datasets/sample/retail").json()
    rid = c.post(f"/api/datasets/{ds['id']}/why", json={
        "question": "Why did revenue rise?", "ir": {"metrics": ["total_amount"]}}).json()["run_id"]
    # the ir-based path has no keyword direction guard of its own, but asked_direction reads the question
    res = _events(rid)[-1][1]["result"]
    assert any("actually" in n["text"] for n in res["narration"])


def test_why_with_an_unknown_metric_asks_instead_of_guessing():
    ds = c.post("/api/datasets/sample/retail").json()
    rid = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": "Why did morale drop?"}).json()["run_id"]
    assert _events(rid)[-1][0] == "clarify"


def test_why_on_a_dataset_without_dates_is_a_clear_message(tmp_path):
    raw = b"a,b\nx,1\ny,2\nz,3\n"
    ds = c.post("/api/datasets", files={"file": ("n.csv", raw)}).json()
    rid = c.post(f"/api/datasets/{ds['id']}/why", json={"ir": {"metrics": ["total_b"]}}).json()["run_id"]
    kind, data = _events(rid)[-1]
    assert kind == "clarify" and "no date column" in data["message"]


def test_why_validates_its_input():
    ds = c.post("/api/datasets/sample/retail").json()
    assert c.post(f"/api/datasets/{ds['id']}/why", json={}).status_code == 422
    assert c.post(f"/api/datasets/{ds['id']}/why", json={"question": "why?", "point": "not-a-date"}).status_code == 422
    assert c.post(f"/api/datasets/{ds['id']}/why",
                  json={"question": "why?", "periods": {"current_start": "2025-01-01"}}).status_code == 422
    assert c.post("/api/datasets/nope/why", json={"question": "why did x drop"}).status_code == 404


def test_tile_why_merges_dashboard_filters(retail):
    ds = c.post("/api/datasets/sample/retail").json()
    d = c.post("/api/dashboards", json={"dataset_id": ds["id"], "title": "t"}).json()
    tile = {"id": "t1", "query": {"metrics": ["total_amount"], "dimensions": ["region"]},
            "chart": {"mark": "bar", "x": "region", "y": "total_amount"}, "question": "Revenue by region"}
    d = c.post(f"/api/dashboards/{d['id']}/patch", json={"base_version": d["version"], "ops": [
        {"op": "add_tile", "tile": tile}, {"op": "add_filter", "filter": {"id": "f1", "field": "channel", "type": "select"}}]}).json()
    rid = c.post(f"/api/dashboards/{d['id']}/tiles/t1/why", json={"filters": {"f1": "Online"}}).json()["run_id"]
    res = _events(rid)[-1][1]["result"]
    assert res["filters_note"] and "channel" in res["filters_note"]
    assert c.post(f"/api/dashboards/{d['id']}/tiles/nope/why", json={}).status_code == 404


def _events(run_id: str) -> list[tuple[str, dict]]:
    text = c.get(f"/api/runs/{run_id}/events").text
    out, ev = [], None
    for line in text.splitlines():
        if line.startswith("event:"):
            ev = line[6:].strip()
        elif line.startswith("data:") and ev:
            out.append((ev, json.loads(line[5:])))
    return out


# ------------------------------------ narration guard ------------------------------------
def _result(retail):
    p, prof, layer = retail
    return analyse(ir=QueryIR(metrics=["total_amount"]), layer=layer, profile=prof, path=p)


def test_validate_drops_invented_numbers_and_unknown_claims(retail):
    r = _result(retail)
    total = r.claims[0].summary
    good = {"text": total, "claims": ["total"]}
    bad_number = {"text": "Total amount fell by 99,999 overall.", "claims": ["total"]}
    bad_claim = {"text": total, "claims": ["made-up"]}
    no_claim = {"text": total, "claims": []}
    glitch = {"text": "The typical swing is about q6% a month.", "claims": ["total"]}
    kept = narrate_mod.validate(r, [good, bad_number, bad_claim, no_claim, glitch])
    assert kept == [good]
    quarter = {"text": "Compare Q4 with Q3.", "claims": ["total"]}  # a letter+digit token is fine if the claims say it
    r.claims[0].summary += " (Q4 vs Q3)"
    assert narrate_mod.validate(r, [quarter]) == [quarter]


def test_llm_narration_is_used_only_when_it_is_grounded(retail, monkeypatch):
    r = _result(retail)
    ok = [{"text": r.claims[0].summary, "claims": ["total"]},
          {"text": f"{r.drivers[0].dimension_label}: {r.drivers[0].value} drove it.", "claims": [r.drivers[0].claim_id]}]
    monkeypatch.setattr(narrate_mod, "_gemini", lambda _r: ok)
    out = narrate_mod.narrate(_result(retail), use_llm=True)
    assert out.narration_source == settings.llm_model and out.narration == ok

    lies = [{"text": "Revenue fell 73% because of a recall.", "claims": ["total"]},
            {"text": "It fell by 12,345.", "claims": ["total"]}]
    monkeypatch.setattr(narrate_mod, "_gemini", lambda _r: lies)
    out = narrate_mod.narrate(_result(retail), use_llm=True)
    assert out.narration_source == "template"

    def boom(_r):
        raise RuntimeError("quota")
    monkeypatch.setattr(narrate_mod, "_gemini", boom)
    assert narrate_mod.narrate(_result(retail), use_llm=True).narration_source == "template"


# ------------------------------------ suggestions ------------------------------------
@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_every_suggestion_is_answered_directly_by_the_keyword_interpreter(name, tmp_path):
    p, prof, layer = prep(tmp_path, SAMPLES[name](), name)
    sugg = suggest(layer, prof, p)
    assert 3 <= len(sugg) <= 6 and len({s.question for s in sugg}) == len(sugg)
    for s in sugg:
        if s.kind == "why":
            assert is_why_question(s.question) and RuleInterpreter().interpret(strip_why(s.question), layer).ir
            continue
        i = RuleInterpreter().interpret(s.question, layer)
        assert i.ir is not None and not i.alternatives and i.confidence >= 0.5, s.question
        assert s.reason


def test_why_is_suggested_only_when_the_metric_really_moved(tmp_path):
    p, prof, layer = prep(tmp_path, SAMPLES["retail"](), "retail")
    assert any(s.kind == "why" and "drop" in s.question for s in suggest(layer, prof, p))
    flat = story().filter(pl.col("region") == "North")  # North: 150 -> 150
    p, prof, layer = prep(tmp_path, flat.filter(pl.col("d") < date(2025, 3, 1)), "flat")
    assert not any(s.kind == "why" for s in suggest(layer, prof, p))


def test_suggestions_endpoint():
    ds = c.post("/api/datasets/sample/retail").json()
    got = c.get(f"/api/datasets/{ds['id']}/suggestions").json()
    assert got and {"question", "kind", "reason"} <= set(got[0])
    assert c.get("/api/datasets/nope/suggestions").status_code == 404


# ------------------------------------ feedback ------------------------------------
def _answer(question="total amount by region", sample="sales"):
    ds = c.post(f"/api/datasets/sample/{sample}").json()
    rid = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": question}).json()["run_id"]
    _events(rid)
    return ds, rid


def test_feedback_snapshot_comes_from_the_server_and_is_upserted():
    _, rid = _answer()
    r = c.put(f"/api/runs/{rid}/feedback", json={"verdict": "down", "reasons": ["wrong_number", "wrong_number"],
                                                  "comment": " totals look low ", "snapshot": {"sql": "evil"}})
    assert r.status_code == 200
    fb = r.json()
    assert fb["kind"] == "answer" and fb["reasons"] == ["wrong_number"] and fb["comment"] == "totals look low"
    assert fb["snapshot"]["sql"].startswith("SELECT") and "evil" not in json.dumps(fb["snapshot"])
    assert fb["snapshot"]["verification"]["status"] and fb["dataset_name"] == "sales"
    again = c.put(f"/api/runs/{rid}/feedback", json={"verdict": "up"}).json()
    assert again["id"] == fb["id"] and again["verdict"] == "up" and again["reasons"] == [] and again["comment"] == ""
    assert len(c.get("/api/feedback").json()) == 1
    assert c.get(f"/api/runs/{rid}/feedback").json()["verdict"] == "up"
    assert c.delete(f"/api/runs/{rid}/feedback").status_code == 204
    assert c.get(f"/api/runs/{rid}/feedback").json() is None


def test_feedback_input_validation_and_unfinished_runs():
    ds, rid = _answer()
    assert c.put(f"/api/runs/{rid}/feedback", json={"verdict": "meh"}).status_code == 422
    assert c.put(f"/api/runs/{rid}/feedback", json={"verdict": "down", "reasons": ["nope"]}).status_code == 422
    assert c.put(f"/api/runs/{rid}/feedback", json={"verdict": "down", "comment": "x" * 1001}).status_code == 422
    assert c.put("/api/runs/missing/feedback", json={"verdict": "up"}).status_code == 404
    live = runs.create(runs._RUNS[rid].workspace_id, ds["id"], "pending")
    assert c.put(f"/api/runs/{live.id}/feedback", json={"verdict": "up"}).status_code == 409


def test_why_feedback_snapshots_the_claims_and_cannot_become_an_eval_case():
    ds = c.post("/api/datasets/sample/retail").json()
    rid = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": "why did revenue drop"}).json()["run_id"]
    _events(rid)
    fb = c.put(f"/api/runs/{rid}/feedback", json={"verdict": "down", "reasons": ["misunderstood"]}).json()
    assert fb["kind"] == "why" and fb["snapshot"]["drivers"][0]["path"][0] == ["region", "West"]
    assert fb["snapshot"]["claims"][0]["queries"][0].startswith("SELECT")
    r = c.patch(f"/api/feedback/{fb['id']}", json={"expected": {"kind": "unanswerable"}})
    assert r.status_code == 422


def test_triage_validates_sql_and_export_matches_the_eval_format():
    _, rid = _answer("total amount by region")
    fb = c.put(f"/api/runs/{rid}/feedback", json={"verdict": "down", "reasons": ["wrong_number"]}).json()
    # accepting a 👎 without saying what was right is refused
    assert c.patch(f"/api/feedback/{fb['id']}", json={"triage": "accepted"}).status_code == 422
    for bad in ("DROP TABLE sales", "SELECT * FROM read_csv('/etc/passwd')", "SELECT nope FROM sales"):
        r = c.patch(f"/api/feedback/{fb['id']}", json={"expected": {"kind": "sql", "sql": bad}})
        assert r.status_code == 422, bad
    good = "SELECT region, SUM(amount) AS total FROM sales GROUP BY region"
    r = c.patch(f"/api/feedback/{fb['id']}", json={"expected": {"kind": "sql", "sql": good}, "triage": "accepted"})
    assert r.status_code == 200 and r.json()["triage"] == "accepted"
    exp = c.get("/api/feedback/export").json()
    assert len(exp) == 1
    item = exp[0]
    assert item["dataset"] == "sales" and item["split"] == "dev" and item["category"] == "group"
    assert item["reference_sql"] == good and item["source"] == "feedback" and item["feedback_id"] == fb["id"]
    assert c.patch(f"/api/feedback/{fb['id']}", json={"triage": "rejected"}).json()["triage"] == "rejected"
    assert c.get("/api/feedback/export").json() == []
    # changing the vote re-opens triage
    c.patch(f"/api/feedback/{fb['id']}", json={"triage": "accepted"})
    c.put(f"/api/runs/{rid}/feedback", json={"verdict": "up"})
    again = c.get("/api/feedback").json()[0]
    assert again["triage"] == "new" and again["expected"] is None


def test_thumbs_up_is_accepted_with_its_own_sql_and_other_kinds_export():
    _, rid = _answer("What is the total revenue?")
    fb = c.put(f"/api/runs/{rid}/feedback", json={"verdict": "up"}).json()
    assert c.patch(f"/api/feedback/{fb['id']}", json={"triage": "accepted"}).status_code == 200
    _, rid2 = _answer("What is our profit margin?")
    fb2 = c.put(f"/api/runs/{rid2}/feedback", json={"verdict": "down", "reasons": ["other"]}).json()
    assert fb2["snapshot"]["outcome"] in ("clarify", "answer")
    c.patch(f"/api/feedback/{fb2['id']}", json={"expected": {"kind": "unanswerable"}, "triage": "accepted"})
    cats = {i["category"] for i in c.get("/api/feedback/export").json()}
    assert "unanswerable" in cats and "aggregation" in cats
    amb = c.patch(f"/api/feedback/{fb2['id']}", json={"expected": {"kind": "ambiguous", "readings": ["SELECT 1"]}})
    assert amb.status_code == 422  # needs two readings


SECRET = "f" * 40


def _hdr(sub):
    tok = jwt.encode({"sub": sub, "aud": "authenticated", "exp": int(time.time()) + 600}, SECRET, "HS256")
    return {"Authorization": f"Bearer {tok}"}


def test_feedback_why_and_suggestions_are_tenant_isolated(monkeypatch):
    monkeypatch.setattr(settings, "auth_jwt_secret", SECRET)
    a, b = _hdr("alice"), _hdr("bob")
    ds = c.post("/api/datasets/sample/retail", headers=a).json()
    rid = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": "why did revenue drop"}, headers=a).json()["run_id"]
    c.get(f"/api/runs/{rid}/events", headers=a)
    fb = c.put(f"/api/runs/{rid}/feedback", json={"verdict": "down"}, headers=a).json()
    # Bob can't see, vote on, triage, export, explain or get suggestions for Alice's things
    assert c.put(f"/api/runs/{rid}/feedback", json={"verdict": "up"}, headers=b).status_code == 404
    assert c.get(f"/api/runs/{rid}/feedback", headers=b).json() is None
    assert c.get("/api/feedback", headers=b).json() == []
    assert c.get("/api/feedback/export", headers=b).json() == []
    assert c.patch(f"/api/feedback/{fb['id']}", json={"triage": "rejected"}, headers=b).status_code == 404
    assert c.delete(f"/api/runs/{rid}/feedback", headers=b).status_code == 404
    assert c.post(f"/api/datasets/{ds['id']}/why", json={"question": "why did x drop"}, headers=b).status_code == 404
    assert c.get(f"/api/datasets/{ds['id']}/suggestions", headers=b).status_code == 404
    assert c.get("/api/feedback", headers=a).json()[0]["id"] == fb["id"]
    assert c.get("/api/feedback", headers={}).status_code == 401


def test_migration_0002_up_down_up():
    eng = get_engine()
    with eng.begin() as conn:
        Base.metadata.drop_all(conn)
    migrate.upgrade()
    assert "feedback" in sa.inspect(eng).get_table_names()
    migrate.downgrade("0001")
    assert "feedback" not in sa.inspect(eng).get_table_names() and "datasets" in sa.inspect(eng).get_table_names()
    migrate.upgrade()
    cols = [ix["column_names"] for ix in sa.inspect(eng).get_indexes("feedback")]
    assert ["workspace_id"] in cols
