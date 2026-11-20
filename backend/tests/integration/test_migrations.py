"""Integration test verifying Alembic migrations on an isolated test database."""

import os
import tempfile

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect


def test_alembic_migrations_upgrade_and_downgrade():
    """Test Alembic upgrade to head and downgrade to base on a temporary SQLite file.

    Invariant: Never touches development or production database.
    """
    with tempfile.NamedTemporaryFile(suffix=".db") as tmp_db:
        test_db_url = f"sqlite:///{tmp_db.name}"

        # Setup Alembic Config pointing to backend directory
        backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
        alembic_ini_path = os.path.join(backend_dir, "alembic.ini")

        alembic_cfg = Config(alembic_ini_path)
        alembic_cfg.set_main_option("script_location", os.path.join(backend_dir, "migrations"))
        alembic_cfg.set_main_option("sqlalchemy.url", test_db_url)

        # 1. Run upgrade head
        command.upgrade(alembic_cfg, "head")

        # 2. Inspect created tables
        engine = create_engine(test_db_url)
        inspector = inspect(engine)
        table_names = set(inspector.get_table_names())

        expected_tables = {
            "workflows",
            "operations",
            "operation_attempts",
            "verification_results",
            "agent_claims",
            "llm_calls",
            "audit_events",
            "client_idempotency",
        }
        assert expected_tables.issubset(table_names), (
            f"Missing tables: {expected_tables - table_names}"
        )

        # Verify indexes on workflows
        workflow_indexes = {idx["name"] for idx in inspector.get_indexes("workflows")}
        assert "ix_workflows_queue" in workflow_indexes

        # 3. Run downgrade to base
        command.downgrade(alembic_cfg, "base")

        # Verify tables are dropped
        inspector_after = inspect(engine)
        table_names_after = set(inspector_after.get_table_names()) - {"alembic_version"}
        assert len(table_names_after) == 0, (
            f"Tables still remain after downgrade: {table_names_after}"
        )
