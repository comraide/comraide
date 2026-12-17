"""Long-term memory: stable facts about the user extracted from messages.

Facts are free-form name/value pairs (location, age, weight, occupation...)
upserted per user. The ``updated_at`` timestamp records when the fact was
last stored, so consumers can reason about time-dependent values such as age.
"""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class FactInput:
    """One fact write extracted from a message."""

    name: str
    value: str


@dataclass(frozen=True, slots=True)
class UserFact:
    """One stored fact read back for model context or display."""

    name: str
    value: str
    updated_at: datetime
