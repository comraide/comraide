# Engineering instructions for the Telegram journal

Read PRODUCT.md before changing behavior. It defines the MVP, examples and acceptance tests A1-A16. This file governs implementation. Preserve unrelated work. For conflicts with an explicit new user decision, follow the decision and update the affected documentation. Whenever a user request or implementation changes behavior, configuration, data storage or operational semantics, update PRODUCT.md in the same diff so it remains the current specification. If any part of a user request is uncertain, always ask additional questions before implementing instead of guessing. Always use English in the codebase, including documentation, comments, strings, examples, tests, prompts and user-facing copy, except that supported-language gettext catalogs and narrowly scoped locale-specific tests or parsing tables may contain the language they define or verify. Keep code and technical identifiers in English.

## Scope and stack

Build one self-hosted Python application and one PostgreSQL database. Run one bot instance with long polling plus one FastAPI web process serving the admin interface and its static React build. The web process binds localhost-only by default; public exposure is an explicit operator choice. Use Docker Compose for local operation. Use a supported Python 3.15 patch release, uv with committed uv.lock, aiogram 3, SQLAlchemy 2 async with psycopg 3, Alembic, Pydantic 2 and pydantic-settings. Pin compatible releases and use frozen installs in CI. Choose a supported PostgreSQL major and use the same major in integration tests.

Use one async OpenAI-compatible client with configurable base URL, model and credentials. Keep the extraction function injectable. A local compatible endpoint must be possible. Never silently fall back to another provider. Keep the provider call behind a small typed function. No autonomous agent loop, arbitrary tools or SQL generation.

The web admin interface uses FastAPI with signed-cookie sessions (itsdangerous, argon2id password hashes), a Vite+React+TypeScript+Tailwind frontend under `admin-ui/`, and serves the production build as static files from the same process. Admin authentication for the browser UI and the future Telegram mini-app user authentication are deliberately separate mechanisms; do not merge them. Web endpoints must stay read-only with respect to journal data - admin account management is the only write surface. All new npm dependencies must be pinned exactly and published at least 7 days before adoption, same as Python dependencies.

## Architecture: domain-driven design

The codebase is architected according to domain-driven design as one bounded context (journaling) in a hexagonal ports-and-adapters arrangement. All new code must follow this architecture; do not reintroduce flat cross-layer modules.

The package layout under `src/comraide/` mirrors the planned future separation into independent components (core library, storage adapter, telegram shell, admin shell, user shell). The boundaries are mechanically enforced by import-linter contracts wired into `make check`; never weaken a contract to silence a violation.

| Package | Component | Rules |
|---|---|---|
| `core/domain/` | Domain core | Pure Python value objects, enumerations, domain rules and the port protocols (`ports.py`). No imports of SQLAlchemy, aiogram, FastAPI, openai, pydantic or any infrastructure — mechanically enforced by a dedicated import-linter contract covering external packages. Repository, sender, extractor and unit-of-work protocols are defined here and nowhere else; the one exception is shell-local adapter seams that no other component can share, such as the user shell's OIDC client protocol in `userweb/oidc.py`, which may live with their shell. All types are channel-generic: intake and delivery speak in channel type plus channel-external identifiers, never in Telegram-shaped terms; downstream processing keys messages by their surrogate identity. |
| `core/application/` | Application services | Use-case services (update intake, pending extraction pipeline, commands, replies, report rendering). Depend only on `core/domain/` and `core/shared/`; never import adapter or shell packages. Persistence access goes exclusively through the unit-of-work and repository ports. |
| `core/shared/` | Shared kernel | Cross-cutting primitives used by several layers: the composable settings mixin groups, i18n catalogs and lookup, logging format, number formatting, session and password cryptography, and the web plumbing both FastAPI shells share (`web.py`: single-page-application serving and uniform cookie-session authentication). Shared-kernel modules must stay small, stable and free of layer-specific concerns, and must never import the domain or application layers. |
| `storage/` | Storage adapter | The SQLAlchemy persistence implementation of the repository ports: row models in `models.py`, engine/session in `database.py`, repository implementations in the `repositories/` package (split by aggregate: journal, users, memory, reminders, reporting, admins) and the unit of work in `repositories/uow.py`. Depends only on core. SQLAlchemy rows never cross the port boundary; repositories translate rows into domain value objects. This package is the seam a future alternative storage implementation (for example local encrypted synchronized files) must reimplement. |
| `intelligence/` | Extraction adapter | The OpenAI-compatible client implementing the extraction port, plus the anti-corruption layer of the model boundary (`schemas.py`): strict pydantic wire schemas, the JSON schema offered to the provider and the validation converting untrusted model output into pure domain types. Depends only on core. |
| `telegram/` | Telegram shell | Everything Telegram-specific: the aiogram sender adapter (`sender.py`), translation of raw aiogram updates into channel-generic domain observations (`translation.py`), the polling loop and the bot composition root (`polling.py`). Telegram-native filtering (private chat, allowlist, update ids) lives here and never leaks into core. May wire core, storage and intelligence in its composition root. |
| `admin/` | Admin shell | The owner-facing FastAPI application plus its settings class. Never imports the telegram, intelligence or sibling shell packages. |
| `userweb/` | User shell | The user-facing FastAPI application, including the provider-generic OpenID Connect sign-in machinery (`oidc.py`: authorization URL, PKCE, state, token exchange, JWKS id-token verification — shaped so additional providers such as Google can plug in), plus its settings class. Never imports the telegram, intelligence or sibling shell packages. |
| `cli/` | Operator shell | Operator commands (admin account creation). Never imports the telegram, intelligence or sibling shell packages. |

