# comraide

A self-hosted bot for private-chat users. It stores each user's text messages in PostgreSQL, analyzes each message independently through a configured OpenAI-compatible endpoint and returns localized confirmations, per-user record lists and simple totals. English is the default interface and Russian is available for users whose Telegram language code is exactly `ru`. A web admin interface (FastAPI + React) lets the operator manage admin accounts and inspect users' message history with parsed events.

The main architectural constraint is that one Telegram message occupies exactly one row in `messages`, and its current interpretation is a small tree of rows in `events`: root events with at most one level of children, each carrying its own open-ended tags, event date and free-form JSONB measurements. Every transcript row references one row in `users`. There are no fixed event types, no sessions, no relationships between messages, no Redis, web panel, plugins or autonomous agents.

## Operator quick start

You need Docker with Docker Compose v2.20.2 or newer, a Telegram bot token and an accessible OpenAI-compatible endpoint. Numeric Telegram user IDs are needed only if you want to restrict access.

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

   Compose database migration note: the `db` service now belongs to the `compose-db` profile. New installations copying `.env.example` enable it automatically; an existing `.env` needs `COMPOSE_PROFILES=compose-db` for plain manual Compose commands. The production installer passes the correct profile itself. The PostgreSQL 18 image stores data below `/var/lib/postgresql`; operators carrying forward a volume initialized with the pre-18 `/var/lib/postgresql/data` layout must first restructure it into the versioned layout or use a verified logical backup and restore.

   Database name migration note: the Compose-managed PostgreSQL role and database are now named `comraide` instead of `journal`. Fresh installations are unaffected. A volume initialized before the rename still contains the `journal` role and database because PostgreSQL uses `POSTGRES_USER` and `POSTGRES_DB` only during first initialization. Before upgrading such an installation, either rename them inside the running database (`ALTER DATABASE journal RENAME TO comraide;` and `ALTER USER journal RENAME TO comraide;`, keeping the existing password) or set `COMPOSE_DATABASE_URL` in `.env` to the old `postgresql+psycopg://journal:<password>@db:5432/journal` connection string. The same rename invalidates existing web admin sessions because the session cookie is now named `comraide_admin_session`; admins simply sign in again.

   For a local endpoint without JSON Schema support, set `OPENAI_STRUCTURED_OUTPUT=false`; the request then uses a plain JSON object while strict local Pydantic validation still applies. Request time, output size and retry count are bounded by `OPENAI_TIMEOUT_SECONDS`, `OPENAI_MAX_OUTPUT_TOKENS` and `EXTRACTION_MAX_RETRIES`.

2. Validate the configuration and start the services:

   ```sh
   docker compose config --quiet
   docker compose up --build
   ```

   Compose starts PostgreSQL without publishing its port, waits for readiness, applies migrations once in the `migrate` service, starts the bot's long polling loop and starts the web admin interface on `http://127.0.0.1:8080` (localhost-only by default). Stop it with `Ctrl+C` or `docker compose down`; the `postgres_data` volume is retained.

3. Create the first admin account and sign in:

   ```sh
   docker compose exec web python -m comraide.interfaces.cli.create_admin you@example.com
   ```

   The command prompts for the password with hidden input (use `--password` only for scripted setups; 12+ characters required). Then open `http://127.0.0.1:8080` in a browser.

   Migration note: migration `0004_events` is an explicitly approved development-stage clean-slate migration - it **deletes all existing rows** in `messages` before moving interpretation into the new `events` table. Do not upgrade an installation whose data you care about without a verified backup and the understanding that pre-events history is intentionally discarded. Later migrations are ordinary non-destructive schema changes.

4. In Telegram send `/start`, then send the test message `Started a workout`. The bot should reply with a short confirmation.


## Production installation and upgrades with HTTPS

The supported production path is the standalone `scripts/deploy.sh` installer. It uses the prebuilt image `ghcr.io/comraide/comraide:latest` rather than building on the server. The CI workflow publishes that tag and an immutable commit-SHA tag for `linux/amd64` and `linux/arm64` after all quality jobs pass on `main` or `master`. The first published GitHub Container Registry package is private by default; open the package settings once and make it public before using the installer anonymously. To pin a verified commit instead of `latest`, run the installer with `APP_IMAGE=ghcr.io/comraide/comraide:<commit-sha>` on every run; the variable controls both the pulled image and the image Compose starts.

