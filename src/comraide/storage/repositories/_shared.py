"""Private helpers shared across the repository package."""

import functools
from collections.abc import Callable, Coroutine

from sqlalchemy.exc import SQLAlchemyError

from comraide.core.domain.ports import PersistenceError


def _translates_persistence_errors[**P, R](
    method: Callable[P, Coroutine[object, object, R]],
) -> Callable[P, Coroutine[object, object, R]]:
    """Convert SQLAlchemy failures into the domain PersistenceError at the port."""

    @functools.wraps(method)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return await method(*args, **kwargs)
        except SQLAlchemyError as exc:
            raise PersistenceError(type(exc).__name__) from exc

    return wrapper
