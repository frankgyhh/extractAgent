"""Async SQLAlchemy engine and session composition."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from chemextract.core.errors import PersistenceError
from chemextract.core.settings import Settings


def build_mysql_url(settings: Settings | None = None) -> URL:
    resolved = settings or Settings()
    password = resolved.mysql_password
    return URL.create(
        drivername="mysql+asyncmy",
        username=resolved.mysql_user,
        password=password.get_secret_value() if password is not None else None,
        host=resolved.mysql_host,
        port=resolved.mysql_port,
        database=resolved.mysql_database,
        query={"charset": "utf8mb4"},
    )


def create_database_engine(
    url: str | URL,
    *,
    echo: bool = False,
    pool_pre_ping: bool = True,
) -> AsyncEngine:
    return create_async_engine(url, echo=echo, pool_pre_ping=pool_pre_ping)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


@asynccontextmanager
async def transactional_session(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Give one coroutine one session and one explicit transaction boundary."""

    try:
        async with factory() as session, session.begin():
            yield session
    except SQLAlchemyError as error:
        raise PersistenceError("Database transaction failed") from error
