"""Ongoing-event endpoints of the user-facing journal interface."""

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, status

from comraide.core.domain.journal import ONGOING_AUTO_FINISH_HOURS
from comraide.userweb.deps import StateDep, UserDep
from comraide.userweb.schemas import FinishOut, OngoingOut

router = APIRouter(prefix="/api/events", tags=["user-events"])


@router.get("/ongoing")
async def get_ongoing(user_id: UserDep, state: StateDep) -> OngoingOut | None:
    """The user's currently open continuous activity, if any.

    The finish label is derived by extraction in the user's language, so the
    client renders it verbatim; no catalog lookup is involved.
    """
    open_since = datetime.now(UTC) - timedelta(hours=ONGOING_AUTO_FINISH_HOURS)
    async with state.uow_factory() as uow:
        ongoing = await uow.journal.current_ongoing(user_id=user_id, open_since=open_since)
    if ongoing is None:
        return None
    return OngoingOut(finish_label=ongoing.finish_label)


@router.post("/ongoing/finish", status_code=status.HTTP_200_OK)
async def finish_ongoing(user_id: UserDep, state: StateDep) -> FinishOut:
    """Close the current ongoing event at the press instant.

    Operates on whatever event is open now rather than a client-supplied id, so
    a stale button can never close the wrong event: the lookup and the
    conditional write run in one transaction, and a second press is a harmless
    no-op reporting finished=false.
    """
    now = datetime.now(UTC)
    open_since = now - timedelta(hours=ONGOING_AUTO_FINISH_HOURS)
    async with state.uow_factory() as uow:
        ongoing = await uow.journal.current_ongoing(user_id=user_id, open_since=open_since)
        applied = False
        if ongoing is not None:
            applied = await uow.journal.finish_event(
                event_id=ongoing.id,
                user_id=user_id,
                finished_at=now,
            )
        await uow.commit()
    return FinishOut(finished=applied)