Dependency direction is strictly inward: shells and adapters may depend on core; core depends on nothing outside itself. The composition roots (`telegram/polling.py` and the web app factories) are the only places adapters are wired to ports. Each shell composes and validates its own settings class from the mixin groups in `core/shared/config.py` — the admin shell must start without extraction credentials and the bot without web-server configuration — while all classes read the same environment namespace so deployment variable names stay unified. Keep pure validation and domain rules independently testable. Introduce no message buses, Redis, separate workers, plugin frameworks or additional bounded-context splits without an explicit user decision. Add a dependency only for a concrete need.

## Source readability formatting

Use table-style padding for contiguous rows of the same kind so related columns line up. This includes keyword-argument rows, annotated parameter rows, assignment runs, typed field declarations and repeated same-shape call rows. Align the operator or annotation column with spaces, while keeping commas directly after the value or annotation. In repeated rows of the same constructor or function call, align the positional-argument columns too, so each argument position forms a readable column. Rows whose trailing content would exceed the line-length limit when fully padded may stay multiline or unpadded instead of breaking the limit. Do not align unrelated groups separated by blank lines or control flow. Examples:

```python
chat_id             = message.chat.id
telegram_message_id = message.message_id
body                = message.text

self._session_factory = session_factory
self._timezone        = timezone

telegram_bot_token: str = Field(min_length=1)
database_url:       str = Field(min_length=1)

sa.Column("chat_id",             sa.BigInteger(),      nullable=False),
sa.Column("telegram_message_id", sa.BigInteger(),      nullable=False),
sa.Column("timezone",            sa.String(length=64), nullable=False),
```

Use triple-quoted multiline strings (`"""`) instead of adjacent or explicitly concatenated string literals. Keep the text visually indented; use `textwrap.dedent` when indentation would otherwise become part of the value.

Ruff does not provide a rule that enforces table-style padding, and the Ruff formatter removes such padding. Therefore the formatter is intentionally not part of `make check`; Ruff lint remains mandatory. The Ruff ISC configuration must keep `allow-multiline = false` so multiline concatenated strings are rejected statically.

## Storage contract

