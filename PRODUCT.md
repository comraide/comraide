# Personal Telegram journal

MVP specification - Python and PostgreSQL - multiple users per installation

## Purpose

Users can send the bot a few words during a workout, at lunch or after an important meeting. Months later each user can find their own messages by period and tag, see the original wording and get reproducible totals. Users never see each other's records. Forms or mandatory commands for note-taking are not required.

**The unit of accounting is a message.** Every message occupies one row in the transcript. Its current interpretation is a small tree of events in a separate `events` table: root events with at most one level of child events. Editing in Telegram replaces the whole interpretation of that message. Information from neighboring messages is not used.

## First version scope

- Private self-hosted open-source bot. English is the default interface; Russian and Spanish are additional interfaces. Telegram bot copy, confirmations, reports and LLM extraction instructions are stored in gettext `.po` catalogs outside Python code. The catalog layout must allow additional locales without changing command names or data key conventions.
- Persist all inbound text messages from accepted users in private chats after startup, including commands and questions, and all successfully sent text replies. Edits retain only the latest version. Importing old chats, media, speech recognition and deletion sync are postponed.
- Access is limited to private chats. `ALLOWED_USER_IDS` may contain a comma-separated list of numeric Telegram user IDs and is read when the bot process starts. If the variable is unset or empty, any Telegram user in a private chat may use the bot. If the list is set, messages from unlisted users are ignored before storage, inference or replies.
- The user's stored raw language code is filled only while empty: the Telegram `from_user.language_code` value writes it when present, and a NULL Telegram value never changes anything. Additionally the model detects the language of every processed message; a detected non-English language fills an empty stored value with its raw code, while detected English never fills because English is the fallback anyway. The `/language` command offers every discovered catalog locale through inline-keyboard buttons plus an automatic option; choosing a button writes the preference unconditionally, so a manual choice is never overwritten afterwards. Choosing automatic clears the preference back to empty so automatic sources fill it again. At response and prompt selection time a supported exact code selects its catalog and absent or unsupported codes fall back to English without rewriting the stored raw value. Extraction-flow replies (confirmations, no-event answers) use the detected language of the current message when a catalog exists for it, even if it differs from the stored locale; command responses, reports, failure messages and the LLM extraction prompt use the stored effective locale. Command names and the measurement key naming convention remain stable English technical identifiers in every locale.
- Every accepted Telegram user has one row in a `users` table keyed by numeric Telegram user ID. The row stores the raw language preference filled by automatic sources or set manually, but not names or usernames. Every inbound and outbound transcript row in `messages` belongs to exactly one user through a non-null foreign key. Reporting and retry behavior are isolated per user.
- An LLM analyzes every free-form inbound message and returns the detected language of the message text alongside the events and any stable long-term facts about the user. The extraction prompt is selected according to the user interface locale. Commands are handled by code. Bot replies are never sent back for classification.
- Long-term memory is a set of free-form facts about the user (`location`, `age`, `weight`, `occupation` or anything else the model extracts) stored in a `user_facts` table keyed by user and lowercase snake_case fact name. Every fact carries the timestamp when it was last stored, so consumers can reason about time-dependent values such as age. A newer message overwrites the same fact name because processing is sequential; facts are written inside the conditional completion transaction, so superseded interpretations never write memory. The full memory of the user is passed to the model as extraction input context.
- Some events are **ongoing**: continuous activities bounded in time, such as a workout or a trip. The model decides whether a message starts an ongoing activity (only when the activity clearly continues at the message moment, is expected to last, and could plausibly accumulate follow-up entries). An ongoing event carries its start wall-clock datetime and a short finish-button label chosen by the model. While an ongoing event is open, further messages are passed to the model with the ongoing event as context; the model decides whether new events continue that activity (stored as its children) or are independent. The event finishes when the user presses the finish button on the confirmation reply, when a later message clearly ends the activity, or automatically after 8 hours since its start. A new ongoing activity closes the previous one at the new one's start. Events that are clearly in the past, momentary, or not expected to have follow-ups are never marked ongoing.
- A web admin interface runs as a second process sharing the image and database. It is a FastAPI backend serving a Vite/React single-page application as static files, bound to localhost only by default. Authentication uses email+password admin accounts with argon2id hashes and signed session cookies. The first account is created with the CLI command `python -m journal_bot.create_admin`. Admin pages manage admin accounts, list Telegram users and show any user's full transcript with parsed events in historical order, paginated 20 messages per page; long message bodies collapse to a clamped preview and parsed events collapse behind per-message toggle buttons. Ongoing events show an ongoing badge with their start time; finished events show start-to-finish times. The detail screen is split into two adaptive flex halves: the user's memory facts with their last-stored dates on the left and the message log on the right. The interface is operator-only; a future user-facing analytics part may reuse the API surface behind Telegram mini-app authentication, which is a separate future mechanism.
- Logs at the default INFO level never contain message text, prompts, model responses, SQL statements or secrets. `LOG_LEVEL=DEBUG` is a development-only mode that additionally writes color-coded terminal entries for received messages, LLM extraction requests and validated response summaries, sent answers and all SQL statements with parameter values. Logged content is single-lined and truncated to 100 characters. DEBUG is not a production setting.
- For every event tree show a short localized confirmation: the first root event on the `Saved`/`Updated` line, further roots on following lines and children as indented lines with their tags and measurements. Corrections use standard Telegram message editing.