Prerequisites:

- a Linux server with Docker and Docker Compose v2.20.2 or newer;
- a public DNS name pointing to the server for the admin interface;
- inbound TCP ports 80 and 443 open for Let's Encrypt HTTP-01 validation and HTTPS;
- either PostgreSQL 18 managed by Compose (the default) or an external PostgreSQL 18 database reachable from containers. A `localhost` connection string refers to the container itself, not to the Docker host.

Run the installer from the directory that should contain the deployment:

```sh
mkdir -p comraide
cd comraide
curl -fsSL https://raw.githubusercontent.com/comraide/comraide/master/scripts/deploy.sh -o deploy.sh
chmod +x deploy.sh
./deploy.sh
```

The installer:

1. Downloads `compose.yaml` when it is absent; an existing `compose.yaml` is preserved and used as-is.
2. Asks whether PostgreSQL should be managed by Compose. Compose-managed deployment is the default and uses the persistent `postgres_data` volume. For an external database it asks for a `postgresql+psycopg://` connection string and does not start the `db` service.
3. Uses an existing `.env` after confirmation, or overwrites it only after an explicit choice. Overwriting first creates a timestamped `.env.backup.*` copy with owner-only permissions.
4. Asks for the bot token, optional allowlist, timezone, model endpoint credentials and model, structured-output support, public admin DNS name and Let's Encrypt contact email. It generates the PostgreSQL password when requested and always generates a strong `WEB_SESSION_SECRET`. The generated `.env` is mode `0600`, enables `WEB_COOKIE_SECURE=true` and activates the `tls` Compose profile.
5. Checks whether the `bot` or `web` container is already running, pulls the application image, applies Alembic migrations and then starts or force-recreates `bot` and `web` with the pulled image. Traefik is started separately and keeps its certificates in the persistent `traefik_letsencrypt` volume.

Traefik exposes only the admin web interface. It redirects HTTP to HTTPS, obtains and renews the certificate automatically and forwards requests to the FastAPI process. Telegram uses outbound long polling, so the bot itself needs no inbound port or Telegram webhook. After the first successful start, create the initial admin account:

```sh
docker compose exec web python -m comraide.interfaces.cli.create_admin you@example.com
```

Then open `https://your-admin-dns-name`. For later upgrades, rerun the same `deploy.sh` in the same directory, choose to use the existing `.env` and answer the database question again. The script detects the running application, runs migrations and recreates the application containers with the newly pulled image. It does not use registry credentials; the image package must be public, or the operator must authenticate Docker separately before running it.

Operators who configure Compose manually instead of using the installer can enable HTTPS by setting `WEB_DOMAIN`, `TRAEFIK_ACME_EMAIL` and `WEB_COOKIE_SECURE=true`, adding `tls` to `COMPOSE_PROFILES` and keeping `compose-db` in that list only when the included database is wanted. For an external database, remove `compose-db` and set `COMPOSE_DATABASE_URL` to the external `postgresql+psycopg://` URL used inside containers. The default `.env.example` keeps the localhost-only setup without TLS.

## What the bot does

- Accepts only text messages and edits (`message`, `edited_message`) from accepted users in private chats. When `ALLOWED_USER_IDS` is set, unlisted users are ignored before storage, inference or replies. Groups and non-text updates are always ignored.
- Creates one `users` row for each accepted Telegram user, stores the user's raw interface language preference and keeps `/list`, `/stats`, `/retry` and `/language` isolated per user.
- Stores every accepted inbound text, including commands and questions, plus successfully sent text replies. Editing deletes the message's events and replaces the whole tree after reanalysis. Deleting a Telegram message does not delete the local copy.
- Analyzes free-form messages independently, without neighboring context. Commands are handled only by code.
- Tags are open-ended: the model reuses the tags you already used in the last 3 months, falls back to `journal` for random notes and invents a new tag when you start tracking something new (reading, water consumption or anything else) - no code change or migration is ever needed for a new tracking domain.
- Dates and measurements are resolved by the model, which receives the original send date and time in your timezone. Measurements keep your original units: `80kg` stays `weight_kg: 80`, `5 miles` stays `distance_mi: 5`; nothing is converted.
- Hierarchical messages produce tree confirmations, for example `Saved: workout` followed by indented lines `- workout, squats | exercise=squats, reps=8`. After an edit the reply may start with `Updated:`.
- If analysis fails, the text remains in the database with status `failed`. `/retry`, sent as a reply to your unanalyzed message, queues the same row again.
- Questions, ordinary conversation, commands and bot replies have status `ignored` and are excluded from statistics.

