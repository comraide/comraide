"""Read-only transcript endpoints of the user-facing journal interface."""

from fastapi import APIRouter, Query

from comraide.userweb.deps import StateDep, UserDep
from comraide.userweb.schemas import TranscriptMessageOut

router = APIRouter(prefix="/api/messages", tags=["user-messages"])

TRANSCRIPT_BATCH_SIZE = 30


@router.get("")
async def list_messages(
    user_id: UserDep,
    state: StateDep,
    before_id: int | None = Query(default=None),
) -> list[TranscriptMessageOut]:
    async with state.uow_factory() as uow:
        batch = await uow.reporting.transcript_batch(
            user_id=user_id,
            before_id=before_id,
            limit=TRANSCRIPT_BATCH_SIZE,
        )
    return [
        TranscriptMessageOut(
            id=row.id,
            direction=row.direction,
            body=row.body,
            sent_at=row.sent_at,
            channel_type=row.channel_type,
        )
        for row in batch
    ]
