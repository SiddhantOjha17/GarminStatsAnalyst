from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    garmin_api_key: str = ""
    anthropic_api_key: str = ""
    chat_model: str = "claude-sonnet-5-5"
    review_model: str = "claude-opus-5-5"      # rare, high-stakes synthesis: worth the stronger model
    llm_daily_budget_usd: float = 1.00         # hard stop for ALL LLM calls per local day
    db_path: Path = ROOT / "data" / "dbdt.db"
    sync_hour: int = 6  # local hour for the daily scheduled sync


settings = Settings()
