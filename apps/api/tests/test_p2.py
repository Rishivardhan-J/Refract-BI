"""P2: refraction, verifier, repair loop, custom SQL."""
import json

import pytest
from fastapi.testclient import TestClient

from refract.agent import interpreter as I
from refract.agent.interpreter import Alternative, Interpretation, RuleInterpreter
from refract.agent.verify import Judgement, verify
from refract.api.app import app
from refract.config import settings
from refract.data.compiler import compile_ir
from refract.data.profile import profile_parquet
from refract.data.semantic import infer_semantic_layer
from refract.samples import sales
from refract.sandbox.executor import run_query
from refract.spec import QueryIR


@pytest.fixture(autouse=True)
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(settings, "llm_enabled", False)


@pytest.fixture
def env(tmp_path):
    p = tmp_path / "sales.parquet"
    sales().write_parquet(p)
    prof = profile_parquet(p)
    return p, prof, infer_semantic_layer("sales", prof)


def _run(env, ir, rows=None, columns=None, truncated=False, judge=None, question="q"):
    path, prof, layer = env
    if rows is None:
        r = run_query(compile_ir(ir, layer).sql, {layer.table: path})
        rows, columns = [list(x) for x in r.rows], r.columns
    return verify(question=question, ir=ir, layer=layer, profile=prof, path=path, columns=columns,
                  rows=rows, truncated=truncated, judge=judge)


def _check(v, name):
    return next(c for c in v.checks if c.name == name)


# ------------------------------- verifier rules -------------------------------
def test_verified_grouped_sum_reconciles(env):
    v = _run(env, QueryIR(metrics=["total_amount"], dimensions=["region"]))
    assert v.status == "verified" and _check(v, "reconcile").status == "pass"


def test_reconcile_flags_a_wrong_answer(env):
    ir = QueryIR(metrics=["total_amount"], dimensions=["region"])
    path, _, layer = env
    r = run_query(compile_ir(ir, layer).sql, {layer.table: path})
    rows = [list(x) for x in r.rows]
    rows[0][1] += 500.0  # a deliberately wrong number
    v = _run(env, ir, rows=rows, columns=r.columns)
    assert v.status == "unverified" and _check(v, "reconcile").status == "fail"
    assert _check(v, "judge").status == "skip"  # judge never rubber-stamps a failed check


def test_reconcile_respects_filters(env):
    ir = QueryIR(metrics=["total_amount"], dimensions=["region"],
                 filters=[{"field": "product", "op": "eq", "value": "Widget"}])
    assert _check(_run(env, ir), "reconcile").status == "pass"


def test_reconcile_skipped_for_top_n_and_averages(env):
    top = QueryIR(metrics=["total_amount"], dimensions=["region"], limit=2)
    assert _check(_run(env, top), "reconcile").status == "skip"
    avg = QueryIR(metrics=["avg_amount"], dimensions=["region"])
    assert _check(_run(env, avg), "reconcile").status == "skip"


def test_bounds_flags_impossible_values(env):
    ir = QueryIR(metrics=["avg_amount"])
    v = _run(env, ir, rows=[[99999.0]], columns=["avg_amount"])
    assert v.status == "unverified" and _check(v, "bounds").status == "fail"
    v = _run(env, QueryIR(metrics=["row_count"]), rows=[[10**9]], columns=["row_count"])
    assert _check(v, "bounds").status == "fail"
    v = _run(env, QueryIR(metrics=["total_amount"]), rows=[[10**12]], columns=["total_amount"])
    assert _check(v, "bounds").status == "fail"


def test_empty_and_null_results_are_caveats(env):
    ir = QueryIR(metrics=["total_amount"], filters=[{"field": "region", "op": "eq", "value": "Nowhere"}],
                 dimensions=["region"])
    v = _run(env, ir)
    assert v.status == "caveat" and _check(v, "empty_result").status == "warn"
    v = _run(env, QueryIR(metrics=["avg_amount"]), rows=[[None]], columns=["avg_amount"])
    assert _check(v, "null_metric").status == "warn"


def test_truncation_flags(env):
    ir = QueryIR(metrics=["total_amount"], dimensions=["region"])
    v = _run(env, ir, rows=[["North", 1.0]], columns=["region", "total_amount"], truncated=True)
    assert _check(v, "truncation").status == "warn" and v.status in ("caveat", "unverified")
    # a user-requested top-N filling its limit is expected, not suspicious
    top = QueryIR(metrics=["total_amount"], dimensions=["region"], sort=[{"by": "total_amount"}], limit=2)
    assert _check(_run(env, top), "truncation").status == "pass"


def test_custom_sql_is_never_better_than_caveat(env):
    path, prof, layer = env
    v = verify(question="q", ir=None, layer=layer, profile=prof, path=path, columns=["n"], rows=[[1]],
               truncated=False)
    assert v.status == "caveat" and _check(v, "custom_sql").status == "warn"


