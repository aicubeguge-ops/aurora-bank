from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Generator, Iterable

from sqlalchemy import create_engine, event, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import settings


class Base(DeclarativeBase):
    pass


# Process-level write lock used alongside SQLite BEGIN IMMEDIATE to guarantee
# deterministic serialized locking across concurrent threads in SQLite mode.
_sqlite_write_lock = threading.RLock()


def create_db_engine(database_url: str | None = None) -> Engine:
    url = database_url or settings.database_url
    is_sqlite = url.startswith("sqlite")
    connect_args = {"check_same_thread": False, "timeout": 30} if is_sqlite else {}
    engine = create_engine(
        url,
        connect_args=connect_args,
        pool_pre_ping=True,
        future=True,
    )
    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=30000;")
            cursor.close()
    return engine


engine = create_db_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def configure_database(database_url: str) -> Engine:
    """Rebind global engine/sessionmaker (used by tests & clean-room scripts)."""
    global engine, SessionLocal
    engine = create_db_engine(database_url)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    return engine


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def is_sqlite_session(db: Session) -> bool:
    return db.bind is not None and db.bind.dialect.name == "sqlite"


@contextmanager
def atomic_write_transaction(db: Session, lock_account_ids: Iterable[str] | None = None):
    """
    Execute a financial write transaction with deterministic concurrency control:
    - PostgreSQL: acquires ordered row locks via SELECT ... FOR UPDATE ORDER BY id
    - SQLite: acquires process RLock + SQLite BEGIN IMMEDIATE write transaction
    Guarantees rollback on any exception and atomic commit on exit.
    """
    from backend.models import Account

    sqlite_mode = is_sqlite_session(db)
    sorted_ids = sorted(set(lock_account_ids or []))

    if sqlite_mode:
        _sqlite_write_lock.acquire()
    try:
        if db.in_transaction():
            db.rollback()
        if sqlite_mode:
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        else:
            db.begin()

        if sorted_ids:
            if sqlite_mode:
                # Re-read fresh rows inside BEGIN IMMEDIATE
                db.execute(select(Account).where(Account.id.in_(sorted_ids)).order_by(Account.id)).scalars().all()
            else:
                db.execute(
                    select(Account)
                    .where(Account.id.in_(sorted_ids))
                    .order_by(Account.id)
                    .with_for_update()
                ).scalars().all()

        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        if sqlite_mode:
            _sqlite_write_lock.release()