## Events, tags and hierarchy

Every interpreted event is one row in the `events` table: a surrogate ID, the composite reference to its message, an optional `parent_id` for one level of hierarchy, a non-empty set of tags, a non-null event date and a free-form JSONB data object. Events belong to exactly one message; deleting or re-interpreting the message replaces the whole tree atomically.

**Tags are open-ended.** There is no fixed list of event types. The model assigns 1-5 lowercase tags to every event (parent and child events carry their own tags). The prompt passes the distinct tags the user already used in the last 3 months so the model reuses them instead of inventing near-duplicates. The tag `journal` is used for random unclassified facts, plans, thoughts, negations and fragments. When the user clearly starts tracking a new domain (reading time, water consumption, mood or anything else) the model invents one short new tag and reuses it consistently.

**Hierarchy is exactly two levels.** A message like `I made a workout. Squats 4 sets 80kg x 8. Bench-press 4 sets 60kg x 8` produces one root event tagged `workout` and two child events with the exercise data, each referencing the parent. Children never have children of their own. At most 5 root events and 20 children per parent are accepted; larger output is rejected as invalid.

**Dates and measurements are resolved by the model, not by code.** There is no deterministic date or unit parsing in the application. The prompt passes the message reference datetime (the original send time in the configured IANA zone, even after a later edit) and the timezone. The model resolves relative words and partial dates against that moment and writes ISO dates. Measurements keep the user's original units; the model never converts between units and encodes the unit in snake_case key names (`weight_kg`, `distance_mi`, `duration_min`, `calories_kcal`). Counts and facts use plain unitless keys (`reps`, `pages`). Because units differ across keys, generic sums per key remain unit-consistent.

### Interpretation rules

1. Never invent weights, portions, calories, dates or names. An absent value differs from zero; explicit zero is preserved. Validation enforces shapes, sizes and types, not semantic categories: non-empty valid tag sets, bounded JSON depth/size, finite numbers, no unknown envelope keys.
2. An unrecognized life fact, plan or thought becomes a `journal` event. Questions and ordinary conversation without a note produce an empty event list; the message is stored without events and the bot suggests available commands. Model failure has a separate status.
3. Do not link messages. Bare `started` and `finished` remain notes; no duration is calculated across messages.
4. One message may produce several independent root events (at most 5) when the text clearly reports separate facts.

## Commands

- `/start` and `/help` - short instructions, examples, how to correct a record, what is stored and where text is sent.
- `/list <tag> <from> <to>` - up to 10 latest source records with dates and the total number of matching messages. Sort by event date, send time and message ID from newest to oldest. A message with several matching events appears once. Bound reply length.
- `/stats <tag> <from> <to>` - count of events carrying the tag (root and child events both count) plus generic sums: for every top-level numeric data key, the total across all matching events and the number of events containing that key. Keys are technical identifiers and are shown verbatim. If no events exist, answer `No records`.

Example request: `/stats running 2026-10-01 2026-12-31`. Both dates are inclusive. For an invalid tag format, invalid dates or a reversed range explain the error and show an example. Count only successfully analyzed events belonging to the requesting user. Commands, replies, failures and still-processing messages are excluded.

## Corrections and failures

Store inbound text before calling the model. When the text changes, immediately delete the message's events and mark analysis as pending; the old interpretation no longer participates in summaries. After validation, replace the whole event tree atomically in one transaction with the status change. If the record became a question, no events remain.

