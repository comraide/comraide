# Personal Telegram journal

A self-hosted bot for private-chat users. It stores each user's text messages in PostgreSQL, analyzes each message independently through a configured OpenAI-compatible endpoint and returns localized confirmations, per-user record lists and simple totals. English is the default interface and Russian is available for users whose Telegram language code is exactly `ru`.

The main architectural constraint is that one Telegram message occupies exactly one row in `messages`. The event type, local date and JSONB object live in the same row. Every transcript row references one row in `users`. There are no event tables, sessions, relationships between messages, Redis, web panel, plugins or autonomous agents.

## Operator quick start

You need Docker with Docker Compose v2, a Telegram bot token and an accessible OpenAI-compatible endpoint. Numeric Telegram user IDs are needed only if you want to restrict access.

1. Copy the environment example and fill in every value:

   ```sh
   cp .env.example .env
   ```

   Required variables:

   | Variable | Meaning |
   |---|---|
   | `TELEGRAM_BOT_TOKEN` | token from BotFather |
   | `DATABASE_URL` | PostgreSQL URL for running outside Compose; inside Compose it is overridden automatically |
   | `POSTGRES_PASSWORD` | container database password; use letters and digits that do not need URL escaping |
   | `TIMEZONE` | IANA zone, for example `Europe/Moscow` |
   | `OPENAI_BASE_URL` | explicit http/https endpoint, for example `https://api.openai.com/v1` or a local compatible server; do not embed a username or password in the URL |
   | `OPENAI_API_KEY` | key required by the selected endpoint; use the value required by a local server |
   | `OPENAI_MODEL` | model name |

   Optional access control:

   | Variable | Meaning |
   |---|---|
   | `ALLOWED_USER_IDS` | comma-separated numeric Telegram user IDs allowed to use the bot; unset or empty means every private-chat user is accepted; changes apply when the bot process starts |

   Configuration migration note: the former `OWNER_USER_ID` variable is no longer read. Before upgrading an existing installation, copy the desired IDs to `ALLOWED_USER_IDS`; otherwise the new unrestricted-empty behavior applies.

   For a local endpoint without JSON Schema support, set `OPENAI_STRUCTURED_OUTPUT=false`; the request then uses a plain JSON object while strict local Pydantic validation still applies. Request time, output size and retry count are bounded by `OPENAI_TIMEOUT_SECONDS`, `OPENAI_MAX_OUTPUT_TOKENS` and `EXTRACTION_MAX_RETRIES`.

2. Validate the configuration and start the services:

   ```sh
   docker compose config --quiet
   docker compose up --build
   ```

   Compose starts PostgreSQL without publishing its port, waits for readiness, applies migrations once in the `migrate` service and starts the bot's long polling loop. Stop it with `Ctrl+C` or `docker compose down`; the `postgres_data` volume is retained.

   Existing installations are migrated without dropping transcript rows: the `users` backfill uses the private chat ID as the Telegram user ID, which is how Telegram represents user-bot private chats. Because historical rows predate language capture, existing users initially receive NULL; they use the English fallback until the stored raw value is corrected from the next accepted inbound Telegram update. Create and verify a backup before upgrading, as with any schema migration.

3. In Telegram send `/start`, then send the test message `Started a workout`. The bot should reply with a short confirmation.

## What the bot does

- Accepts only text messages and edits (`message`, `edited_message`) from accepted users in private chats. When `ALLOWED_USER_IDS` is set, unlisted users are ignored before storage, inference or replies. Groups and non-text updates are always ignored.
- Creates one `users` row for each accepted Telegram user, stores the user's latest raw Telegram interface language code and keeps `/list`, `/stats` and `/retry` isolated per user.
- Stores every accepted inbound text, including commands and questions, plus successfully sent text replies. Editing replaces the interpretation in the same row. Deleting a Telegram message does not delete the local copy.
- Analyzes free-form messages independently, without neighboring context. Commands are handled only by code.
- After a successful write it replies, for example: `Saved: run | 5 km | 27 min`. After an edit the reply may start with `Updated:`.
- If analysis fails, the text remains in the database with status `failed`. `/retry`, sent as a reply to your unanalyzed message, queues the same row again.
- Questions, ordinary conversation, commands and bot replies have status `ignored` and are excluded from statistics.

First-version types are `workout`, `activity`, `food` and `journal`. Finance is intentionally not implemented.

## Interface languages

The bot reads Telegram `from_user.language_code` on every accepted inbound message or edit and updates `users.language_code` to the latest raw value, including NULL when Telegram omits it. Exact `ru` selects Russian; exact `en` selects English; absent or unsupported codes fall back to English without rewriting the stored raw value. Command responses, confirmations, reports, analysis-failure messages and the LLM extraction prompt use that effective locale. Slash command names, event types, schema keys and JSON metric keys stay the same in every locale.

Message catalogs and LLM prompts live outside Python code in `src/journal_bot/locales/<locale>/LC_MESSAGES/journal_bot.po`. The runtime discovers catalog directories that contain this file. Adding a future language therefore starts with a new gettext catalog; add deterministic date/unit parsing and tests when that language needs them.

## Bot commands

- `/start`, `/help` - instructions, examples and a brief description of data processing.
- `/list <type> <from> <to>` - up to 10 latest source records and the total number of matches. Both dates are inclusive. Example: `/list activity 2026-10-01 2026-12-31`.
- `/stats <type> <from> <to>` - record count. For `activity` it also sums explicitly stated distance and duration, for `food` explicitly stated kcal, and for `workout` it counts start markers. Example: `/stats activity 2026-10-01 2026-12-31`.
- `/retry` - only as a reply to the requesting user's own message whose analysis failed.

