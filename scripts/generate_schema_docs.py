"""Regenerate the database schema diagram and agent-readable schema reference."""

import shutil
from pathlib import Path

from eralchemy.main import filter_resources, intermediary_to_schema
from eralchemy.sqla import declarative_to_intermediary
from sqlalchemy import CheckConstraint, Column, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import Index, Table

from comraide.storage.models import Base

ROOT          = Path(__file__).resolve().parents[1]
DOCS_DIR      = ROOT / "docs"
PNG_PATH      = DOCS_DIR / "database-schema.png"
MARKDOWN_PATH = DOCS_DIR / "database-schema.md"
TITLE         = "comraide database schema"
POSTGRES      = postgresql.dialect()

ADDITIONAL_DATABASE_OBJECTS = (
    (
        "web_external_id_seq",
        "sequence",
        "Mints channel-local external message identifiers for web-originated rows.",
    ),
)


def markdown_cell(value: str) -> str:
    return value.replace("|", "\\|")


def key_text(column: Column[object]) -> str:
    parts = []
    if column.primary_key:
        parts.append("PK")
    for foreign_key in sorted(column.foreign_keys, key=lambda key: key.target_fullname):
        parts.append(f"FK -> `{foreign_key.target_fullname}`")
    return "; ".join(parts) if parts else "—"


def default_text(column: Column[object]) -> str:
    if column.identity is not None:
        return "GENERATED ALWAYS AS IDENTITY"
    parts = []
    if column.server_default is not None and hasattr(column.server_default, "arg"):
        parts.append(f"server `{column.server_default.arg}`")
    if column.default is not None and column.default.is_scalar:
        parts.append(f"Python `{column.default.arg!r}`")
    elif column.default is not None and column.default.is_callable:
        callable_name = getattr(column.default.arg, "__name__", "callable")
        parts.append(f"Python callable `{callable_name}`")
    return "; ".join(parts) if parts else "—"


def unique_constraint_name(table: Table, constraint: UniqueConstraint) -> str:
    if constraint.name is not None:
        return constraint.name
    columns = [column.name for column in constraint.columns]
    if len(columns) == 1:
        return f"{table.name}_{columns[0]}_key"
    return "unnamed"


def column_type(column: Column[object]) -> str:
    compiled = column.type.compile(dialect=POSTGRES)
    return compiled.replace("TIMESTAMP WITH TIME ZONE", "TIMESTAMPTZ")


def index_columns(index: Index) -> str:
    names = []
    for expression in index.expressions:
        names.append(getattr(expression, "key", str(expression).split(".")[-1]))
    return ", ".join(f"`{name}`" for name in names)


def append_table(lines: list[str], table: Table) -> None:
    lines.extend(
        [
            f"### `{table.name}`",
            "",
            "| Column | PostgreSQL type | Nullable | Key | Default |",
            "|---|---|---:|---|---|",
        ]
    )
    for column in table.columns:
        nullable = "yes" if column.nullable else "no"
        row      = [
            f"`{column.name}`",
            f"`{markdown_cell(column_type(column))}`",
            nullable,
            markdown_cell(key_text(column)),
            markdown_cell(default_text(column)),
        ]
        lines.append(f"| {' | '.join(row)} |")

    checks = sorted(
        (
            constraint
            for constraint in table.constraints
            if isinstance(constraint, CheckConstraint)
        ),
        key=lambda constraint: constraint.name or "",
    )
    if checks:
        lines.extend(["", "**Check constraints:**", ""])
        for constraint in checks:
            lines.append(f"- `{constraint.name}`: `{constraint.sqltext}`")

    uniques = sorted(
        (
            constraint
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        ),
        key=lambda constraint: unique_constraint_name(table, constraint),
    )
    if uniques:
        lines.extend(["", "**Unique constraints:**", ""])
        for constraint in uniques:
            columns = ", ".join(f"`{column.name}`" for column in constraint.columns)
            lines.append(f"- `{unique_constraint_name(table, constraint)}` ({columns})")

    if table.indexes:
        lines.extend(["", "**Indexes:**", ""])
        for index in sorted(table.indexes, key=lambda item: item.name or ""):
            unique = " UNIQUE" if index.unique else ""
            where  = index.dialect_options["postgresql"].get("where")
            suffix = f" WHERE `{where}`" if where is not None else ""
            lines.append(f"- `{index.name}`{unique} ({index_columns(index)}){suffix}")
    lines.append("")


def relationship_rows() -> list[str]:
    rows = []
    for table in Base.metadata.tables.values():
        for column in table.columns:
            for foreign_key in sorted(column.foreign_keys, key=lambda key: key.target_fullname):
                rows.append(
                    (
                        f"`{table.name}.{column.name}`",
                        f"`{foreign_key.target_fullname}`",
                        foreign_key.ondelete or "—",
                    )
                )
    return sorted(rows)


def schema_markdown() -> str:
    lines = [
        "# Database schema",
        "",
        "Generated from `comraide.storage.models.Base` and the database-object list in",
        "`scripts/generate_schema_docs.py`.",
        "Do not edit this file manually; run `make schema-docs` after changing",
        "the SQLAlchemy row models or adding an Alembic migration.",
        "",
        "The PNG rendering of the application tables is",
        "[`database-schema.png`](database-schema.png), embedded in the README.",
        "The `alembic_version` bookkeeping table exists in migrated databases but is not part of",
        "the application's SQLAlchemy metadata, so it is intentionally absent from both artifacts.",
        "",
        "## Tables",
        "",
    ]
    for table in Base.metadata.tables.values():
        append_table(lines, table)
    lines.extend(
        [
            "## Additional database objects",
            "",
            "| Object | Type | Purpose |",
            "|---|---|---|",
        ]
    )
    for name, object_type, purpose in ADDITIONAL_DATABASE_OBJECTS:
        lines.append(f"| `{name}` | {object_type} | {purpose} |")
    lines.extend(
        [
            "",
            "## Relationships",
            "",
            "| Referencing column | Referenced column | On delete |",
            "|---|---|---|",
        ]
    )
    for source, target, on_delete in relationship_rows():
        lines.append(f"| {source} | {target} | {on_delete} |")
    lines.append("")
    return "\n".join(lines)


def diagram_image() -> bytes:
    tables, relationships = declarative_to_intermediary(Base)
    for table in tables:
        model_table   = Base.metadata.tables[table.name]
        model_columns = {column.name: column for column in model_table.columns}
        for column in table.columns:
            column.type = column_type(model_columns[column.name])
    tables, relationships = filter_resources(tables, relationships, sort_mode="original")
    image = intermediary_to_schema(tables, relationships, TITLE, extension="png")
    if not isinstance(image, bytes) or not image:
        raise RuntimeError("ERAlchemy did not render the database schema PNG")
    return image


def render_diagram() -> bytes:
    if shutil.which("dot") is None:
        raise RuntimeError("Graphviz 'dot' is required; install the graphviz system package")
    return diagram_image()


def main() -> None:
    image    = render_diagram()
    markdown = schema_markdown()
    DOCS_DIR.mkdir(exist_ok=True)
    PNG_PATH.write_bytes(image)
    MARKDOWN_PATH.write_text(markdown, encoding="utf-8")


if __name__ == "__main__":
    main()
