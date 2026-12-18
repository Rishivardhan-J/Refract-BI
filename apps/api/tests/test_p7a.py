"""P7a: sample metadata, the personal-data sample, value-aware keyword interpretation and the 'named value' check."""
import pytest
from fastapi.testclient import TestClient

from refract.agent.interpreter import RuleInterpreter
from refract.agent.values import named_values
from refract.agent.verify import verify
from refract.api.app import app
from refract.config import settings
from refract.data.profile import profile_parquet
from refract.data.semantic import infer_semantic_layer
from refract.samples import SAMPLE_INFO, SAMPLES
from refract.spec import IRFilter, QueryIR

c = TestClient(app)


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", str(tmp_path / "data"))
    monkeypatch.setattr(settings, "llm_enabled", False)


def _layer(name: str, tmp_path):
    path = tmp_path / f"{name}.parquet"
    SAMPLES[name]().write_parquet(path)
    prof = profile_parquet(path)
    return path, prof, infer_semantic_layer(name, prof)


def test_every_sample_is_described_and_listed():
    assert set(SAMPLE_INFO) == set(SAMPLES)
    r = c.get("/api/samples")
    assert r.status_code == 200
    got = {s["name"]: s for s in r.json()}
    assert set(got) == set(SAMPLES)
    assert all(s["title"] and s["description"] and s["best_for"] for s in got.values())
    assert next(iter(got)) == "retail"  # the story sample leads


def test_subscriptions_sample_is_deterministic_and_flags_personal_data(tmp_path):
    assert SAMPLES["subscriptions"]().equals(SAMPLES["subscriptions"]())
    _, prof, layer = _layer("subscriptions", tmp_path)
    flagged = {col.name for col in prof.columns if col.pii}
    assert {"customer_name", "contact_email", "phone"} <= flagged
    assert not {d.name for d in layer.dimensions} & flagged  # free-text columns never become dimensions or prompt examples


def test_subscriptions_loads_through_the_api():
    r = c.post("/api/datasets/sample/subscriptions")
    assert r.status_code == 201
    assert any(col["pii"] for col in r.json()["profile"]["columns"])


def test_named_values_whole_words_only(tmp_path):
    _, _, layer = _layer("sales", tmp_path)
    assert [v for v, _p, _d in named_values("revenue in the West", layer)] == ["West"]
    assert named_values("revenue in the Western area", layer) == []      # not a whole word
    assert named_values("total amount by region", layer) == []           # no value named


def test_named_values_skip_private_and_short_values(tmp_path):
    _, _, layer = _layer("subscriptions", tmp_path)
    country = next(d for d in layer.dimensions if d.name == "country")
    country.private = True
    assert named_values("mrr for Germany", layer) == []                  # private columns are never matched
    plan = next(d for d in layer.dimensions if d.name == "plan")
    plan.sample_values = ["Pro", "QA"]
    assert [v for v, *_ in named_values("mrr for the Pro plan", layer)] == ["Pro"]
    assert named_values("mrr for QA", layer) == []                       # shorter than 3 characters


def test_keyword_interpreter_filters_on_a_named_value(tmp_path):
    _, _, layer = _layer("sales", tmp_path)
    ir = RuleInterpreter().interpret("total amount in the West", layer).ir
    assert ir is not None
    assert [(f.field, f.op, f.value) for f in ir.filters] == [("region", "eq", "West")]
    plain = RuleInterpreter().interpret("total amount", layer).ir
    assert plain is not None and plain.filters == []


def _verify(question, ir, layer, path, prof, rows=(("x", 1.0),)):
    return verify(question=question, ir=ir, layer=layer, profile=prof, path=path, columns=["region", "total_amount"],
                  rows=[list(r) for r in rows], truncated=False)


def test_named_value_check_flags_an_ignored_condition(tmp_path):
    path, prof, layer = _layer("sales", tmp_path)
    ir = QueryIR(metrics=["total_amount"], dimensions=[])
    v = _verify("revenue in the West", ir, layer, path, prof)
    check = next(x for x in v.checks if x.name == "named_value")
    assert check.status == "warn" and "West" in check.detail
    assert v.status in ("caveat", "unverified")


def test_named_value_check_passes_when_filtered_or_grouped(tmp_path):
    path, prof, layer = _layer("sales", tmp_path)
    filtered = QueryIR(metrics=["total_amount"], filters=[IRFilter(field="region", op="eq", value="West")])
    grouped = QueryIR(metrics=["total_amount"], dimensions=["region"])
    for ir in (filtered, grouped):
        v = _verify("revenue in the West", ir, layer, path, prof)
        assert next(x for x in v.checks if x.name == "named_value").status == "pass"


def test_rules_answer_is_now_filtered_so_it_is_not_flagged(tmp_path):
    path, prof, layer = _layer("sales", tmp_path)
    q = "total amount in the West"
    ir = RuleInterpreter().interpret(q, layer).ir
    v = _verify(q, ir, layer, path, prof)
    assert next(x for x in v.checks if x.name == "named_value").status == "pass"




def test_a_filtered_answer_names_its_filter_in_the_title(tmp_path):
    from refract.data.charts import choose_chart

    _, _, layer = _layer("sales", tmp_path)
    plain = choose_chart(QueryIR(metrics=["total_amount"]), layer, 1)
    west = choose_chart(QueryIR(metrics=["total_amount"], filters=[IRFilter(field="region", op="eq", value="West")]), layer, 1)
    two = choose_chart(QueryIR(metrics=["total_amount"], filters=[IRFilter(field="region", op="in", value=["West", "East"])]), layer, 1)
    assert plain.title == "Total amount"
    assert west.title == "Total amount (West)"
    assert two.title == "Total amount (West/East)"


def test_a_filtered_column_is_not_also_a_grouping_unless_asked(tmp_path):
    _, _, layer = _layer("sales", tmp_path)
    ir = RuleInterpreter().interpret("total amount for the West region", layer).ir
    assert ir is not None and ir.dimensions == [] and [f.value for f in ir.filters] == ["West"]
    both = RuleInterpreter().interpret("total amount by region for the West region", layer).ir
    assert both is not None and both.dimensions == ["region"]