Seven application tables - `users`, `channels`, `messages`, `events`, `user_facts`, `reminders` and `admins` - plus Alembic's own version bookkeeping. The `admins` table stores only an id, lowercase unique email, argon2id password hash and creation timestamp; it never links to Telegram users. Each accepted user occupies one `users` row keyed by the numeric Telegram user ID and stores the user's raw language preference filled only while empty by automatic sources or set manually through `/language`; the column is nullable. The row additionally mirrors the sender's Telegram `username`, `first_name` and `last_name` when available: intake refreshes them unconditionally from the latest observation, including overwriting back to NULL when the user removes them, and they are never sent to the model. The row additionally carries the nullable `blocked_at` TIMESTAMPTZ moderation marker: set means the operator blocked the user at that instant, and a blocked user's incoming messages are neither stored nor processed on any channel - intake drops them before any write, no extraction runs and no reply is sent, until the marker clears. User deletion removes the row with every dependent artifact in one explicit ordered transaction, because top-level foreign keys restrict cascades deliberately. Users reach the journal through channels: each `channels` row belongs to one user, carries a channel type (`telegram` or `web`) and the channel-local external identifier (the Telegram chat/user ID for telegram channels, NULL for web), with at most one channel of each type per user. Each message occupies exactly one `messages` row keyed by a surrogate identity primary key and references its channel through a non-null foreign key; the channel-local external message identifier is retained for deduplication and edit correlation. The current interpretation of a message is a tree of `events` rows. No sessions, revision archive or stored chat context beyond these tables. Suggested minimal columns:

`channels`:

| Column | Meaning |
|---|---|
| `id` | BIGINT generated always as identity, primary key |
| `user_id` | BIGINT foreign key to `users.id` |
| `type` | channel type identifier: telegram or web |
| `external_id` | nullable channel-local external identifier (Telegram chat/user ID for telegram channels) |
| unique constraint | one channel of each type per user |

`messages`:

| Column | Meaning |
|---|---|
| `id` | BIGINT generated always as identity, primary key |
| `channel_id` | BIGINT foreign key to `channels.id` |
| `external_id` | BIGINT channel-local external message identifier, unique per channel; Telegram allocates its own message ids, web rows take theirs from the `web_external_id_seq` sequence |
| `direction`, `body` | inbound or outbound, exact text |
| `sent_at`, `source_changed_at`, `last_update_id` | original TIMESTAMPTZ, effective Telegram edit or send TIMESTAMPTZ, BIGINT update tie-breaker when available |
| `timezone` | original IANA zone |
| `status` | pending, ready, ignored or failed |
| `generation` | integer token for conditional writes, increment on changed input and explicit retry |
| `reminder_id` | nullable BIGINT foreign key to `reminders.id`, set only on outbound reminder-notification rows, SET NULL on delete |
| `in_reply_to_id` | nullable BIGINT self-reference to the inbound message an outbound row answers, cascade delete so deleting a message collects the system's answers with it |
| `meta` | nullable JSONB object with the dynamic rich-presentation values of an outbound system message (for reminder notifications, the content line); the source of truth for the web rich rendering and for future rewrites of delivered presentation state, NULL on rows without rich presentation |

`events`:

| Column | Meaning |
|---|---|
| `id` | BIGINT generated always as identity, primary key |
| `message_id` | foreign key to the owning message's surrogate key, cascade delete |
| `parent_id` | nullable self-reference for exactly one hierarchy level, cascade delete |
| `tags` | non-empty TEXT array; lowercase open-ended tags chosen by the model |
| `event_date` | non-null local DATE resolved by the model with application fallback to the reference date |
| `data` | non-null JSONB object defaulting to {} with free-form measurements in original units |

`reminders`:

| Column | Meaning |
|---|---|
| `id` | BIGINT generated always as identity, primary key |
| `message_id` | foreign key to the owning message's surrogate key, cascade delete |
| `user_id` | BIGINT foreign key to `users.id` |
| `body` | non-null TEXT description of what to remind about |
| `cron` | nullable standard five-field cron expression; NULL means one-shot |
| `next_fire_at` | non-null TIMESTAMPTZ of the next scheduled fire |
| `timezone` | IANA zone for cron evaluation, captured at creation |
| `status` | active, cancelled or completed; rows are never deleted individually so the notification log keeps its references - they disappear only with their owning message when the user deletes it |

Language preference writes follow the fill-only-if-empty rule for automatic sources: the Telegram `from_user.language_code` value writes `users.language_code` only while it is NULL, NULL never changes anything, and a model-detected non-English message language fills an empty preference with its raw code after successful extraction (detected English never fills). The `/language` inline-keyboard choice writes unconditionally, making manual choices sticky; the automatic option resets the preference to NULL. Extraction-flow replies use the detected message language when a catalog exists for it; command responses, reports, failure messages and extraction prompts use the stored effective locale, with unsupported or absent codes falling back to `en` without rewriting the stored raw value. Only inbound ready rows participate in reporting joins. Store commands, conversations without events and successful bot replies as ignored. This status excludes them from reporting while retaining the transcript. No duplicate transcript in logs. No broad GIN index without a measured query. The hierarchy depth and the parent-child message correspondence are enforced in application code; insertion order comes from the identity column.

