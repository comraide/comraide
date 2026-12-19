"""Hexagonal ports of the journaling bounded context.

The domain core and the application services depend only on these protocols.
Infrastructure adapters (SQLAlchemy repositories, the OpenAI-compatible client,
the aiogram sender) implement them; the composition root wires everything.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from comraide.domain.extraction import ExtractionInput, ExtractionResult
from comraide.domain.journal import (
    EventInput,
    InboundObservation,
    InboundUpsertResult,
    OngoingEvent,
    OutboundObservation,
    PendingMessage,
)
from comraide.domain.memory import FactInput, UserFact
from comraide.domain.reminders import Reminder, ReminderInput
from comraide.domain.reporting import (
    AdminAccount,
    ListedEvent,
    StatsSummary,
    TelegramUserSummary,
    TranscriptEntry,
)

KeyboardRow = tuple[tuple[str, str], ...]
KeyboardRows = tuple[KeyboardRow, ...]


@dataclass(frozen=True, slots=True)
class SentMessageInfo:
    telegram_message_id: int
    sent_at: datetime
    body: str


class PersistenceError(Exception):
    """Any failure of a persistence adapter, translated at the port boundary.

    Application services depend only on this type; the original infrastructure
    exception stays available through exception chaining for logging.
    """


class TelegramSendError(Exception):
    """Delivery failure raised by any MessageSender adapter."""


class MessageSender(Protocol):
    """Output port for Telegram delivery."""

    async def send_message(
        self,
        *,
        chat_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> SentMessageInfo: ...

    async def answer_callback_query(self, *, callback_query_id: str, text: str) -> None: ...

    async def edit_message_text(
        self,
        *,
        chat_id: int,
        message_id: int,
        text: str,
        keyboard: KeyboardRows | None = None,
    ) -> None: ...


class EventExtractor(Protocol):
    """Output port for the model extraction endpoint."""

    async def extract(self, extraction_input: ExtractionInput) -> ExtractionResult: ...

    async def aclose(self) -> None: ...


class JournalRepository(Protocol):
    """Persistence port for the transcript-and-events aggregate."""

    async def upsert_inbound(self, observation: InboundObservation) -> InboundUpsertResult: ...

    async def next_pending(self) -> PendingMessage | None: ...

    async def apply_extraction_result(
        self,
        *,
        chat_id: int,
        telegram_message_id: int,
        generation: int,
        events: list[EventInput],
        ongoing_parent_id: int | None = None,
    ) -> bool: ...

    async def apply_extraction_failure(
        self,
        *,
        chat_id: int,
        telegram_message_id: int,
        generation: int,
    ) -> bool: ...

    async def record_outbound(self, observation: OutboundObservation) -> None: ...

    async def distinct_tags_since(self, *, user_id: int, since: date) -> list[str]: ...

    async def current_ongoing(self, *, user_id: int, open_since: datetime) -> OngoingEvent | None:
        """The user's open continuous root event started after the cutoff instant."""
        ...

    async def finish_event(self, *, event_id: int, finished_at: datetime) -> bool:
        """Close an open event exactly once; False when already finished or missing."""
        ...


class MemoryRepository(Protocol):
    """Persistence port for long-term memory facts about a user."""

    async def list_facts(self, *, user_id: int) -> list[UserFact]: ...

    async def upsert_facts(self, *, user_id: int, facts: list[FactInput]) -> None: ...


class ReminderRepository(Protocol):
    """Persistence port for scheduled reminders."""

    async def replace_for_message(
        self,
        *,
        chat_id: int,
        telegram_message_id: int,
        user_id: int,
        reminders: list[ReminderInput],
    ) -> None:
        """Cancel the message's active reminders and insert the new interpretation."""
        ...

    async def due_reminders(self, *, now: datetime, limit: int) -> list[Reminder]:
        """Active reminders due at or before the instant, oldest first."""
        ...

    async def advance(
        self,
        *,
        reminder_id: int,
        expected_next_fire_at: datetime,
        new_next_fire_at: datetime | None,
    ) -> bool:
        """Conditionally complete (None) or reschedule a still-active reminder."""
        ...

    async def list_active(self, *, user_id: int, limit: int) -> tuple[list[Reminder], int]:
        """Active reminders soonest first, plus their total count."""
        ...

    async def cancel(self, *, reminder_id: int, user_id: int) -> bool:
        """Cancel exactly once, only for the owning user; False when not active."""
        ...


class UserRepository(Protocol):
    """Persistence port for user accounts and language preferences."""

    async def stored_language(self, *, user_id: int) -> str | None: ...

    async def fill_language_if_empty(self, *, user_id: int, language_code: str) -> None: ...

    async def set_language(self, *, user_id: int, language_code: str | None) -> None: ...


class ReportingRepository(Protocol):
    """Read-model port for owner reporting and the admin interface."""

    async def list_events(
        self,
        *,
        user_id: int,
        tag: str,
        date_from: date,
        date_to: date,
        limit: int = 10,
    ) -> tuple[list[ListedEvent], int]: ...

    async def stats_events(
        self,
        *,
        user_id: int,
        tag: str,
        date_from: date,
        date_to: date,
    ) -> StatsSummary: ...

    async def list_users_with_counts(self) -> list[TelegramUserSummary]: ...

    async def user_summary(self, *, user_id: int) -> TelegramUserSummary | None: ...

    async def transcript_page(
        self,
        *,
        user_id: int,
        page: int,
        per_page: int,
    ) -> tuple[list[TranscriptEntry], int]: ...

    async def user_exists(self, *, user_id: int) -> bool: ...


class AdminRepository(Protocol):
    """Persistence port for web admin accounts."""

    async def list_admins(self) -> list[AdminAccount]: ...

    async def get_admin(self, admin_id: int) -> AdminAccount | None: ...

    async def get_admin_by_email(self, email: str) -> tuple[AdminAccount, str] | None:
        """Return the account plus its password hash for credential verification."""
        ...

    async def count_admins(self) -> int: ...

    async def create_admin(self, *, email: str, password_hash: str) -> AdminAccount | None:
        """Return None when the normalized email already exists."""
        ...

    async def update_password(self, *, admin_id: int, password_hash: str) -> bool: ...

    async def delete_admin(self, admin_id: int) -> bool: ...


class UnitOfWork(Protocol):
    """One atomic persistence operation boundary over the repositories."""

    journal: JournalRepository
    users: UserRepository
    memory: MemoryRepository
    reminders: ReminderRepository
    reporting: ReportingRepository
    admins: AdminRepository

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...

    async def __aenter__(self) -> UnitOfWork: ...

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None: ...
