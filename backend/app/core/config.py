"""Application core configuration."""

from enum import Enum
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class EnvironmentType(str, Enum):
    DEVELOPMENT = "development"
    TESTING = "testing"
    PRODUCTION = "production"


class Settings(BaseSettings):
    ENVIRONMENT: EnvironmentType = EnvironmentType.DEVELOPMENT
    LOG_LEVEL: str = "INFO"

    # PostgreSQL Database URL
    DATABASE_URL: str = (
        "postgresql+psycopg://outcomeproof:outcomeproof_dev_pw@localhost:5432/outcomeproof"
    )
    TEST_DATABASE_URL: Optional[str] = None

    # Mock Service URLs
    MOCK_PAYMENT_URL: str = "http://localhost:8010"
    MOCK_ORDER_URL: str = "http://localhost:8011"
    ENABLE_MOCK_TEST_ENDPOINTS: bool = False

    # Gemini LLM Settings (M2+)
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_MODEL_ID: str = "gemini-3.5-flash-lite"
    DEFAULT_EXECUTION_MODE: str = "REPLAY"

    SECRET_KEY: str = "dev_secret_key_change_me"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
