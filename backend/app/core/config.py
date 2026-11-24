"""Application core configuration."""

from enum import Enum
from pathlib import Path
from typing import List, Optional, Union

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Absolute path to repository root (4 levels up from this file: core -> app -> backend -> root)
ROOT_DIR = Path(__file__).resolve().parents[3]
ROOT_ENV_FILE = ROOT_DIR / ".env"


class EnvironmentType(str, Enum):
    DEVELOPMENT = "development"
    TESTING = "testing"
    PRODUCTION = "production"


class Settings(BaseSettings):
    ENVIRONMENT: EnvironmentType = EnvironmentType.DEVELOPMENT
    LOG_LEVEL: str = "INFO"

    # PostgreSQL Database URL
    DATABASE_URL: str = (
        "postgresql+psycopg://outcomeproof:outcomeproof_dev_pw@localhost:15432/outcomeproof"
    )
    TEST_DATABASE_URL: str = (
        "postgresql+psycopg://outcomeproof:outcomeproof_dev_pw@localhost:15432/outcomeproof_test"
    )

    # Mock Service URLs
    MOCK_PAYMENT_URL: str = "http://localhost:8010"
    MOCK_ORDER_URL: str = "http://localhost:8011"
    ENABLE_MOCK_TEST_ENDPOINTS: bool = False

    # Gemini LLM Settings (M2+)
    GEMINI_API_KEY: Optional[str] = None
    GEMINI_MODEL_ID: str = "gemini-3.5-flash-lite"
    DEFAULT_EXECUTION_MODE: str = "REPLAY"

    SECRET_KEY: str = "dev_secret_key_change_me"

    # CORS Allowed Origins
    CORS_ORIGINS: List[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Union[str, List[str], None]) -> List[str]:
        """Parses comma-separated environment strings into validated CORS origin URLs."""
        if v is None:
            return ["http://localhost:5173", "http://127.0.0.1:5173"]

        if isinstance(v, str):
            raw_entries = [entry.strip() for entry in v.split(",")]
        elif isinstance(v, (list, tuple)):
            raw_entries = [str(entry).strip() for entry in v]
        else:
            raise ValueError(f"Invalid CORS_ORIGINS type: {type(v)}")

        if not raw_entries or all(not entry for entry in raw_entries):
            raise ValueError("CORS_ORIGINS cannot be empty.")

        parsed_origins: List[str] = []
        for raw in raw_entries:
            if not raw:
                raise ValueError("CORS_ORIGINS contains an empty origin entry.")
            if raw == "*":
                raise ValueError("Wildcard '*' origin is not allowed when credentials are enabled.")
            if not (raw.startswith("http://") or raw.startswith("https://")):
                raise ValueError(
                    f"Malformed origin '{raw}': must start with 'http://' or 'https://'."
                )
            normalized = raw.rstrip("/")
            if normalized in ("http:", "https:", "http:/", "https:/", "http://", "https://"):
                raise ValueError(f"Malformed origin '{raw}'.")
            parsed_origins.append(normalized)

        return parsed_origins

    @model_validator(mode="after")
    def validate_database_urls(self) -> "Settings":
        """Ensures TEST_DATABASE_URL and DATABASE_URL are distinct to prevent data loss."""
        if (
            self.ENVIRONMENT != EnvironmentType.TESTING
            and self.DATABASE_URL == self.TEST_DATABASE_URL
        ):
            if "test" in self.DATABASE_URL.lower():
                return self
            raise ValueError(
                "TEST_DATABASE_URL must be distinct from DATABASE_URL to prevent test data wiping."
            )
        return self

    @model_validator(mode="after")
    def validate_production_configuration(self) -> "Settings":
        """Enforces secure credentials and configurations when in production mode."""
        if self.ENVIRONMENT == EnvironmentType.PRODUCTION:
            insecure_keys = {
                "dev_secret_key_change_me",
                "dev_insecure_secret_key_change_in_production",
                "",
            }
            if self.SECRET_KEY in insecure_keys:
                raise ValueError("SECRET_KEY must be securely configured in production.")
            if (
                "outcomeproof_dev_pw" in self.DATABASE_URL
                or "localhost" in self.DATABASE_URL
                or "127.0.0.1" in self.DATABASE_URL
            ):
                raise ValueError(
                    "DATABASE_URL must not use dev credentials or loopback in production."
                )
        return self

    model_config = SettingsConfigDict(
        env_file=ROOT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
