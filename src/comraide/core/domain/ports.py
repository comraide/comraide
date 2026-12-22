"""Hexagonal ports of the journaling bounded context.

The domain core and the application services depend only on these protocols.
Infrastructure adapters (SQLAlchemy repositories, the OpenAI-compatible client,
the aiogram sender) implement them; the composition root wires everything.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from comraide.core.domain.channels import ChannelType
from comraide.core.domain.extraction import ExtractionInput, ExtractionResult
from comraide.core.domain.journal import (
    AnswerReference,
    EventInput,
    InboundObservation,
    InboundUpsertResult,
    OngoingEvent,
    OutboundObservation,
    OwnedInboundMessage,
    OwnedMessageRef,
    PendingMessage,
)
from comraide.core.domain.memory import FactInput, UserFact
from comraide.core.domain.reminders import Reminder, ReminderInput
from comraide.core.domain.reporting import (
    AdminAccount,
    ListedEvent,
    StatsSummary,
    TranscriptEntry,
    TranscriptMessage,
    UserSummary,
)

KeyboardRow = tuple[tuple[str, str], ...]
KeyboardRows = tuple[KeyboardRow, ...]


@dataclass(frozen=True, slots=True)
class SentMessageInfo:
    """What the delivery adapter persisted externally for one sent message."""

    message_external_id: int
    sent_at: datetime
    body: str


@dataclass(frozen=True, slots=True)
class RichContent:
    """Channel-generic rich presentation of one outbound message.

    The template is a channel-independent HTML fragment with ``{{key}}``
    substitution tokens, the stylesheet its canonical styling and the state
    the dynamic token values. Channels with rich-presentation idioms render
    them natively - Telegram as a widget whose chat state carries the values,
    so later edits of the state re-render the delivered presentation - while
    the plain text body always remains the fallback rendering.
    """

    template: str
    css: str
    state: dict[str, str]


class PersistenceError(Exception):
    """Any failure of a persistence adapter, translated at the port boundary.

    Application services depend only on this type; the original infrastructure
    exception stays available through exception chaining for logging.
    """


class DeliveryError(Exception):
    """Delivery failure raised by any MessageSender adapter."""


class MessageSender(Protocol):
    """Output port for proactive delivery to a user-owned channel.

    Channel-interactive operations (answering a button press, editing a
    delivered message) speak in channel-local external identifiers. Adapters
    for channel types without the matching interaction idioms may implement
    only the operations the channel supports.
    """

    async def send_message(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        text: str,
        keyboard: KeyboardRows | None = None,
        rich: RichContent | None = None,
    ) -> SentMessageInfo: ...

    async def answer_interaction(self, *, interaction_id: str, text: str) -> None: ...

    async def edit_message_text(
        self,
        *,
        channel_type: ChannelType,
        channel_external_id: int | None,
        message_external_id: int,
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
        message_id: int,
        generation: int,
        events: list[EventInput],
        ongoing_parent_id: int | None = None,
    ) -> bool: ...

    async def apply_extraction_failure(
        self,
        *,
        message_id: int,
        generation: int,
    ) -> bool: ...

    async def record_outbound(self, observation: OutboundObservation) -> None: ...

    async def latest_answer_for(self, *, message_id: int) -> AnswerReference | None:
        """The most recent outbound answer linked to one inbound message, or None."""
        ...

    async def update_outbound_body(self, *, message_id: int, body: str) -> None:
        """Rewrite one outbound row's body in place after a channel-side edit."""
        ...

    async def allocate_external_id(self) -> int:
        """Mint one channel-local message key for channels without an external authority."""
        ...

    async def find_owned_inbound(
        self,
        *,
        user_id: int,
        message_id: int,
    ) -> OwnedInboundMessage | None:
        """One inbound row owned by the user, or None when absent or foreign."""
        ...

    async def find_owned_message(
        self,
        *,
        user_id: int,
        message_id: int,
    ) -> OwnedMessageRef | None:
        """One row of any direction owned by the user, or None when absent or foreign."""
        ...

    async def delete_message_and_artifacts(self, *, message_id: int) -> None:
        """Remove one message with its events, reminders, notifications and answers."""
        ...

    async def distinct_tags_since(self, *, user_id: int, since: date) -> list[str]: ...

    async def current_ongoing(self, *, user_id: int, open_since: datetime) -> OngoingEvent | None:
        """The user's open continuous root event started after the cutoff instant."""
        ...

    async def finish_event(self, *, event_id: int, user_id: int, finished_at: datetime) -> bool:
        """Close an open event exactly once, owned by the user; False otherwise.

        The owner filter is an authorization boundary: event ids are sequential
        and enumerable, so without it any user could close another user's
        ongoing events through crafted callback data.
        """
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
        message_id: int,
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

    async def upsert_identity(
        self,
        *,
        user_id: int,
        username: str | None,
        first_name: str | None,
        last_name: str | None,
    ) -> None:
        """Insert the user when missing and mirror the latest profile identity."""
        ...

    async def blocked_at(self, *, user_id: int) -> datetime | None:
        """The user's blocking instant, or None when missing or not blocked."""
        ...

    async def set_blocked(self, *, user_id: int, blocked_at: datetime | None) -> bool:
        """Mark or clear the user's blocking instant; False when the user is missing."""
        ...

    async def delete_user_and_artifacts(self, *, user_id: int) -> bool:
        """Remove the user with every channel, message, event, reminder and fact.

        Channels, transcripts and memory are explicit ordered deletes because
        the schema restricts top-level cascades deliberately; events, reminders
        and answers cascade from their messages. False when the user is missing.
        """
        ...


class ChannelRepository(Protocol):
    """Persistence port for user-owned communication channels."""

    async def ensure(self, *, user_id: int, channel_type: str, external_id: int | None) -> int:
        """Find or create the user's channel of the type; return its surrogate id."""
        ...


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

    async def list_users_with_counts(self) -> list[UserSummary]: ...

    async def user_summary(self, *, user_id: int) -> UserSummary | None: ...

    async def transcript_page(
        self,
        *,
        user_id: int,
        page: int,
        per_page: int,
    ) -> tuple[list[TranscriptEntry], int]:
        """One newest-first pagination slice in display order.

        Page numbering runs backwards through history: page 1 carries the most
        recent messages and the last page the oldest, while the entries inside
        every page stay ordered oldest-to-newest for reading.
        """
        ...

    async def user_exists(self, *, user_id: int) -> bool: ...

    async def transcript_batch(
        self,
        *,
        user_id: int,
        before_id: int | None,
        limit: int,
    ) -> list[TranscriptMessage]:
        """Newest transcript rows before the cursor, newest first, across channels."""
        ...

    async def transcript_after(
        self,
        *,
        user_id: int,
        after_id: int,
        changed_since: datetime | None,
        limit: int,
    ) -> list[TranscriptMessage]:
        """Rows newer than the id cursor or changed after the watermark, oldest first."""
        ...

    async def transcript_around(
        self,
        *,
        user_id: int,
        message_id: int,
        radius: int,
    ) -> list[TranscriptMessage] | None:
        """The target row with radius neighbors on each side; None when foreign or absent."""
        ...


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
    channels: ChannelRepository
    memory: MemoryRepository
    reminders: ReminderRepository
    reporting: ReportingRepository
    admins: AdminRepository

    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...

    async def __aenter__(self) -> UnitOfWork: ...

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None: ...
