"""Unit tests for database configuration, separation validation, and migration URL precedence."""

import os
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from app.core.config import ROOT_ENV_FILE, Settings
from migrations.env import get_url


def test_default_database_configuration():
    """Verify default DATABASE_URL and TEST_DATABASE_URL are configured and distinct."""
    settings = Settings()
    assert "outcomeproof" in settings.DATABASE_URL
    assert "outcomeproof_test" in settings.TEST_DATABASE_URL
    assert settings.DATABASE_URL != settings.TEST_DATABASE_URL
    assert "15432" in settings.DATABASE_URL
    assert "15432" in settings.TEST_DATABASE_URL


def test_custom_database_urls():
    """Verify DATABASE_URL and TEST_DATABASE_URL can be overridden independently."""
    custom_settings = Settings(
        DATABASE_URL="postgresql+psycopg://user:pw@db.internal:5432/prod_db",
        TEST_DATABASE_URL="postgresql+psycopg://user:pw@testdb.internal:5432/test_db",
    )
    assert custom_settings.DATABASE_URL == "postgresql+psycopg://user:pw@db.internal:5432/prod_db"
    assert (
        custom_settings.TEST_DATABASE_URL
        == "postgresql+psycopg://user:pw@testdb.internal:5432/test_db"
    )


def test_database_url_and_test_database_url_must_be_distinct():
    """Verify settings rejects identical URLs to prevent wiping dev or prod."""
    same_url = "postgresql+psycopg://outcomeproof:outcomeproof_dev_pw@localhost:15432/outcomeproof"
    with pytest.raises(ValidationError) as exc_info:
        Settings(DATABASE_URL=same_url, TEST_DATABASE_URL=same_url)

    assert "TEST_DATABASE_URL must be distinct from DATABASE_URL" in str(exc_info.value)


def test_migration_url_precedence_env_var():
    """Verify migrations.env.get_url prioritizes os.environ['DATABASE_URL']."""
    env_override = "postgresql+psycopg://custom_user:custom_pw@localhost:5432/custom_db"
    with patch.dict(os.environ, {"DATABASE_URL": env_override}):
        assert get_url() == env_override


def test_migration_url_precedence_config_option():
    """Verify migrations.env.get_url uses programmatic config option when env var unset."""
    with patch.dict(os.environ, {}, clear=True):
        os.environ.pop("DATABASE_URL", None)
        mock_config = MagicMock()
        mock_config.get_main_option.return_value = (
            "postgresql+psycopg://cfg_user:cfg_pw@localhost:5432/cfg_db"
        )
        with patch("migrations.env.config", mock_config):
            assert get_url() == "postgresql+psycopg://cfg_user:cfg_pw@localhost:5432/cfg_db"


def test_migration_url_precedence_settings_fallback():
    """Verify migrations.env.get_url falls back to settings when env and config are unset."""
    with patch.dict(os.environ, {}, clear=True):
        os.environ.pop("DATABASE_URL", None)
        mock_config = MagicMock()
        mock_config.get_main_option.return_value = ""
        with (
            patch("migrations.env.config", mock_config),
            patch("migrations.env.settings") as mock_settings,
        ):
            mock_settings.DATABASE_URL = (
                "postgresql+psycopg://app_user:app_pw@localhost:5432/app_db"
            )
            assert get_url() == "postgresql+psycopg://app_user:app_pw@localhost:5432/app_db"


def test_root_env_resolution_from_backend_directory():
    """Verify Settings resolves root .env even when CWD is changed to backend directory."""
    original_cwd = os.getcwd()
    backend_dir = (
        os.path.join(original_cwd, "backend")
        if not original_cwd.endswith("backend")
        else original_cwd
    )
    try:
        os.chdir(backend_dir)
        settings = Settings()
        assert ROOT_ENV_FILE.exists(), f"Root .env file not found at {ROOT_ENV_FILE}"
        assert Settings.model_config["env_file"] == ROOT_ENV_FILE
        assert settings.ENVIRONMENT is not None
    finally:
        os.chdir(original_cwd)