## Web admin interface

The `web` compose service serves a React single-page admin interface and its JSON API from one FastAPI process. It binds to `127.0.0.1:8080` on the host by default; exposing it beyond localhost is an explicit operator decision and should only happen behind TLS (`WEB_COOKIE_SECURE=true` in that case).

- Authentication uses email+password admin accounts stored in the `admins` table with argon2id password hashes. Sessions are signed cookies (HttpOnly, SameSite=Lax, 7-day expiry).
- Set `WEB_SESSION_SECRET` to a long random value in production; when unset a random secret is generated at every start, which invalidates all sessions on restart.
- Failed logins are throttled per client and email (5 attempts per minute). Your own account and the last remaining admin account cannot be deleted.
- Admin pages: manage admin accounts, list Telegram users with message counts, and inspect any user's full transcript in historical order (20 messages per page) with parsed event tags, dates and measurement data.
- The interface is read-only for journal data. A future user-facing analytics part (Telegram mini-app) will use a separate Telegram-initData authentication mechanism, not admin accounts.

## Architecture

The backend follows domain-driven design as one bounded context in a hexagonal ports-and-adapters layout under `src/comraide/`:

- `domain/` — pure value objects, domain rules and port protocols; no framework imports
- `application/` — use-case services wired only to domain ports
- `infrastructure/` — SQLAlchemy repositories, the OpenAI-compatible extraction client, the aiogram sender, security helpers
- `interfaces/` — the Telegram polling entry point, the FastAPI web interface and CLI commands
- `shared/` — configuration, i18n, logging and number-formatting primitives

See AGENTS.md for the enforced dependency rules.

## Ongoing events

Continuous activities — a workout, a trip, a work session — are tracked as ongoing events. Write `I just started a workout` and the confirmation reply carries a **Finish workout** button (the model picks the label). While the activity is open, related messages (`Squats 80kg 3x8`) are stored as child events of it, while unrelated ones stay independent — the model decides, with the open event passed as context. The event finishes when you press the button, when you write something that clearly ends it, or automatically 8 hours after it started; starting a new ongoing activity closes the previous one. Events that are clearly past, momentary or self-contained are never marked ongoing. Events record full start/finish datetimes in the `events` table, and the admin interface shows ongoing status and time ranges.

## Long-term memory

Alongside events, the model extracts stable long-term facts about the user from every message — `location`, `age`, `weight`, `occupation` or any other free-form fact — stored in the `user_facts` table keyed by user and lowercase snake_case name. Every fact carries the timestamp of its last update, so time-dependent values like age remain interpretable years later. A newer message overwrites the same fact name; facts are written atomically with the interpretation, so superseded edits never corrupt memory. The user's full memory is passed to the model as context on every extraction, and the admin interface shows it in the left half of the user detail screen.

## Interface languages

The bot detects the language of every processed message through the model and answers in the message language when a catalog exists for it. The stored `users.language_code` preference is filled only while empty: by the Telegram `from_user.language_code` value when present (NULL never changes anything) and by a detected non-English message language (detected English never fills, since English is the fallback anyway). `/language` shows an inline keyboard with every available locale plus an automatic option; a manual choice is never overwritten by automatic sources, and automatic resets the preference. Exact `ru` selects Russian, exact `es` selects Spanish, exact `en` selects English; absent or unsupported codes fall back to English without rewriting the stored raw value. Command responses, reports, analysis-failure messages and the LLM extraction prompt use the stored effective locale. Slash command names, tags and measurement key names stay the same in every locale.

Message catalogs and LLM prompts live outside Python code in `src/comraide/shared/locales/<locale>/LC_MESSAGES/comraide.po`. The runtime discovers catalog directories that contain this file. Adding a future language therefore starts with a new gettext catalog and tests.

## Bot commands

