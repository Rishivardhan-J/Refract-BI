from dotenv import find_dotenv, load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

# Third-party keys (GEMINI_API_KEY) are read from the real environment; load a .env found
# in the cwd or any parent so `apps/api/.env` or a repo-root `.env` both work.
load_dotenv(find_dotenv(usecwd=True))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="REFRACT_", env_file=".env", extra="ignore")

    database_url: str = "postgresql://refract:refract@localhost:5432/refract"
    data_dir: str = "./.data"
    cors_origins: list[str] = ["http://localhost:5173"]
    query_timeout_s: float = 10.0
    query_row_limit: int = 10_000
    duckdb_memory_limit: str = "1GB"
    max_upload_mb: int = 50
    llm_model: str = "gemini-3.5-flash-lite"  # override with REFRACT_LLM_MODEL
    llm_enabled: bool = True  # still requires GEMINI_API_KEY


settings = Settings()
