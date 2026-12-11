import io
import time

import pytest
from fastapi.testclient import TestClient

from refract.api.app import app
from refract.config import settings
from refract.data.compiler import CompileError, compile_ir
from refract.data.profile import profile_parquet
from refract.data.semantic import infer_semantic_layer
from refract.samples import sales
from refract.spec import QueryIR


@pytest.fixture(autouse=True)
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    monkeypatch.setattr(settings, "llm_enabled", False)  # tests never call the LLM


@pytest.fixture
def layer(tmp_path):
    p = tmp_path / "sales.parquet"
    sales().write_parquet(p)
    return infer_semantic_layer("sales", profile_parquet(p))


def test_profile_and_semantic(layer):
    assert layer.time_column == "order_date"
    assert {"total_amount", "row_count"} <= {m.name for m in layer.metrics}
    assert {"region", "product", "order_date"} <= {d.name for d in layer.dimensions}
    assert layer.dimension("order_id") is None  # ids are not dimensions


def test_compile_group_by_and_literal_escaping(layer):
    ir = QueryIR(metrics=["total_amount"], dimensions=["region"],
                 filters=[{"field": "product", "op": "eq", "value": "x'; DROP TABLE sales;--"}])
    c = compile_ir(ir, layer)
    assert "'x''; DROP TABLE sales;--'" in c.sql and "GROUP BY 1" in c.sql


@pytest.mark.parametrize("ir", [
    QueryIR(metrics=["nope"]),
    QueryIR(metrics=["total_amount"], dimensions=["nope"]),
    QueryIR(metrics=["total_amount"], sort=[{"by": "ghost", "dir": "asc"}]),
])
def test_compile_rejects_unknown_fields(layer, ir):
    with pytest.raises(CompileError):
        compile_ir(ir, layer)


def _ask(c: TestClient, ds_id: str, q: str) -> list[tuple[str, dict]]:
    run_id = c.post(f"/api/datasets/{ds_id}/ask", json={"question": q}).json()["run_id"]
    import json
    events: list[tuple[str, dict]] = []
    with c.stream("GET", f"/api/runs/{run_id}/events") as r:
        etype = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                etype = line.split(":", 1)[1].strip()
            elif line.startswith("data:") and etype:
                events.append((etype, json.loads(line.split(":", 1)[1])))
    return events


def test_upload_ask_end_to_end_and_resume():
    c = TestClient(app)
    buf = io.BytesIO()
    sales().write_csv(buf)
    r = c.post("/api/datasets", files={"file": ("Sales Export.csv", buf.getvalue(), "text/csv")})
    assert r.status_code == 201, r.text
    ds = r.json()
    assert ds["profile"]["row_count"] == 2000 and ds["table"] == "sales_export"

    events = _ask(c, ds["id"], "Revenue by region")
    kinds = [k for k, _ in events]
    assert kinds[-1] == "answer" and "step" in kinds
    ans = events[-1][1]
    assert ans["chart"]["mark"] == "bar" and len(ans["rows"]) == 4 and "SELECT" in ans["sql"]

    # resumability: replay from event 2 returns only later events
    run_id = c.post(f"/api/datasets/{ds['id']}/ask", json={"question": "Revenue by region"}).json()["run_id"]
    time.sleep(1)
    with c.stream("GET", f"/api/runs/{run_id}/events", headers={"Last-Event-ID": "2"}) as r2:
        ids = [int(ln.split(":", 1)[1]) for ln in r2.iter_lines() if ln.startswith("id:")]
    assert ids and min(ids) == 3


def test_clarification_when_unmappable():
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    events = _ask(c, ds["id"], "what is the sentiment of customers")
    assert events[-1][0] == "clarify"


def test_upload_rejects_garbage():
    c = TestClient(app)
    assert c.post("/api/datasets", files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code == 400
    assert c.post("/api/datasets", files={"file": ("x.csv", b"", "text/csv")}).status_code == 400
    assert c.get("/api/datasets/../etc").status_code in (404, 405)


# ---------------- Gemini path (fake client; no network) ----------------
def test_gemini_interpreter_parses_structured_output(layer, monkeypatch):
    from refract.agent import interpreter as I

    out = I.LLMInterpretation(
        metrics=["total_amount"], dimensions=["region"],
        filters=[I.LLMFilter(field="product", op="eq", value=["Widget"]),
                 I.LLMFilter(field="order_date", op="between", value=["2024-01-01", "2024-12-31"])],
        sort_by="total_amount", sort_dir="desc", time_grain=None, limit=5, chart_hint="bar",
        confidence=0.9, clarification=None, assumptions=["revenue = total amount"], label="Revenue by region",
        ambiguity=0.0, ambiguous_term=None, alternatives=[], custom_sql=None)

    class FakeModels:
        def generate_content(self, **kw):
            assert kw["config"].response_mime_type == "application/json"
            assert "untrusted" in kw["config"].system_instruction
            return type("R", (), {"parsed": out})()

    g = I.GeminiInterpreter.__new__(I.GeminiInterpreter)
    g.client = type("C", (), {"models": FakeModels()})()
    it = g.interpret("revenue by region for widgets", layer)
    assert it.ir and it.ir.filters[0].value == "Widget" and it.ir.filters[1].value == ["2024-01-01", "2024-12-31"]
    assert compile_ir(it.ir, layer).sql  # LLM output compiles


def test_gemini_failure_degrades_to_rules(monkeypatch):
    from refract.agent import interpreter as I

    monkeypatch.setattr(I, "llm_available", lambda: True)

    class Boom:
        def interpret(self, *a, **k):
            raise RuntimeError("quota")

    monkeypatch.setattr(I, "GeminiInterpreter", Boom)
    monkeypatch.setattr("refract.agent.graph.get_interpreter", lambda: Boom())
    c = TestClient(app)
    ds = c.post("/api/datasets/sample/sales").json()
    events = _ask(c, ds["id"], "Revenue by region")
    steps = [d["status"] for k, d in events if k == "step"]
    assert "warn" in steps and events[-1][0] == "answer"


def test_llm_available_reads_gemini_key(monkeypatch):
    from refract.agent import interpreter as I

    monkeypatch.setattr(settings, "llm_enabled", True)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert I.llm_available() is False
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert I.llm_available() is True
