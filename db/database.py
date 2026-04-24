from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

import config
from db.models import Base

_sqlite_url = config.DATABASE_URL
if _sqlite_url.lower().startswith("sqlite"):
    path_part = _sqlite_url.removeprefix("sqlite:///")
    if path_part and path_part != ":memory:":
        Path(path_part).expanduser().parent.mkdir(parents=True, exist_ok=True)

_connect_args = {"check_same_thread": False} if "sqlite" in _sqlite_url.lower() else {}

engine = create_engine(_sqlite_url, connect_args=_connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _migrate_sqlite_rating_column() -> None:
    """Добавляет колонку rating в существующую SQLite-таблицу (create_all её не обновляет)."""
    if not config.DATABASE_URL.lower().startswith("sqlite"):
        return
    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(favorite_recipes)"))}
        if "rating" not in cols:
            conn.execute(text("ALTER TABLE favorite_recipes ADD COLUMN rating INTEGER"))


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    _migrate_sqlite_rating_column()


def get_session() -> Session:
    return SessionLocal()
