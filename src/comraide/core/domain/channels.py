"""Channel value objects: the user-owned communication endpoints of the journal.

A user owns many channels and a channel owns many messages. The telegram
channel is the private chat with the bot keyed externally by its chat id; the
web channel is the browser interface without external addressing.
"""

from enum import StrEnum


class ChannelType(StrEnum):
    TELEGRAM = "telegram"
    WEB = "web"