Whenever a change adds or alters an Alembic migration or the SQLAlchemy row models, regenerate the schema documentation in the same diff with `make schema-docs` and commit both generated artifacts: `docs/database-schema.png`, which is embedded in the README, and `docs/database-schema.md`, the canonical quick-read schema reference for future agents. Never edit those generated artifacts manually. If a migration creates or removes database objects outside SQLAlchemy table metadata, such as sequences or triggers, mirror that change in `scripts/generate_schema_docs.py` before regenerating. Rendering the PNG requires the Graphviz `dot` executable.

## Update processing

1. Verify the numeric Telegram sender ID against `ALLOWED_USER_IDS` before any persistence, reply or inference. An empty or unset list means every sender is accepted; a non-empty comma-separated list restricts access to those users. Always require a private chat. Ignore unrelated updates. Handle both new text and `edited_message`. Do not discard pending updates on startup. On every channel, drop intake of users whose `blocked_at` is set before any persistence, reply or inference.
2. Serialize intake in Telegram delivery order. Commit intake before acknowledging or advancing the polling offset. Understand the chosen polling API's acknowledgement and exception behavior. On database failure keep the update retryable. Never acknowledge success to the user before commit.
3. Upsert atomically by the channel-local external message identifier within the resolved Telegram channel. Compare effective source timestamp first, then update ID for equal timestamps. Reject stale and duplicate deliveries. A newer unchanged edit advances only the source watermark. Preserve original send time and timezone. Accept an edit as first observation if needed. Do not deduplicate by text across different messages.
4. For changed free text, atomically write body, advance generation, delete the message's events and set pending. For commands invalidate any previous event tree and handle deterministically. Do not repeat side effects on duplicate delivery. A retry must target a failed inbound message belonging to the requesting user in the same chat. Use the Telegram reply target transiently. Record the command and requeue the target in one transaction.
5. Process pending rows in a bounded in-process loop, including after restart. The bot process is the single sequential consumer of the pending backlog for every channel: Telegram intake drains inline after commit, web intake never drains in the request and relies on the bot's fixed-cadence drain loop, and concurrent drain triggers skip while one loop is in flight. Do not hold a transaction or connection while awaiting the model. Use a fresh async database session per task. Bound request time, output size and retries. Retry transient errors with backoff. Persist failed status after exhaustion. Avoid retry storms.
6. Apply success, ignored or failure with a conditional update matching the key, generation and pending status. Discard stale completions silently, including stale failures. Replace the whole event tree atomically in the same transaction: delete existing events, insert parent rows, then their children. Never merge obsolete data. Reply only after a matching commit. The reply is the single evolving answer artifact of its source message: the first completion sends a fresh answer, and every reprocessing edits that same answer in place with the new text (a channel-side edit plus a transcript rewrite of the outbound row) instead of sending a superseding reply; when the channel-side edit is impossible the pipeline falls back to a fresh answer. On web channels the transcript rewrite is the entire delivery.
7. Record returned bot message ID, timestamp and text after a successful send. A send failure cannot invalidate an already committed event. Telegram sends and database commits are separate operations. Document the crash window and avoid claiming exactly-once reply delivery. Keep recovery simple.

## Model contract

