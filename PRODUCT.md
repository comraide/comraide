# Personal Telegram journal

MVP specification - Python and PostgreSQL - multiple users per installation

## Purpose

Users can send the bot a few words during a workout, at lunch or after an important meeting. Months later each user can find their own messages by period and type, see the original wording and get reproducible totals. Users never see each other's records. Forms or mandatory commands for note-taking are not required.

**The unit of accounting is a message.** Every message occupies one row. One type and one JSONB object are attached to the current user text. Editing in Telegram replaces the interpretation of that row. Information from neighboring messages is not used.

## First version scope

- Private self-hosted open-source bot. English interface. English free-form examples and deterministic parsing.
- Persist all inbound text messages from accepted users in private chats after startup, including commands and questions, and all successfully sent text replies. Edits retain only the latest version. Importing old chats, media, speech recognition and deletion sync are postponed.
- Access is limited to private chats. `ALLOWED_USER_IDS` may contain a comma-separated list of numeric Telegram user IDs and is read when the bot process starts. If the variable is unset or empty, any Telegram user in a private chat may use the bot. If the list is set, messages from unlisted users are ignored before storage, inference or replies.
- Every accepted Telegram user has one row in a `users` table keyed by numeric Telegram user ID; names and usernames are not stored. Every inbound and outbound transcript row in `messages` belongs to exactly one user through a non-null foreign key. Reporting and retry behavior are isolated per user.
- An LLM analyzes every free-form inbound message. Commands are handled by code. Bot replies are never sent back for classification.
- For every event show a short confirmation with recognized facts, for example `Saved: run | 5 km | 27 min`. Corrections use standard Telegram message editing. After an edit the bot may send a new confirmation beginning with `Updated`.
- For initial analytics filtering by type and dates, record counts and a few verifiable sums are sufficient. Finance, arbitrary analytical questions, charts and recommendations remain future work.

## Vocabulary and examples

Types and keys are stable, values use metric units. The table shows JSONB examples. Unknown optional fields are omitted. Text is always stored unchanged and separately.

| Message | event_type | data |
|---|---|---|
| Started a workout | workout | `{"phase":"start"}` |
| Bench press 60x12, 70x10 kg | workout | `{"exercise":"bench press","sets":[{"weight_kg":60,"reps":12},{"weight_kg":70,"reps":10}]}` |
| Finished workout | workout | `{"phase":"end"}` |
| Started a walk | activity | `{"kind":"walking","phase":"start"}` |
| Yesterday I ran 5 km for 27 minutes | activity | `{"kind":"running","distance_m":5000,"duration_s":1620}` |
| I ate two eggs and 150 g of rice | food | `{"items":[{"name":"egg","count":2},{"name":"rice","weight_g":150}]}` |
| Lunch, 540 kcal | food | `{"calories_kcal":540}` |
| I held a meeting in Spanish for the first time | journal | `{"tags":["Spanish"]}` |
| Walked 3 km and ate an apple | journal | `{"details":["walked 3 km","ate an apple"]}` |
| Two more sets of eight | journal | `{}` |
| How much did I run in November? | NULL | `{}` |

### Interpretation rules

1. For several details of one type use arrays inside the JSON. For several independent types choose `journal` and preserve details. Do not split one phrase into several rows. Such records do not participate in totals for other types.
2. Do not link messages. Bare `started` and `finished` remain notes. Do not calculate duration from separate messages. `workout` and `activity` may use `start` and `end` phases. The phase may be omitted for a one-shot report.
3. Do not invent weights, portions, calories, dates or exercise names. In the first version totals include only explicitly stated values and exact unit conversions. An absent value differs from zero.
4. An unrecognized life fact, plan or thought remains a note. `I want to run 5 km tomorrow` and `I did not run today` must not increase distance totals. Questions and ordinary conversation without a note are stored without a type. The bot suggests available commands. Model failure has a separate status.
5. The event date `event_date` defaults to the local send date. The words `yesterday` and `today` are calculated relative to the original send time in the configured IANA zone even after an edit on the next day. An explicitly stated date takes priority. Preserve the original zone for later edits. Do not substitute the send time for the event date.

## Commands

- `/start` and `/help` - short instructions, examples, how to correct a record, what is stored and where text is sent.
- `/list <type> <from> <to>` - up to 10 latest source records with dates and the total number of matches. Sort by event date, send time and message ID from newest to oldest. Bound reply length.
- `/stats <type> <from> <to>` - record count. For `activity` additionally total distance and duration, for `food` total explicitly stated kcal. For every metric show the number of records containing a value. If no values exist, write `no data`. For `workout` show the record count and separately the number of start markers. Do not call the number of messages the number of workouts.

Example request: `/stats activity 2026-10-01 2026-12-31`. Both dates are inclusive. For an unknown type, invalid format or reversed range explain the error and show an example. For an empty selection return `No records`. Count only successfully analyzed events belonging to the requesting user. Commands, replies, failures and still-processing messages are excluded.

## Corrections and failures

Store inbound text before calling the model. When the text changes, immediately exclude the old result from summaries. Store the new text in the same row and mark analysis as pending. After validation replace the type, date and the whole JSON object together. If the record became a question, clear the previous data.

On model failure keep the text and reply `Text saved, but analysis failed. Edit the message or retry analysis`. A `/retry` command sent as a reply to the requesting user's own unanalyzed message analyzes that row again. The target ID is needed only while handling the command. If the database is unavailable do not confirm the record. Repeated update delivery must not create duplicates.

## Acceptance

| ID | Verified behavior |
|---|---|
| A1 | With a non-empty allowlist, a message from an unlisted user or from a group is neither stored nor sent to the model. |
| A2 | After `Started a workout` there is one inbound row and one separate outbound reply. After restart the record is available. |
| A3 | Editing `Ran 5 km` to `Ran 6 km` leaves one activity of 6000 m. A late model result for 5 km is ignored. |
| A4 | Editing an activity to `Ate an apple` removes it from activity statistics. The food JSON has no old keys. |
| A5 | A duplicate update or an unchanged edit does not start a new analysis. An older update does not roll back text. |
| A6 | Two messages with the same text and different IDs are counted separately. A mixed note remains one record. |
| A7 | For `Lunch, 540 kcal` and `Ate an apple` the total is 540 kcal, with data available for 1 of 2 records. |
| A8 | `Yesterday` in a message sent on January 1 means December 31 of the previous year. Editing it on January 2 preserves that anchor. |
| A9 | A timeout or invalid JSON does not lose text. After successful `/retry` the event is counted once. |
| A10 | A question, command and bot reply are available in the archive but absent from statistics. A one-day range works. |
| A11 | After interruption between storage and analysis, startup picks up the pending record. |
| A12 | With an empty allowlist, two different users can store independent events. Each user has one `users` row, transcript rows reference the correct user and `/list`/`/stats` expose only the requesting user's records. |
| A13 | With a non-empty allowlist, listed users can use the bot independently while an unlisted user remains ignored. |

## Boundaries

There are no event tables, sessions, grouping, revision history, graphs, RAG, plugins, web interface or background advice. The only relational association in the MVP is the required foreign key from transcript messages to their user. A future `finance` type can be added through a schema, examples and tests. In the MVP a phrase about an expense remains a note. The operator chooses the model and manages backups. Deleting a message from Telegram does not delete the local copy.
