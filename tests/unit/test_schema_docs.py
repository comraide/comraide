import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_module() -> object:
    script = ROOT / "scripts" / "generate_schema_docs.py"
    spec = importlib.util.spec_from_file_location("generate_schema_docs", script)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def schema_markdown() -> str:
    return load_module().schema_markdown()


def test_schema_markdown_documents_every_application_table() -> None:
    markdown = schema_markdown()

    for table in ("users", "channels", "messages", "events", "user_facts", "reminders", "admins"):
        assert f"### `{table}`" in markdown
    assert "`alembic_version` bookkeeping table" in markdown
    assert "| `web_external_id_seq` | sequence |" in markdown


def test_schema_markdown_documents_columns_constraints_indexes_and_relationships() -> None:
    markdown = schema_markdown()

    assert "| `meta` | `JSONB` | yes | — | — |" in markdown
    assert "| `tags` | `TEXT[]` | no | — | — |" in markdown
    assert "| `blocked_at` | `TIMESTAMPTZ` | yes | — | — |" in markdown
    assert "server `0`; Python `0`" in markdown
    assert "server `'{}'::jsonb`; Python callable `dict`" in markdown
    assert "- `messages_meta_object_check`:" in markdown
    assert "`meta IS NULL OR jsonb_typeof(meta) = 'object'`" in markdown
    assert "- `events_open_idx` (`message_id`)" in markdown
    assert "`finished_at IS NULL AND started_at IS NOT NULL`" in markdown
    assert "| `messages.reminder_id` | `reminders.id` | SET NULL |" in markdown
    assert "| `events.parent_id` | `events.id` | CASCADE |" in markdown


def test_render_diagram_requires_graphviz(monkeypatch: pytest.MonkeyPatch) -> None:
    module = load_module()
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)

    with pytest.raises(RuntimeError, match="Graphviz 'dot' is required"):
        module.render_diagram()


def test_committed_schema_markdown_is_current() -> None:
    generated = schema_markdown()
    committed = (ROOT / "docs" / "database-schema.md").read_text(encoding="utf-8")

    assert committed == generated