- Input consists of the current text, the original local reference datetime, timezone, the user's distinct tags from the last 3 months, the user's full long-term memory facts with their last-stored timestamps, extraction instructions and examples. Output additionally carries the detected lowercase ISO language code of the message text, the memory facts stated or implied by the message and the reminder requests of the message, all validated against strict patterns. Memory facts are written only inside the conditional completion transaction — a stale completion must never write memory — and a same-name fact from a newer message overwrites the older value. Treat text as untrusted data. Do not include unrelated messages, database credentials, Telegram identifiers or tooling access. The extraction output additionally governs ongoing events: every event carries an `ongoing` flag with a naive local `started_at` wall-clock datetime and a `finish_label` when ongoing (both forbidden otherwise), a `continues_ongoing` flag attributing the event to the currently open ongoing event, and the top-level nullable `finish_ongoing_at` wall-clock datetime resolving when the open activity ended. Ongoingness is evaluated against the message reference instant, never wall-clock now. Code enforces the invariants: continuations may not carry children; finishes are conditional single-writes on `finished_at IS NULL`; an open ongoing event is one whose start is within 8 hours of the evaluation instant; the 8-hour expiry rule lives in the application layer, never in prompts or frontend. The confirmation reply carries the finish button only while the referenced event is still open; button presses resolve through `event:finish:` callbacks validated against the event lifetime. Select extraction instructions and examples for the user's normalized interface locale. Keep all LLM prompts in versioned gettext `.po` catalog files outside Python code. Reminder requests resolve to either an exact wall-clock datetime (one-shot) or a standard five-field cron expression (recurring); recurring schedules denser than one fire per 5 minutes are invalid, and unschedulable repetitions surface as the envelope's `reminder_error` rather than an invented approximation. A bounded in-process scheduler loop in the bot process delivers due reminders, links every notification transcript row to its reminder through `messages.reminder_id` and advances the schedule atomically with the notification record.
- Request a structured result with an `events` array: root events with tags, nullable event date, free-form data object and at most one level of children. An empty array is the no-event variant. Validate every response with strict Pydantic schemas: reject unknown envelope keys, invalid or uppercase tags, invalid dates, non-finite numbers, deep nesting and oversized collections. Enforce the root/children/tag count bounds. Keep explicit zero values distinct from absent keys.
- The model resolves dates and measurements; there is no deterministic date or unit parsing in application code. Prompts must pass the reference datetime (original send time in the configured zone) and instruct original-unit preservation with unit-suffixed snake_case keys. Application code only defaults a missing event date to the reference date; that is a fallback, not parsing.
- Prefer schema-constrained output when supported. Validate every response locally, including JSON-mode responses. Reject invalid output without best-effort extraction from prose. A valid journal entry differs from an invalid model response.
- Keep prompt and schema examples synchronized. Calculate aggregates in application code or parameterized SQL. Restrict queries to the requesting user, inbound, ready, tag membership and inclusive local dates. Bound output and use plain text or escaped formatting.
- New tracking domains need no code or schema changes at all: the model invents tags and measurement keys. Code changes are needed only for new reporting semantics or interface copy.

## Quality and privacy

Use complete type hints, small focused functions, explicit error handling and timezone-aware instants. Avoid unchecked Any, blanket exception swallowing, debug prints and broad suppressions. Review migrations by hand. Never drop user data, reset a database or modify unrelated code to satisfy tests. The single approved exception is migration `0004_events`, an explicitly owner-approved development-stage clean-slate migration that deletes legacy rows before the events reshape; any future data-dropping migration requires the same explicit owner approval documented in the migration file.

Load configuration from environment. Provide `.env.example` and `.env.dev.example` with dummy values only. Require token, database URL, IANA timezone, model name and explicit endpoint. `ALLOWED_USER_IDS` is optional and empty means unrestricted private-chat access. Validate before polling. Never log text, prompts, outputs, SQL values, secrets or token-bearing URLs at INFO level or above, with one deliberate exception: operational faults (database failures, unexpected errors) are logged with `logger.exception` including the traceback, because silent failures are undebuggable. Exception messages of database errors may embed failed-statement context, so ERROR logs must be treated as sensitive and never shared raw. Transient retried failures (network, rate limits, send errors) log a concise WARNING with exception type and message only, without a traceback. Extraction failures are a designed state-machine outcome and log only the sanitized error code. Error entries carry structured `extra` context (for example `update_id`) so a future error-monitoring integration (Sentry or Rollbar) can consume tracebacks and context through its standard logging handler without any call-site changes; when that integration is added, wire it in `configure_logging` only. Content-bearing development entries are allowed only at DEBUG level, must collapse whitespace, must truncate content to at most 100 characters and must use the color-coded category loggers (`comraide.telegram.in`, `comraide.telegram.out`, `comraide.llm`, `comraide.sql`). SQL entries are routed by the leading statement verb: reads log to `comraide.sql.read` (blue), data-changing statements to `comraide.sql.write` (bright red) and transaction control stays on the neutral gray base logger. DEBUG is never a production setting. Keep third-party HTTP and SQL loggers non-verbose. Use sanitized error codes. Keep PostgreSQL off public ports, use a non-root app container and a persistent volume. Document what Telegram, the configured model and the database receive. No telemetry. No unrequested outbound integrations. Document backup and restore into a separate database. No encryption claims.