- `/start`, `/help` - instructions, examples and a brief description of data processing.
- `/list <tag> <from> <to>` - up to 10 latest source records and the total number of matching messages. Both dates are inclusive. Example: `/list running 2026-10-01 2026-12-31`.
- `/stats <tag> <from> <to>` - count of events carrying the tag plus generic sums: for every top-level numeric measurement key, the total across matching events and the number of events containing that key. Example: `/stats running 2026-10-01 2026-12-31`.
- `/retry` - only as a reply to the requesting user's own message whose analysis failed.

## Manual MVP verification

1. Send `Ran 5 km`. Confirm that the reply contains `distance_km=5` or an equivalent measurement.
2. Edit that message to `Ran 6 km`. A new confirmation should arrive, and `/stats running <today> <today>` should show one record and a sum of 6 for the distance key.
3. Send `I made a workout. Squats 4 sets 80kg x 8. Bench-press 4 sets 60kg x 8` and verify the confirmation shows one parent line and two indented child lines.
4. Send `Lunch, 540 kcal` and `Ate an apple`. `/stats food <today> <today>` should show 540 as the `calories_kcal` sum with data available for 1 of 2 records.
5. Break analysis temporarily with an unavailable endpoint or reproduce a model error on a staging deployment, then send `/retry` as a reply to the unanalyzed message.
6. Send the question `How much did I run in November?` and verify that it is stored in the archive but does not change `/stats`.
7. Restart the bot container while the model is delayed: the pending record should be picked up after startup.
8. If several users are allowed, send distinct activity notes from two accounts and verify that each account's `/list` and `/stats` show only its own records.

## Running locally without Docker Compose

You need a configured `.env` whose `DATABASE_URL` points to your local PostgreSQL, plus `make setup` once. Settings load `.env` automatically. Apply migrations first (`make migrate`) and create an admin once (`uv run python -m comraide.interfaces.cli.create_admin you@example.com`).

The simplest option is one command for everything:

```sh
make dev
```

It applies migrations, then runs the bot, the web API and the Vite dev server in parallel. Open `http://localhost:5173` in the browser. `Ctrl+C` stops all three processes. This is the recommended setup for local development and manual testing.

To run the processes individually instead, use three terminals:

| Command | Purpose |
|---|---|
| `make bot` | long-polling bot process |
| `make web` | web API on `http://127.0.0.1:8000` |
| `make dev-frontend` | Vite dev server on `http://localhost:5173` with API proxy to port 8000 |

For production-like static serving without Vite, build once (`cd frontend && npm run build`) and run the web process with `WEB_STATIC_DIR=frontend/dist uv run python -m comraide.interfaces.web`; everything is then served directly on `http://127.0.0.1:8000`. The variable is needed locally because the packaged static directory only exists inside the container image.

With `WEB_SESSION_SECRET` unset, every web process restart invalidates all admin sessions.

## Development and quality checks

You need Python 3.15, uv, PostgreSQL 18 and Node.js 24 for frontend work. Local integration tests use the separate `comraide_test` database on `localhost` by default; override it with `JOURNAL_TEST_DATABASE_URL`. The database name must contain `test`, otherwise the test setup refuses to run.

| Command | Purpose |
|---|---|
| `make setup` | install Python dependencies from committed `uv.lock` without updating versions |
| `make migrate` | apply migrations to `DATABASE_URL` from the environment or `.env` |
| `make test` | run deterministic unit and PostgreSQL integration tests |
| `make check` | Ruff lint, strict mypy, tests with branch coverage at least 80% and `alembic check` on a disposable database |
| `make security` | pip-audit against dependencies exported from the lockfile plus Gitleaks |
| `make eval` | explicit opt-in synthetic evaluation through the live configured model |
| `docker compose up --build` | start the DB, wait for readiness, migrate once, start bot and web |
| `cd frontend && npm run dev` | Vite dev server with API proxy to `localhost:8000` |
| `cd frontend && npm run typecheck` | TypeScript strict typecheck |
| `cd frontend && npm test` | vitest component tests |
| `cd frontend && npm run build` | production static build into `frontend/dist` |

For local backend work on the web API, run `uv run python -m comraide.interfaces.web` (defaults to `127.0.0.1:8000`) with the frontend dev server in another terminal.

`make eval` may make paid requests to the selected endpoint and does not run in CI. Normal tests use fake Telegram/model transports; development and CI do not need real keys.