class _Judge:
    def __init__(self, ok=True, boom=False):
        self.ok, self.boom, self.calls = ok, boom, 0

    def judge(self, *a):
        self.calls += 1
        if self.boom:
            raise RuntimeError("quota")
        return Judgement(answers_question=self.ok, reason="looks right" if self.ok else "wrong measure")


def test_judge_gates_verified(env):
    ir = QueryIR(metrics=["total_amount"], dimensions=["region"])
    assert _run(env, ir, judge=_Judge(ok=True)).status == "verified"
    v = _run(env, ir, judge=_Judge(ok=False))
    assert v.status == "caveat" and "wrong measure" in v.reason
    j = _Judge(boom=True)
    v = _run(env, ir, judge=j)
    assert v.status == "verified" and _check(v, "judge").status == "skip" and j.calls == 1


# ------------------------------- interpreter -------------------------------
def test_rule_interpreter_surfaces_ties_instead_of_guessing(env):
    _, _, layer = env
    it = RuleInterpreter().interpret("average by region", layer)
    assert it.needs_refraction() and it.ambiguous_term == "average"
    assert {c.ir.metrics[0] for c in it.candidates()} == {"avg_amount", "avg_quantity"}
    clear = RuleInterpreter().interpret("average amount by region", layer)
    assert not clear.needs_refraction() and clear.ir.metrics == ["avg_amount"]


def _llm(**kw):
    base = {"label": "r", "metrics": ["total_amount"], "dimensions": ["region"], "filters": [], "sort_by": None,
                "sort_dir": None, "time_grain": None, "limit": None, "chart_hint": None, "confidence": 0.9,
                "clarification": None, "assumptions": [], "ambiguity": 0.0, "ambiguous_term": None, "alternatives": [],
                "custom_sql": None}
    return I.LLMInterpretation(**{**base, **kw})


def test_llm_alternatives_and_sort_normalisation(env):
    _, _, layer = env
    alt = I.LLMQuery(label="Average amount by region", metrics=["avg_amount"], dimensions=["region"], filters=[],
                     sort_by=None, sort_dir=None, time_grain=None, limit=None, chart_hint=None)
    it = I._to_interpretation(_llm(ambiguity=0.8, ambiguous_term="sales", alternatives=[alt],
                                   sort_by="order_date", sort_dir="asc"), layer, "m")
    assert it.needs_refraction() and len(it.candidates()) == 2
    assert it.ir.sort == [] and any("Ignored sort" in a for a in it.assumptions)
    # alternatives are ignored (and ambiguity zeroed) if none survives validation
    assert I._to_interpretation(_llm(ambiguity=0.9), layer, "m").needs_refraction() is False


def test_llm_custom_sql_is_capped(env):
    _, _, layer = env
    it = I._to_interpretation(_llm(metrics=[], custom_sql="SELECT 1;", confidence=0.95), layer, "m")
    assert it.custom_sql == "SELECT 1" and it.confidence <= I.CUSTOM_SQL_CONFIDENCE_CAP and it.ir is None


# ------------------------------- graph via the API -------------------------------
def _events(c, run_id):
    out, etype = [], None
    with c.stream("GET", f"/api/runs/{run_id}/events") as r:
        for line in r.iter_lines():
            if line.startswith("event:"):
                etype = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and etype:
                out.append((etype, json.loads(line.split(":", 1)[1])))
    return out


def _ask(c, ds_id, q):
    return _events(c, c.post(f"/api/datasets/{ds_id}/ask", json={"question": q}).json()["run_id"])


def test_answers_carry_a_real_verification():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    ans = _ask(c, ds["id"], "Revenue by region")[-1][1]
    assert ans["verification"]["status"] == "verified"
    assert any(k["name"] == "reconcile" and k["status"] == "pass" for k in ans["verification"]["checks"])


def test_refraction_choose_and_remember():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    q = "average by region"
    ev = _ask(c, ds["id"], q)
    kind, data = ev[-1]
    assert kind == "refract" and len(data["options"]) >= 2 and data["term"] == "average"
    assert all(o["rows"] and o["chart"]["mark"] for o in data["options"])
    run_id = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": q}).json()["run_id"]
    _events(c, run_id)

    chosen = c.post(f"/api/runs/{run_id}/choose", json={"index": 1})
    assert chosen.status_code == 202
    ans = _events(c, chosen.json()["run_id"])[-1]
    assert ans[0] == "answer" and ans[1]["source"] == "you chose"
    assert ans[1]["ir"]["metrics"] == data["options"][1]["ir"]["metrics"]

    # remembered: the same question no longer refracts and uses the chosen reading
    again = _ask(c, ds["id"], q)[-1]
    assert again[0] == "answer" and again[1]["source"] == "remembered"
    assert again[1]["ir"]["metrics"] == data["options"][1]["ir"]["metrics"]
    # the ambiguous term now leads the chosen metric's synonyms (persisted in the dataset)
    layer = c.get(f"/api/datasets/{ds['id']}").json()["semantic"]
    chosen_metric = data["options"][1]["ir"]["metrics"][0]
    assert next(m for m in layer["metrics"] if m["name"] == chosen_metric)["synonyms"][0] == "average"


