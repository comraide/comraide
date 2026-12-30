# Comraide

**[comraide.org](https://comraide.org/) · [Try the demo bot @comraidebot](https://t.me/comraidebot)**

Comraide is a personal journal that lives in your Telegram chat. You write short messages about your life — a workout, a meal, a trip, how you feel — and the bot understands what you wrote, files it away and confirms what it saved. Later you can ask it for lists and totals: how far you ran in November, how many workouts you did this month, what you spent on lunch. A companion web interface lets you read your whole journal in the browser, signed in with your Telegram account.

There is nothing to set up about *what* you track. The bot has no fixed categories: if you start writing about reading time or water consumption, it invents a new category on the spot and keeps track from then on. It remembers stable facts about you — where you live, your weight, your occupation — so every new message is interpreted in context. It also understands ongoing activities: write `started a workout` and your follow-up messages attach to that workout until you tap the finish button.

Comraide is self-hosted. Everything runs on your own server and your journal lives in your own database — not with us, and not with any company you did not choose. The only external service that ever reads your message text is the AI model provider you pick yourself.

## Installation

### What you need

- **A small server (VPS)** — an always-on Linux machine rented from any hosting provider; the cheapest tier is enough. It needs Docker with the Compose plugin, which is included in current Docker installations (see the [Docker installation guide](https://docs.docker.com/engine/install/)).
- **Two domain names** pointing at the server, for example `comraide.yourdomain.com` for the admin interface and `app.yourdomain.com` for the user interface. Both get automatic HTTPS. Ports 80 and 443 of the server must be reachable from the internet.
- **A Telegram bot token** — free and takes a minute: in Telegram, message [@BotFather](https://t.me/BotFather), send `/newbot`, follow the steps and copy the token it gives you.
- **An AI endpoint** — an OpenAI API key, or any OpenAI-compatible service, including self-hosted local models. The bot sends your message texts there for analysis, so choose one you trust.

### Install

Log into your server and run:

```sh
mkdir comraide && cd comraide
curl -fsSL https://comraide.org/deploy.sh | bash
```

The installer asks you a few questions — the bot token, your timezone, the AI endpoint details, the two domain names, and whether it should run the database for you (answer yes unless you already have a PostgreSQL database). Then it downloads everything, obtains HTTPS certificates automatically and starts the application.

The user interface signs users in with their Telegram account through OpenID Connect. This needs one manual step in the [@BotFather](https://t.me/BotFather) mini app: select your bot, open **Login Widget** and use **Switch to OpenID Connect Login** if it is not done yet — BotFather then shows the client id and client secret and lets you register Allowed URLs. Register the user-interface origin and its callback — `https://your-user-domain` and `https://your-user-domain/api/auth/telegram/callback`. The installer asks you for the client secret (which is different from the bot token); the final deployment report reminds you of the exact URLs to register.

When it finishes, create your admin account for the web interface:

```sh
docker compose exec web python -m comraide.cli.create_admin you@example.com
```

Now open `https://your-domain` in a browser to reach the admin interface, and open your bot in Telegram: send `/start`, then write `Started a workout`. The bot should confirm what it saved within a few seconds.

**To upgrade later**, run the same `curl` command again in the same directory and choose to keep your existing settings. The installer preserves your configuration and data, applies database updates and restarts the application with the new version.

## Features and architecture

### What the bot does

- Accepts text messages and edits in private Telegram chats. Editing a message re-analyzes it and replaces what was saved.
- Invents its own categories (tags) as needed and reuses yours: nothing to configure when you start tracking something new.
- Understands dates relative to when you wrote the message, in your timezone, and keeps measurements in your original units — `80 kg` stays kilograms, `5 miles` stays miles.
- Tracks ongoing activities: a workout or a trip stays "open", follow-up messages attach to it, and it finishes when you tap the button, write that it ended, or after 8 hours.
- Builds long-term memory: stable facts about you (`location`, `age`, `weight` or anything else) are stored with their last-updated time and given back to the AI as context.
- Reminders: write `Remind me in 7 days to pay for the phone` or `Remind me on the 21st of every month to check the gas` and the bot messages you when the time comes. Recurring reminders never fire more often than every 5 minutes; `/reminders` lists your active reminders and lets you cancel them.
- Answers in your language. English, Russian and Spanish are included; `/language` shows the choices.
- Commands: `/list` shows recent records for a category and date range, `/stats` shows counts and totals, `/reminders` manages active reminders, `/retry` re-queues a message whose analysis failed, `/help` explains usage.
- Supports several users on one installation, each seeing only their own data; access can be restricted to chosen Telegram user IDs.
- A user web interface (on the user domain) where you sign in with your Telegram account through OpenID Connect — no password — and use your entire journal as a messenger-style transcript, in your language: write new entries, edit or delete your messages (deletion also removes the system's answers and everything extracted from the message), and watch answers arrive live. Web messages are processed by exactly the same pipeline as Telegram ones and are never mirrored back to Telegram.
- A web admin interface (on the admin domain) lets the operator browse users and their full history with parsed events, manage admin accounts, and moderate users: blocking stops storing or processing anything a user writes on any channel, deletion removes the user with their entire journal irreversibly.

Honest limitations: only text is understood — photos, voice messages and files are ignored. There are no charts, no advice and no unit conversion. Deleting a message in Telegram does not delete the stored copy. Groups are not supported.

### Who sees your data

- Your journal is stored only in the database on your own server.
- Telegram transmits your messages — that is how the bot receives them.
- The AI endpoint you configured receives the current message text, your timezone, your recent category names and your stored long-term memory facts — never your other messages, your Telegram identity or your database credentials.
- Let's Encrypt sees your domain name and contact email when issuing the HTTPS certificate.
- There is no telemetry and no other outbound integration.

### How it is built

One Python application runs as three processes — the bot, which polls Telegram outward and needs no inbound access, the web admin interface and the user-facing web interface — backed by one PostgreSQL database. A Traefik reverse proxy provides automatic HTTPS for both web interfaces. The backend follows a domain-driven hexagonal architecture (see `AGENTS.md`); the AI conversation is a single strictly validated structured exchange, with no autonomous agent loop, no tools and no database access for the model. Docker images for servers are built and published by CI only after all quality checks pass, and the installer downloads the prebuilt image rather than building anything on your server.

![Database schema diagram](docs/database-schema.png)

The generated [database schema reference](docs/database-schema.md) lists every application table, column, constraint, index and relationship.

## Development

You need Python 3.15, uv, PostgreSQL 18 and Node.js 24. Regenerating the database schema documentation additionally requires the Graphviz `dot` executable (`graphviz` in Debian/Ubuntu and Homebrew packages). Clone the repository, then:

```sh
make setup
cp .env.dev.example .env.dev   # fill in every value; each one is documented in the file's comments
make dev
```

Configuration is split by environment: `.env.dev` configures everything that runs directly on your machine (the Makefile tooling picks it up automatically), while `.env` is the deployment file read by Docker Compose — copy `.env.example` to `.env` only when you want to run the containerized stack.

`make dev` applies migrations and runs the bot, both web APIs and both frontend dev servers in parallel; the admin interface is on `http://localhost:5173` and the user interface on `http://localhost:5174`. Tests use fake Telegram and AI transports, so development and CI never need real keys or paid requests.

| Command | Purpose |
|---|---|
| `make setup` | frozen dependency install from the committed lockfile |
| `make migrate` | apply database migrations to the configured database |
| `make schema-docs` | regenerate the database schema PNG and Markdown reference |
| `make test` | unit and PostgreSQL integration tests |
| `make check` | lint, strict types, import-boundary contracts, tests with coverage, migration drift check |
| `make security` | dependency and secret scanning |
| `make eval` | opt-in live-model evaluation (may make paid requests) |
| `docker compose up --build` | run the full stack locally with Docker (uses the deployment-style `.env`, not `.env.dev`) |
| `cd admin-ui && npm run dev` | admin frontend dev server only |
| `cd admin-ui && npm run typecheck` | admin TypeScript strict typecheck |
| `cd admin-ui && npm test` | admin frontend component tests |
| `cd user-ui && npm run typecheck` | user frontend typecheck |
| `cd user-ui && npm test` | user frontend component tests |

Local integration tests use the separate `comraide_test` database; override it with `COMRAIDE_TEST_DATABASE_URL`. The database name must contain `test`, otherwise the test setup refuses to run.

## Roadmap

comraide is moving towards being platform-agnostic and fully private:

- **Run anywhere.** Today a small Linux server is required; the goal is for the application to run on anything you own — a home server, a small board, eventually even locally on your phone — so the server requirement disappears entirely.
- **End-to-end encryption.** Your journal should be encrypted so that no one but you can read it — not even whoever runs the machine it lives on.
- **Privacy-respecting AI.** First-class support for model providers that do not track your data, and for local models, so your message text never has to leave your control at all.
- **Your own analytics.** The user-facing web interface already lets you read and write your journal in the browser; next it grows into analytics, and becomes the base of a mobile application with a configurable storage level — eventually fully local processing.
