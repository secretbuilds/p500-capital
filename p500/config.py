"""Application configuration loaded from environment variables."""

from pydantic_settings import BaseSettings


class AppConfig(BaseSettings):
    """Application configuration loaded from environment variables.

    LLM calls use claude CLI (Claude Max subscription). No API key needed.
    """

    synth_api_key: str = ""
    polygon_api_key: str = ""
    poly_api_key: str = ""
    poly_api_secret: str = ""
    poly_passphrase: str = ""
    uw_api_key: str = ""
    live_trading: bool = False
    paper_bankroll: float = 10000.0
    director_model: str = "claude-opus-4-20250514"
    trader_model: str = "claude-opus-4-20250514"
    log_level: str = "INFO"
    db_path: str = "data/p500.db"

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
    }