On model failure keep the text and send the localized equivalent of `Text saved, but analysis failed. Edit the message or retry analysis`. A `/retry` command sent as a reply to the requesting user's own unanalyzed message analyzes that row again. The target ID is needed only while handling the command. If the database is unavailable do not confirm the record. Repeated update delivery must not create duplicates.

## Acceptance

| ID | Verified behavior |
|---|---|
| A1 | With a non-empty allowlist, a message from an unlisted user or from a group is neither stored nor sent to the model. |
| A2 | After `Started a workout` there is one inbound row, one tagged event row and one separate outbound reply. After restart the record is available. |
| A3 | Editing `Ran 5 km` to `Ran 6 km` leaves one event with the new measurement. A late model result for the old text is ignored. |
| A4 | Editing an activity message into a food message removes it from activity statistics. The new event tree has no old keys. |
| A5 | A duplicate update or an unchanged edit does not start a new analysis. An older update does not roll back text. |
| A6 | Two messages with the same text and different IDs are counted separately. A mixed note remains one `journal` event and does not enter other tags' totals. |
| A7 | `/stats` for a tag sums every numeric key generically and reports per-key coverage. |
| A8 | The model input datetime is the original local send time even when the message is edited on the next day. |
| A9 | A timeout or invalid JSON does not lose text. After successful `/retry` the event is counted once. |
| A10 | A question, command and bot reply are available in the archive but absent from statistics. |
| A11 | After interruption between storage and analysis, startup picks up the pending record. |
| A12 | With an empty allowlist, two different users can store independent events. Each user has one `users` row, transcript rows reference the correct user and `/list`/`/stats` expose only the requesting user's records. |
| A13 | With a non-empty allowlist, listed users can use the bot independently while an unlisted user remains ignored. |
| A14 | Automatic language sources only fill an empty stored preference: the Telegram value never overwrites a non-empty one and NULL changes nothing. A detected non-English message language fills an empty preference; detected English does not. A `/language` button choice is never overwritten afterwards, automatic reset restores fill behavior, and an English message is still answered in English when a manual Russian locale is set. |
| A15 | A Russian free-form message is analyzed with the Russian extraction prompt, produces events whose measurements keep the original units and receives a Russian confirmation. |
| A16 | A workout message with several exercises produces one root event and one child event per exercise, each child referencing the parent and the same message; the confirmation shows the tree. The model receives the user's recent tags as suggestions. |
| A17 | The admin interface rejects unauthenticated API access, accepts the CLI-created admin's credentials, and lists admin accounts. The own account and the last admin account cannot be deleted. Repeated failed logins are throttled. |
| A18 | The users page lists every Telegram user with message counts. The user detail page shows inbound and outbound messages in historical ascending order, 20 per page, with parsed event tags, dates and data attached to their messages, collapsed behind toggle buttons with long bodies clamped to a short preview. |
| A19 | `/language` replies with an inline keyboard listing every discovered catalog locale plus an automatic option. Tapping a locale writes the preference, answers the callback in the chosen language and refreshes the keyboard message; tapping automatic clears the preference. |
| A20 | After `I just arrived in Mexico` the memory stores `location` = `Mexico` with a storage timestamp, and the next extraction receives the fact as input context. A newer message overwrites the value, a superseded edit interpretation never writes memory, and facts extracted from no-event messages are stored as well. |
| A21 | After `I just started a workout` the event is stored ongoing with a start time and finish label, and the confirmation reply carries a finish button. While it is open, `Squats 80kg 3x8` becomes its child event while an unrelated message does not. Pressing the button (or a message clearly ending the workout) records the finish time; after 8 hours the event counts as finished regardless. The finish button is only offered while the event is still open. |
| A22 | A message clearly reporting a past or momentary event (`I did 20 pushups an hour ago`, `I sneezed`) is never stored as ongoing. |


## Boundaries

There are no sessions, revision history beyond the current tree, graphs, RAG or background advice. The web interface is admin-only and read-write exclusively for admin accounts; it never exposes bot control, user impersonation or message editing. Public exposure of the admin interface is the operator's explicit choice; the default bind is localhost. The relational associations in the MVP are the foreign keys from messages to users, from events to their message and parent, and from memory facts to their user. A future interface language can be added through a gettext catalog and tests. The operator chooses the model and manages backups. Deleting a message from Telegram does not delete the local copy. Sums across keys with different units are the user's responsibility: the bot never converts units.
