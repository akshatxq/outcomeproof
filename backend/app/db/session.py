"""Database engine, connection pooling, and session factories."""

from typing import Generator, Optional

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

# Create engine with connection pooling
engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)

_custom_factory: Optional[sessionmaker] = None


def set_session_factory(factory: sessionmaker) -> None:
    """Explicitly override SessionLocal factory (used by integration tests)."""
    global _custom_factory
    _custom_factory = factory


def get_session_factory() -> sessionmaker:
    if _custom_factory is not None:
        return _custom_factory
    return SessionLocal


def get_db() -> Generator[Session, None, None]:
    """Dependency provider for FastAPI route handlers."""
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()
