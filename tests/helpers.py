"""Set-up that several test files share."""

from __future__ import annotations

import asyncio
from hashlib import sha256
import json

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import main
from models import Base


def use_named_admins(monkeypatch, directory, **tokens):
    """Turn on named administrator accounts (alice by default) and return each one's headers."""
    tokens = tokens or {"alice": "a" * 64}
    path = directory / "admins.json"
    path.write_text(json.dumps({name: sha256(token.encode()).hexdigest() for name, token in tokens.items()}),
                    encoding="utf-8")
    monkeypatch.setenv("INDOFLOW_ADMIN_USERS_FILE", str(path))
    return {name: {"Authorization": f"Bearer {token}"} for name, token in tokens.items()}


def lifespan_database(monkeypatch, path, batch_function):
    """Point the app's start-up jobs at a new database; the event is set after the job's last batch."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{path.as_posix()}")
    sessions = async_sessionmaker(engine)
    monkeypatch.setattr(main, "SessionLocal", sessions)

    async def init_db():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    monkeypatch.setattr(main, "init_db", init_db)
    finished = asyncio.Event()
    run_batch = getattr(main, batch_function)

    async def run_then_signal(*args, **kwargs):
        result = await run_batch(*args, **kwargs)
        if not result["has_more"]:
            finished.set()
        return result

    monkeypatch.setattr(main, batch_function, run_then_signal)
    return engine, sessions, init_db, finished
