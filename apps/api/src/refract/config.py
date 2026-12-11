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
    max_upload_mb: int = 50
    llm_model: str = "gemini-3.5-flash-lite"  # override with REFRACT_LLM_MODEL
    llm_enabled: bool = True  # still requires GEMINI_API_KEY
    env: str = "development"  # "production" refuses to start in unauthenticated dev mode
    # Auth. Set a JWKS URL (Supabase: https://<ref>.supabase.co/auth/v1/.well-known/jwks.json) or an HS256 secret
    # to require a bearer token on every route. With neither, the API serves one local "dev" user.
    auth_jwks_url: str = ""
    auth_jwt_secret: str = ""
    auth_audience: str = "authenticated"
    auth_issuer: str = ""  # optional; checked when set
    share_ttl_days: int = 30


settings = Settings()
