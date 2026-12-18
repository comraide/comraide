import logging

from comraide.infrastructure.persistence.database import sql_logger_for
from comraide.shared.logformat import CategoryColorFormatter, colors_enabled, truncate_content


def test_truncate_content_collapses_whitespace() -> None:
    assert truncate_content("line one\nline two\t  spaced") == "line one line two spaced"


def test_truncate_content_keeps_short_text() -> None:
    assert truncate_content("short") == "short"


def test_truncate_content_truncates_to_limit_with_marker() -> None:
    text = "x" * 150
    truncated = truncate_content(text)
    assert len(truncated) == 103
    assert truncated == "x" * 100 + "..."
    assert truncate_content("x" * 100) == "x" * 100


def test_truncate_content_respects_custom_limit() -> None:
    assert truncate_content("abcdef", limit=3) == "abc..."


def make_record(name: str, level: int, message: str = "msg") -> logging.LogRecord:
    return logging.LogRecord(name, level, "", 0, message, None, None)


def test_formatter_colors_each_category_type() -> None:
    formatter = CategoryColorFormatter(use_color=True)
    categories = {
        "comraide.telegram.in": ("telegram-in", "36"),
        "comraide.telegram.out": ("telegram-out", "32"),
        "comraide.llm": ("llm", "35"),
        "comraide.sql": ("sql", "90"),
        "comraide.sql.read": ("sql", "34"),
        "comraide.sql.write": ("sql", "91"),
    }
    for name, (tag, color) in categories.items():
        line = formatter.format(make_record(name, logging.DEBUG))
        assert f"\x1b[{color}m{tag}\x1b[0m" in line


def test_formatter_falls_back_to_level_color_for_other_loggers() -> None:
    formatter = CategoryColorFormatter(use_color=True)
    line = formatter.format(make_record("comraide.main", logging.ERROR))
    assert "\x1b[31mcomraide.main\x1b[0m" in line
    info_line = formatter.format(make_record("comraide.main", logging.INFO))
    assert "\x1b[" not in info_line


def test_formatter_without_color_is_plain() -> None:
    formatter = CategoryColorFormatter(use_color=False)
    line = formatter.format(make_record("comraide.sql", logging.DEBUG, "sql=SELECT 1"))
    assert "\x1b[" not in line
    assert "sql: sql=SELECT 1" in line
    assert "DEBUG" in line


def test_sql_logger_routing_by_statement_verb() -> None:
    assert sql_logger_for("SELECT id FROM messages").name == "comraide.sql.read"
    assert sql_logger_for("  select 1").name == "comraide.sql.read"
    assert sql_logger_for("WITH x AS (SELECT 1) SELECT * FROM x").name == "comraide.sql.read"
    assert sql_logger_for("INSERT INTO messages VALUES (1)").name == "comraide.sql.write"
    assert sql_logger_for("UPDATE messages SET body = 'x'").name == "comraide.sql.write"
    assert sql_logger_for("DELETE FROM messages").name == "comraide.sql.write"
    assert sql_logger_for("insert into t values (1)").name == "comraide.sql.write"
    assert sql_logger_for("BEGIN").name == "comraide.sql"
    assert sql_logger_for("COMMIT").name == "comraide.sql"
    assert sql_logger_for("ROLLBACK").name == "comraide.sql"
    assert sql_logger_for("").name == "comraide.sql"


def test_colors_enabled_respects_no_color_and_force_color(monkeypatch) -> None:
    class Tty:
        def isatty(self) -> bool:
            return True

    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    assert colors_enabled(Tty()) is True
    assert colors_enabled(object()) is False
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert colors_enabled(object()) is True
    monkeypatch.setenv("NO_COLOR", "1")
    assert colors_enabled(Tty()) is False
