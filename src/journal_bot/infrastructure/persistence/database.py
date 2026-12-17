"""Database engine, session factory and SQL development logging."""

import logging

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from journal_bot.shared.logformat import truncate_content

logger = logging.getLogger(__name__)
sql_logger = logging.getLogger("journal_bot.sql")


def _format_sql_parameters(parameters: object) -> str:
    if parameters is None:
        return "-"
    if isinstance(parameters, dict):
        pairs = [f"{key}={truncate_content(str(value))}" for key, value in parameters.items()]
        return "{" + ", ".join(pairs) + "}"
    if isinstance(parameters, (list, tuple)):
        if parameters and isinstance(parameters[0], (list, tuple, dict)):
            rendered = [_format_sql_parameters(group) for group in parameters[:2]]
            suffix = f" ... (+{len(parameters) - 2} more)" if len(parameters) > 2 else ""
            return "[" + "; ".join(rendered) + "]" + suffix
        return "(" + ", ".join(truncate_content(str(value)) for value in parameters) + ")"
    return truncate_content(str(parameters))


def _log_before_cursor_execute(
    connection: object,
    cursor: object,
    statement: str,
    parameters: object,
    context: object,
    executemany: bool,
) -> None:
    if not sql_logger.isEnabledFor(logging.DEBUG):
        return
    collapsed = " ".join(statement.split())
    sql_logger.debug("sql=%s params=%s", collapsed, _format_sql_parameters(parameters))


def create_engine_for_url(database_url: str, *, pool_size: int = 5) -> AsyncEngine:
    engine = create_async_engine(
        database_url,
        echo=False,
        pool_size=pool_size,
        pool_pre_ping=True,
    )
    event.listen(engine.sync_engine, "before_cursor_execute", _log_before_cursor_execute)
    return engine


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
