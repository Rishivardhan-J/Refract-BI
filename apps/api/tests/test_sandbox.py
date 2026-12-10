import polars as pl
import pytest

from refract.sandbox.executor import run_query
from refract.sandbox.validator import SQLValidationError, validate_select


@pytest.fixture
def ds(tmp_path):
    p = tmp_path / "sales.parquet"
    pl.DataFrame({"region": ["N", "S", "N"], "amount": [1, 2, 3]}).write_parquet(p)
    return {"sales": p}


def test_runs_aggregate(ds):
    r = run_query("SELECT region, SUM(amount) AS t FROM sales GROUP BY region ORDER BY region", ds)
    assert r.rows == [("N", 4), ("S", 2)]


@pytest.mark.parametrize("sql", [
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM read_parquet('/tmp/x.parquet')",
    "COPY sales TO '/tmp/out.csv'",
    "ATTACH '/tmp/x.db'",
    "INSTALL httpfs",
    "DROP TABLE sales",
    "SELECT 1; SELECT 2",
    "SELECT * FROM other_table",
    "PRAGMA database_list",
    "SELECT * FROM glob('/*')",
])
def test_rejects_dangerous(sql, ds):
    with pytest.raises(SQLValidationError):
        validate_select(sql, {"sales"})


def test_cte_allowed():
    validate_select("WITH a AS (SELECT * FROM sales) SELECT * FROM a", {"sales"})