Lint exceptions are limited: `S101` is allowed only in `tests/**`, where `assert` is the standard pytest mechanism.
Project-controlled documentation, examples, comments, prompts and user-facing copy are English-only, except that supported-language gettext catalogs and narrowly scoped locale tests or parsing tables may contain the language they define or verify.

## Backup and restore

The operator controls backup scheduling and retention. Example logical backup from the running Compose deployment:

```sh
mkdir -p backups
docker compose exec -T db pg_dump -U comraide --clean --if-exists comraide > backups/comraide.sql
```

Restore first into a separate database, for example `comraide_restore`, not over the working database:

```sh
docker compose exec -T db createdb -U comraide comraide_restore
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U comraide -d comraide_restore < backups/comraide.sql
```

After verifying the restored copy, the operator decides whether to switch. These commands do not delete the working database.

## Development logging

Set `LOG_LEVEL=DEBUG` in `.env` during development. The backend then writes color-coded entries to the terminal:

| Category | Color | Content |
|---|---|---|
| `telegram-in` | cyan | every accepted inbound message, text truncated to 100 characters |
| `llm` | magenta | model name, locale, reference datetime and truncated input text for each extraction request, plus the event count of each validated response |
| `telegram-out` | green | every answer sent to Telegram, truncated to 100 characters |
| `sql` | blue for SELECTs, bright red for data-changing statements, gray for transaction control | every SQL statement on one line with parameter values truncated to 100 characters each |

Newlines in logged content are collapsed to single spaces. Colors are enabled automatically on a terminal, can be forced with `FORCE_COLOR=1` (useful inside `docker compose up`) and disabled with `NO_COLOR=1`. At `INFO` and above none of these entries appear; production installations must keep the default level.

## Privacy and data flows

- Telegram receives messages and replies as part of normal Telegram Bot API operation.
- The configured model endpoint receives the locale-selected system instruction, synthetic examples, the current message text, the original local reference datetime, the IANA timezone and the user's recent tag names. Telegram identifiers, neighboring messages, SQL and database credentials are not included in the request.
- When the optional `tls` profile is enabled, Let's Encrypt receives the configured admin DNS name and contact email as part of ACME certificate issuance and renewal. Telegram bot traffic remains outbound long polling.
- This installation's PostgreSQL database stores Telegram user IDs, raw interface language codes when Telegram provides them, the full source text of inbound messages and successful replies, status, and per-event tags, event dates and JSONB measurements.
- At the default `INFO` log level, logs never contain message text, prompts, model responses, SQL statements, secrets or token-bearing URLs. One deliberate exception: operational faults such as database failures are logged with a full traceback so they can be diagnosed, and database error messages may embed failed-statement context - treat ERROR-level output as sensitive and never share raw logs. Transient network and send failures log only a concise one-line warning. Third-party HTTP and SQL loggers are pinned to non-verbose levels.
- `LOG_LEVEL=DEBUG` is a development mode: it emits color-coded entries for received messages, LLM requests, sent answers and all SQL statements including parameter values. Content is single-lined and truncated to 100 characters, but it is still journal content - never enable DEBUG on a production installation or share DEBUG logs.
- There is no telemetry, web panel or unrequested outbound integration. This README makes no encryption claims.

## Reply delivery and failures

Analysis is committed to PostgreSQL before the confirmation is sent. Telegram send and database commit are separate operations. If the process crashes in the small window between commit and send, the event is preserved but the user confirmation and its transcript may be missing. Exactly-once reply delivery is neither automatic nor claimed. A send failure does not roll back an already saved event; repeated Telegram update delivery does not create a second row or restart analysis after successful processing.

If PostgreSQL is unavailable, the bot does not confirm the record and does not advance the polling offset for the unprocessed update. Pending rows are picked up at startup. Text whose model analysis failed is excluded from statistics until a successful `/retry` or edit.

## MVP limitations

Old chats, media and voice messages are not imported; deletion in Telegram is not synchronized. There are no charts, recommendations, arbitrary analytical questions, relationships between messages or duration calculation from a `started`/`finished` pair. Sums are mechanical per-key totals in whatever units the original text used; mixing units in one key name is avoided by the unit-suffixed key convention, but summing `distance_km` and `distance_mi` as separate keys is the operator's responsibility to interpret.