## Manual MVP verification

1. Send `Ran 5 km`. Confirm that the reply contains `5 km`.
2. Edit that message to `Ran 6 km`. A new confirmation should arrive, and `/stats activity <today> <today>` should show one record and 6 km.
3. Send `Lunch, 540 kcal` and `Ate an apple`. `/stats food <today> <today>` should show 540 kcal with data available for 1 of 2 records.
4. Break analysis temporarily with an unavailable endpoint or reproduce a model error on a staging deployment, then send `/retry` as a reply to the unanalyzed message.
5. Send the question `How much did I run in November?` and verify that it is stored in the archive but does not change `/stats`.
6. Restart the bot container while the model is delayed: the pending record should be picked up after startup.
7. If several users are allowed, send distinct activity notes from two accounts and verify that each account's `/list` and `/stats` show only its own records.

## Development and quality checks

You need Python 3.15, uv and PostgreSQL 18. Local integration tests use the separate `journal_bot_test` database on `localhost` by default; override it with `JOURNAL_TEST_DATABASE_URL`. The database name must contain `test`, otherwise the test setup refuses to run.

| Command | Purpose |
|---|---|
| `make setup` | install Python dependencies from committed `uv.lock` without updating versions |
| `make migrate` | apply migrations to `DATABASE_URL` from the environment or `.env` |
| `make test` | run deterministic unit and PostgreSQL integration tests |
| `make check` | Ruff lint, strict mypy, tests with branch coverage at least 80% and `alembic check` on a disposable database |
| `make security` | pip-audit against dependencies exported from the lockfile plus Gitleaks |
| `make eval` | explicit opt-in synthetic evaluation through the live configured model |
| `docker compose up --build` | start the DB, wait for readiness, migrate once and start the bot |

`make eval` may make paid requests to the selected endpoint and does not run in CI. Normal tests use fake Telegram/model transports; development and CI do not need real keys.

Lint exceptions are limited: `S101` is allowed only in `tests/**`, where `assert` is the standard pytest mechanism.
Project-controlled documentation, examples, comments, prompts and user-facing copy are English-only, except that supported-language gettext catalogs and narrowly scoped locale tests or parsing tables may contain the language they define or verify.

## Backup and restore

The operator controls backup scheduling and retention. Example logical backup from the running Compose deployment:

```sh
mkdir -p backups
docker compose exec -T db pg_dump -U journal --clean --if-exists journal > backups/journal.sql
```

Restore first into a separate database, for example `journal_restore`, not over the working database:

```sh
docker compose exec -T db createdb -U journal journal_restore
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U journal -d journal_restore < backups/journal.sql
```

After verifying the restored copy, the operator decides whether to switch. These commands do not delete the working database.

## Development logging

Set `LOG_LEVEL=DEBUG` in `.env` during development. The backend then writes color-coded entries to the terminal:

| Category | Color | Content |
|---|---|---|
| `telegram-in` | cyan | every accepted inbound message, text truncated to 100 characters |
| `llm` | magenta | model name, locale, reference date and truncated input text for each extraction request, plus the validated event type/date of each response |
| `telegram-out` | green | every answer sent to Telegram, truncated to 100 characters |
| `sql` | blue | every SQL statement on one line with parameter values truncated to 100 characters each |

Newlines in logged content are collapsed to single spaces. Colors are enabled automatically on a terminal, can be forced with `FORCE_COLOR=1` (useful inside `docker compose up`) and disabled with `NO_COLOR=1`. At `INFO` and above none of these entries appear; production installations must keep the default level.

## Privacy and data flows

- Telegram receives messages and replies as part of normal Telegram Bot API operation.
- The configured model endpoint receives the locale-selected system instruction, synthetic examples, the current message text, original local reference date and IANA timezone. Telegram identifiers, neighboring messages, SQL and database credentials are not included in the request.
- This installation's PostgreSQL database stores Telegram user IDs, raw interface language codes when Telegram provides them, the full source text of inbound messages and successful replies, status, type, event date and JSONB.
- At the default `INFO` log level, logs never contain message text, prompts, model responses, SQL statements, secrets or token-bearing URLs. Third-party HTTP and SQL loggers are pinned to non-verbose levels.
- `LOG_LEVEL=DEBUG` is a development mode: it emits color-coded entries for received messages, LLM requests, sent answers and all SQL statements including parameter values. Content is single-lined and truncated to 100 characters, but it is still journal content - never enable DEBUG on a production installation or share DEBUG logs.
- There is no telemetry, web panel or unrequested outbound integration. This README makes no encryption claims.

## Reply delivery and failures

Analysis is committed to PostgreSQL before the confirmation is sent. Telegram send and database commit are separate operations. If the process crashes in the small window between commit and send, the event is preserved but the user confirmation and its transcript may be missing. Exactly-once reply delivery is neither automatic nor claimed. A send failure does not roll back an already saved event; repeated Telegram update delivery does not create a second row or restart analysis after successful processing.

If PostgreSQL is unavailable, the bot does not confirm the record and does not advance the polling offset for the unprocessed update. Pending rows are picked up at startup. Text whose model analysis failed is excluded from statistics until a successful `/retry` or edit.

## MVP limitations

Old chats, media and voice messages are not imported; deletion in Telegram is not synchronized. There is no finance tracking, charts, recommendations, arbitrary analytical questions, relationships between messages or duration calculation from a `started`/`finished` pair. A mixed note remains one `journal` record and is excluded from `activity` and `food` totals.