def test_choose_validation():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    assert c.post("/api/runs/nope/choose", json={"index": 0}).status_code == 404
    run_id = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": "Revenue by region"}).json()["run_id"]
    _events(c, run_id)
    assert c.post(f"/api/runs/{run_id}/choose", json={"index": 0}).status_code == 409
    rid = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": "average by region"}).json()["run_id"]
    _events(c, rid)
    assert c.post(f"/api/runs/{rid}/choose", json={"index": 2}).status_code in (422, 202)
    assert c.post(f"/api/runs/{rid}/choose", json={"index": 9}).status_code == 422


class _Scripted:
    """Fake LLM interpreter returning queued interpretations; records feedback."""

    def __init__(self, *items):
        self.items, self.feedback = list(items), []

    def interpret(self, question, layer, feedback=None):
        self.feedback.append(feedback)
        return self.items.pop(0)


def _patch_llm(monkeypatch, fake):
    monkeypatch.setattr("refract.agent.graph.get_interpreter", lambda: fake)
    monkeypatch.setattr("refract.agent.graph.llm_available", lambda: True)
    monkeypatch.setattr("refract.agent.graph.get_judge", lambda: None)


def test_repair_loop_recovers_from_a_bad_query(monkeypatch):
    bad = Interpretation(ir=QueryIR(metrics=["ghost"]), confidence=0.9, source="fake")
    good = Interpretation(ir=QueryIR(metrics=["total_amount"], dimensions=["region"]), confidence=0.9, source="fake")
    fake = _Scripted(bad, good)
    _patch_llm(monkeypatch, fake)
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    kind, ans = _ask(c, ds["id"], "revenue by region")[-1]
    assert kind == "answer" and ans["repairs"] == 1 and len(ans["rows"]) == 4
    assert fake.feedback[0] is None and "ghost" in fake.feedback[1]


def test_repair_gives_up_after_max_attempts(monkeypatch):
    bad = lambda: Interpretation(ir=QueryIR(metrics=["ghost"]), confidence=0.9, source="fake")
    fake = _Scripted(bad(), bad(), bad())
    _patch_llm(monkeypatch, fake)
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    ev = _ask(c, ds["id"], "revenue by region")
    assert ev[-1][0] == "error" and "ghost" in ev[-1][1]["message"]
    assert len(fake.feedback) == 3  # first try + 2 repairs, no more


def test_empty_result_with_filters_triggers_repair(monkeypatch):
    wrong = Interpretation(ir=QueryIR(metrics=["total_amount"], filters=[
        {"field": "region", "op": "eq", "value": "north"}]), confidence=0.9, source="fake")
    right = Interpretation(ir=QueryIR(metrics=["total_amount"], filters=[
        {"field": "region", "op": "eq", "value": "North"}]), confidence=0.9, source="fake")
    fake = _Scripted(wrong, right)
    _patch_llm(monkeypatch, fake)
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    kind, ans = _ask(c, ds["id"], "revenue in north")[-1]
    assert kind == "answer" and ans["repairs"] == 1 and ans["rows"][0][0] > 0
    assert "no rows" in fake.feedback[1]


def test_custom_sql_escape_hatch(monkeypatch):
    sql = ("SELECT region, product, SUM(amount) AS amt, RANK() OVER (PARTITION BY region ORDER BY SUM(amount) DESC) "
           "AS rnk FROM sales GROUP BY region, product")
    fake = _Scripted(Interpretation(custom_sql=sql, confidence=0.6, source="fake"))
    _patch_llm(monkeypatch, fake)
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    kind, ans = _ask(c, ds["id"], "rank products within each region")[-1]
    assert kind == "answer" and ans["custom_sql"] is True and ans["ir"] is None
    assert ans["verification"]["status"] == "caveat" and len(ans["rows"]) == 12


def test_custom_sql_is_validated_by_the_sandbox(monkeypatch):
    evil = Interpretation(custom_sql="SELECT * FROM read_csv('/etc/passwd')", confidence=0.6, source="fake")
    fake = _Scripted(evil, evil, evil)
    _patch_llm(monkeypatch, fake)
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    ev = _ask(c, ds["id"], "show me a file")
    assert ev[-1][0] == "error" and "not allowed" in ev[-1][1]["message"]


def test_alternatives_dedupe_on_what_is_computed(env):
    ir = QueryIR(metrics=["total_amount"], dimensions=["region"])
    same_but_sorted = ir.model_copy(update={"limit": 5})
    it = Interpretation(ir=ir, alternatives=[Alternative(ir=same_but_sorted, label="dup")], ambiguity=0.9)
    assert len(it.candidates()) == 1 and not it.needs_refraction()
