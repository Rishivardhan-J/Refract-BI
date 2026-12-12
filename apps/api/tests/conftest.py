"""Every test gets a fresh, migrated database. SQLite by default (fast); set REFRACT_TEST_DATABASE_URL to run the
whole suite on Postgres (CI does)."""
import os

import pytest
import sqlalchemy as sa

from refract.config import settings
from refract.db import Base, get_engine, reset_engines


@pytest.fixture(autouse=True)
def _database(tmp_path, monkeypatch):
    url = os.environ.get("REFRACT_TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}"
    monkeypatch.setattr(settings, "database_url", url)
    monkeypatch.setattr(settings, "auth_jwks_url", "")
    monkeypatch.setattr(settings, "auth_jwt_secret", "")
    monkeypatch.setattr(settings, "env", "development")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)  # tests of the limiter turn it back on
    monkeypatch.setattr(settings, "llm_daily_budget_usd", 0.0)
    reset_engines()
    eng = get_engine()
    if eng.dialect.name != "sqlite":
        with eng.begin() as c:
            c.execute(sa.text("DROP SCHEMA public CASCADE"))
            c.execute(sa.text("CREATE SCHEMA public"))
    Base.metadata.create_all(eng)
    yield
    reset_engines()
