from collections.abc import Generator
from datetime import datetime, timezone

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings

settings = get_settings()

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, connect_args=connect_args)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record) -> None:  # noqa: ANN001, ARG001
    if settings.database_url.startswith("sqlite"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def utc_now() -> datetime:
    """Return current UTC timestamp normalized as naive UTC for consistent DB comparisons."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def ensure_utc_naive(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _migrate_users_table() -> None:
    inspector = inspect(engine)
    if "users" not in inspector.get_table_names():
        return

    existing_columns = {col["name"] for col in inspector.get_columns("users")}
    ddl_statements: list[str] = []

    if "email_verified" not in existing_columns:
        ddl_statements.append("ALTER TABLE users ADD COLUMN email_verified BOOLEAN NOT NULL DEFAULT 0")
    if "email_verified_at" not in existing_columns:
        ddl_statements.append("ALTER TABLE users ADD COLUMN email_verified_at DATETIME NULL")
    if "password_changed_at" not in existing_columns:
        ddl_statements.append("ALTER TABLE users ADD COLUMN password_changed_at DATETIME NULL")
    if "session_version" not in existing_columns:
        ddl_statements.append("ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 1")

    if not ddl_statements:
        return

    with engine.begin() as conn:
        for stmt in ddl_statements:
            conn.execute(text(stmt))


def _migrate_password_reset_tokens_table() -> None:
    from app.models import PasswordResetToken

    inspector = inspect(engine)
    if "password_reset_tokens" not in inspector.get_table_names():
        PasswordResetToken.__table__.create(bind=engine, checkfirst=True)
        return

    existing_columns = {col["name"] for col in inspector.get_columns("password_reset_tokens")}
    ddl_statements: list[str] = []

    if "email" not in existing_columns:
        ddl_statements.append("ALTER TABLE password_reset_tokens ADD COLUMN email VARCHAR(255) NOT NULL DEFAULT ''")
    if "used" not in existing_columns:
        ddl_statements.append("ALTER TABLE password_reset_tokens ADD COLUMN used BOOLEAN NOT NULL DEFAULT 0")
    if "used_at" not in existing_columns:
        ddl_statements.append("ALTER TABLE password_reset_tokens ADD COLUMN used_at DATETIME NULL")
    if "revoked_at" not in existing_columns:
        ddl_statements.append("ALTER TABLE password_reset_tokens ADD COLUMN revoked_at DATETIME NULL")

    if not ddl_statements:
        return

    with engine.begin() as conn:
        for stmt in ddl_statements:
            conn.execute(text(stmt))


def init_db() -> None:
    from app import models  # noqa: F401

    get_settings().log_security_warnings()
    Base.metadata.create_all(bind=engine)
    _migrate_users_table()
    _migrate_password_reset_tokens_table()