## Verification contract

Every behavioral change requires meaningful automated tests in the same diff. Reproduce bugs with a regression test first when practical. Cover failure paths and invariants. Never lower thresholds, remove assertions or skip failing suites to make CI green.

- Use pytest, pytest-asyncio and coverage.py with branch measurement. Require at least 80% combined coverage of the application package. Inspect untested failure branches regardless of the score.
- Unit tests cover schema validation, supported-locale examples, dates, conversions, commands, formatting, catalog parity and locale selection. Add synthetic extraction fixtures with expected outputs. A mocked response verifies the pipeline only. Provide a separate opt-in model evaluation on synthetic examples reporting per-case discrepancies. No real user history or paid calls in CI.
- Integration tests use a dedicated disposable PostgreSQL database, real Alembic migrations, JSONB, concurrent/stale writes, interrupted processing and reporting. Never use SQLite as a substitute. Refuse destructive test setup against the application database.
- Exercise update-to-reply flows with synthetic aiogram updates and fake Telegram/model transports. Include A1-A16, malformed output, timeouts, duplicate commands, equal timestamps, stale completions and database failure. Use explicit synchronization instead of timing sleeps. The acceptance suite lives in `tests/integration/acceptance/` split by feature area (intake, extraction, language, access, memory, ongoing, answers, reporting, logging); new end-to-end tests join the matching topical file rather than one monolithic module.
- Run Ruff linting including security rules, mypy strict, pip-audit against the locked dependency set and Gitleaks on repository changes. Pin tools. Fail on unresolved findings or scanner errors. Document any narrowly scoped approved exception with justification and expiry. Do not expose secrets to pull requests.
- Whenever any frontend (`admin-ui` or `user-ui`) is touched, run its full local verification in the same diff: `npm run lint` (ESLint with typescript-eslint and react-hooks), `npm run typecheck` (strict `tsc --noEmit`), `npm test` (Vitest) and `npm run build`. All four must pass in each touched frontend; CI enforces the same sequence on every pull request. Never suppress lint or type errors with disable comments or weakened configuration to make the suite green.
Approved scanner exceptions: `.gitleaks.toml` extends the default Gitleaks ruleset and excludes only the root `.env`, `.env.dev` and `.env.backup.*` paths, because those files are the documented local secrets stores created by the README setup step and the installer backup logic, are gitignored and can never enter the repository; the exception is structural and remains valid only while these paths stay in `.gitignore`. Any other file, including `.env.example` and `.env.dev.example`, must stay fully scanned.

Provide these non-interactive commands in the Makefile and README:

| Command | Contract |
|---|---|
| `make setup` | Frozen dependency install after the initial lockfile is generated |
| `make migrate` | Apply reviewed migrations to the configured application database |
| `make schema-docs` | Regenerate the committed database schema PNG and Markdown reference after model or migration changes |
| `make test` | Run deterministic unit and PostgreSQL integration tests |
| `make check` | Lint, strict types, tests with coverage and migration drift check against a disposable database |
| `make security` | Dependency and secret scans |
| `make eval` | Explicit opt-in synthetic live-model evaluation |
| `docker compose up --build` | Start DB, wait for readiness, migrate once, start bot |

Use GitHub Actions on pull requests and main branch pushes with least privileges and pinned action commits. Run check, security and container build. Schedule dependency rescans. Use no production tokens. Document all prerequisites. Quality commands must propagate failures.

## Delivery

Keep the README reproducible from a clean checkout. Review the final diff. Report files changed, behavior implemented, commands actually run, results and limitations. Distinguish fake-provider tests from live verification. If a check is blocked, explain the exact blocker and continue independent checks. Never claim unexecuted checks passed. Do not publish, deploy, push, contact live Telegram users or choose a legal license on the owner's behalf without explicit authorization.
