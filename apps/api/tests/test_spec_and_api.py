import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from refract.api.app import app
from refract.spec import DashboardSpec

GOOD = {
    "title": "Sales overview",
    "filters": [{"id": "yr", "field": "order_year", "type": "select"}],
    "tiles": [{
        "id": "t1",
        "query": {"metrics": ["revenue"], "dimensions": ["region"]},
        "chart": {"mark": "bar", "x": "region", "y": "revenue"},
        "layout": {"w": 6, "h": 4},
    }],
}


def test_spec_roundtrip():
    spec = DashboardSpec.model_validate(GOOD)
    assert DashboardSpec.model_validate(spec.model_dump()) == spec


def test_spec_rejects_raw_sql_field():
    bad = {**GOOD, "tiles": [{**GOOD["tiles"][0], "query": "SELECT 1"}]}
    with pytest.raises(ValidationError):
        DashboardSpec.model_validate(bad)


def test_health_and_validate():
    c = TestClient(app)
    assert c.get("/api/health").json()["status"] == "ok"
    assert c.post("/api/spec/validate", json=GOOD).json() == {"valid": True}
    assert c.post("/api/spec/validate", json={"title": 1}).status_code == 422
