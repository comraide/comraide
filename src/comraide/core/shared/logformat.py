import logging
import os
import re
import sys

MAX_CONTENT_CHARS = 100

_WHITESPACE = re.compile(r"\s+")

_RESET = "\x1b[0m"
_CATEGORY_TAGS = {
    "comraide.telegram.in": "telegram-in",
    "comraide.telegram.out": "telegram-out",
    "comraide.llm": "llm",
    "comraide.sql": "sql",
    "comraide.sql.read": "sql",
    "comraide.sql.write": "sql",
}
_CATEGORY_COLORS = {
    "comraide.telegram.in": "36",
    "comraide.telegram.out": "32",
    "comraide.llm": "35",
    # Transaction noise (BEGIN/COMMIT/...) is dim gray, reads are blue,
    # data-changing statements are bright red.
    "comraide.sql": "90",
    "comraide.sql.read": "34",
    "comraide.sql.write": "91",
}
_LEVEL_COLORS = {
    logging.WARNING: "33",
    logging.ERROR: "31",
    logging.CRITICAL: "31;1",
}


def truncate_content(text: str, *, limit: int = MAX_CONTENT_CHARS) -> str:
    collapsed = _WHITESPACE.sub(" ", text).strip()
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[:limit] + "..."


def colors_enabled(stream: object = None) -> bool:
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    target = stream if stream is not None else sys.stderr
    isatty = getattr(target, "isatty", None)
    return bool(isatty and isatty())


class CategoryColorFormatter(logging.Formatter):
    def __init__(self, *, use_color: bool) -> None:
        super().__init__()
        self._use_color = use_color

    def format(self, record: logging.LogRecord) -> str:
        tag = _CATEGORY_TAGS.get(record.name, record.name)
        if self._use_color:
            color = _CATEGORY_COLORS.get(record.name) or _LEVEL_COLORS.get(record.levelno)
            if color is not None:
                tag = f"\x1b[{color}m{tag}{_RESET}"
        timestamp = self.formatTime(record, "%H:%M:%S")
        line = f"{timestamp} {record.levelname:<8} {tag}: {record.getMessage()}"
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


def configure_logging(level: str) -> None:
    """Configure terminal logging for every entry point.

    This is the designated hook point for a future error-monitoring integration
    (Sentry or Rollbar): both consume standard logging exc_info and extra without
    call-site changes.
    """
    handler = logging.StreamHandler()
    handler.setFormatter(CategoryColorFormatter(use_color=colors_enabled(handler.stream)))
    logging.basicConfig(level=level, handlers=[handler], force=True)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("openai").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy").setLevel(logging.WARNING)
    logging.getLogger("aiogram").setLevel(logging.WARNING)
