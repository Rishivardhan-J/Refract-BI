from dotenv import find_dotenv, load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

# Third-party keys (GEMINI_API_KEY) are read from the real environment; load a .env found
# in the cwd or any parent so `apps/api/.env` or a repo-root `.env` both work.
load_dotenv(find_dotenv(usecwd=True))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="REFRACT_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./.data/refract.db"  # zero-setup; set REFRACT_DATABASE_URL for Postgres
    data_dir: str = "./.data"
    cors_origins: list[str] = ["http://localhost:5173"]
    query_timeout_s: float = 10.0
    query_row_limit: int = 10_000
    duckdb_memory_limit: str = "1GB"
    sandbox_mode: str = "process"  # "process" (worker pool, hard kill on timeout) or "inline" (debugging only)
    sandbox_workers: int = 4
    sandbox_queue_timeout_s: float = 15.0
    max_upload_mb: int = 50
    rate_limit_enabled: bool = True
    rate_limit_scale: float = 1.0  # multiply every limit (e.g. 0.1 in tests of the limiter)
    trust_proxy: bool = False  # honour X-Forwarded-For (only behind a proxy you control)
    run_workers: int = 8
    runs_per_workspace: int = 3
    dataset_ttl_days: int = 0  # 0 = uploads never expire (set 30 for the public demo)
    run_retention_days: int = 90
    gc_orphan_dirs: bool = False  # also delete whole data dirs the database does not know (see data/lifecycle.sweep)
    maintenance_interval_min: int = 60
    log_format: str = "text"  # "json" in production
    llm_model: str = "gemini-3.5-flash-lite"  # override with REFRACT_LLM_MODEL
    llm_enabled: bool = True  # still requires GEMINI_API_KEY
    llm_fallback_model: str = ""  # optional second model tried once when the first fails (REFRACT_LLM_FALLBACK_MODEL)
    llm_timeout_s: float = 30.0
    # Cost estimate in USD per million tokens. These are ESTIMATES for budgeting: check the provider's current price
    # list and override via REFRACT_LLM_PRICE_IN_PER_MTOK / _OUT_ before relying on the dollar figures.
    llm_price_in_per_mtok: float = 0.10
    llm_price_out_per_mtok: float = 0.40
    llm_answer_budget_usd: float = 0.02  # per answer / why / clean plan
    llm_edit_budget_usd: float = 0.10  # per dashboard chat edit
    llm_max_calls_per_run: int = 8
    llm_daily_budget_usd: float = 1.00  # per workspace per UTC day; over it the app answers in keyword mode
    env: str = "development"  # "production" refuses to start in unauthenticated dev mode
    # Auth. Set a JWKS URL (Supabase: https://<ref>.supabase.co/auth/v1/.well-known/jwks.json) or an HS256 secret
    # to require a bearer token on every route. With neither, the API serves one local "dev" user.
    auth_jwks_url: str = ""
    auth_jwt_secret: str = ""
    auth_audience: str = "authenticated"
    auth_issuer: str = ""  # optional; checked when set
    share_ttl_days: int = 30


settings = Settings()
