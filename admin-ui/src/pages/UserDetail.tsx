import { useEffect, useRef, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { api } from '../api';
import type { EventEntry, MessagePage, TelegramUser, UserFact, UserReminder } from '../api';

function EventView({ event }: { event: EventEntry }) {
  const entries = Object.entries(event.data);
  return (
    <div
      className={`mt-2 rounded border border-slate-700/60 bg-slate-900/60 px-3 py-2 text-xs ${
        event.parent_id !== null ? 'ml-5 border-l-2 border-l-sky-700' : ''
      }`}
    >
      <div className="flex flex-wrap items-center gap-2">
        {event.tags.map((tag) => (
          <span
            key={tag}
            className="rounded bg-sky-900/60 px-1.5 py-0.5 text-sky-200"
          >
            {tag}
          </span>
        ))}
        <span className="text-slate-500">{event.event_date}</span>
        {event.ongoing && (
          <span className="rounded bg-emerald-900/60 px-1.5 py-0.5 text-emerald-200">
            ongoing since {new Date(event.started_at ?? '').toLocaleTimeString()}
          </span>
        )}
        {!event.ongoing && event.started_at !== null && (
          <span className="text-slate-500">
            {new Date(event.started_at).toLocaleTimeString()}
            {' → '}
            {event.finished_at !== null
              ? new Date(event.finished_at).toLocaleTimeString()
              : 'auto-finished'}
          </span>
        )}
      </div>
      {entries.length > 0 && (
        <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
          {entries.map(([key, value]) => (
            <div key={key} className="contents">
              <dt className="text-slate-500">{key}</dt>
              <dd className="text-slate-300">
                {typeof value === 'object' ? JSON.stringify(value) : String(value)}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

function CollapsibleBody({ body }: { body: string }) {
  const [expanded, setExpanded] = useState(false);
  const [overflowing, setOverflowing] = useState(false);
  const paragraphRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    const element = paragraphRef.current;
    if (element !== null && !expanded) {
      // scrollHeight measures the full content even while clamped.
      setOverflowing(element.scrollHeight > element.clientHeight + 1);
    }
  }, [body, expanded]);

  return (
    <div>
      <p
        ref={paragraphRef}
        className={`mt-1 whitespace-pre-wrap text-sm text-slate-100 ${
          expanded ? '' : 'line-clamp-5'
        }`}
      >
        {body}
      </p>
      {(overflowing || expanded) && (
        <button
          onClick={() => setExpanded((current) => !current)}
          aria-expanded={expanded}
          className="mt-1 text-xs text-sky-400 hover:text-sky-300"
        >
          {expanded ? 'Show less' : 'Show more'}
        </button>
      )}
    </div>
  );
}

function MessageItem({
  message,
}: {
  message: MessagePage['items'][number];
}) {
  const [eventsVisible, setEventsVisible] = useState(false);
  return (
    <li
      className={`rounded border px-4 py-3 ${
        message.direction === 'inbound'
          ? 'border-slate-800 bg-slate-900'
          : 'border-slate-800/50 bg-slate-900/40 ml-8'
      }`}
    >
      <div className="flex items-baseline justify-between gap-3">
        <span
          className={`text-xs font-medium uppercase tracking-wide ${
            message.direction === 'inbound' ? 'text-sky-400' : 'text-slate-500'
          }`}
        >
          {message.direction === 'inbound' ? 'user' : 'bot'}
        </span>
        <span className="text-xs text-slate-500">
          {new Date(message.sent_at).toLocaleString()}
          <span className="ml-2 rounded bg-slate-800 px-1.5 py-0.5">{message.status}</span>
        </span>
      </div>
      <CollapsibleBody body={message.body} />
      {message.events.length > 0 && (
        <div className="mt-2">
          <button
            onClick={() => setEventsVisible((current) => !current)}
            aria-expanded={eventsVisible}
            className="rounded bg-slate-800 px-2 py-1 text-xs text-slate-300 hover:bg-slate-700"
          >
            {eventsVisible
              ? 'Hide events'
              : `Show events (${message.events.length})`}
          </button>
          {eventsVisible &&
            message.events.map((event) => <EventView key={event.id} event={event} />)}
        </div>
      )}
    </li>
  );
}

function IdentityPanel({ user }: { user: TelegramUser | null }) {
  const name =
    user !== null
      ? [user.first_name, user.last_name].filter((part) => part !== null).join(' ')
      : '';
  return (
    <section
      aria-label="identity"
      className="rounded border border-slate-800 bg-slate-900 px-4 py-3"
    >
      <h2 className="text-sm font-semibold text-slate-200">Identity</h2>
      {user === null ? (
        <p className="mt-2 text-sm text-slate-500">Loading…</p>
      ) : (
        <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
          <dt className="text-slate-500">Name</dt>
          <dd className="text-slate-100">{name !== '' ? name : '—'}</dd>
          <dt className="text-slate-500">Username</dt>
          <dd className="text-slate-100">
            {user.username !== null ? `@${user.username}` : '—'}
          </dd>
        </dl>
      )}
    </section>
  );
}

function RemindersPanel({ reminders }: { reminders: UserReminder[] | null }) {
  return (
    <section
      aria-label="reminders"
      className="rounded border border-slate-800 bg-slate-900 px-4 py-3"
    >
      <h2 className="text-sm font-semibold text-slate-200">Active reminders</h2>
      {reminders === null ? (
        <p className="mt-2 text-sm text-slate-500">Loading…</p>
      ) : reminders.length === 0 ? (
        <p className="mt-2 text-sm text-slate-500">No active reminders.</p>
      ) : (
        <ul className="mt-2 space-y-2">
          {reminders.map((reminder) => (
            <li
              key={reminder.id}
              className="rounded bg-slate-950/60 px-3 py-2 border border-slate-800/60"
            >
              <div className="flex items-baseline justify-between gap-2">
                <span className="text-xs text-slate-500">
                  {new Date(reminder.next_fire_at).toLocaleString()}
                </span>
                {reminder.cron !== null ? (
                  <span
                    className="rounded bg-amber-900/60 px-1.5 py-0.5 text-xs text-amber-200"
                    title={`cron: ${reminder.cron}`}
                  >
                    repeats · {reminder.cron}
                  </span>
                ) : (
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-xs text-slate-400">
                    once
                  </span>
                )}
              </div>
              <p className="mt-0.5 text-sm text-slate-100">{reminder.body}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function MemoryPanel({ facts }: { facts: UserFact[] | null }) {
  return (
    <section
      aria-label="memory"
      className="rounded border border-slate-800 bg-slate-900 px-4 py-3"
    >
      <h2 className="text-sm font-semibold text-slate-200">Memory</h2>
      {facts === null ? (
        <p className="mt-2 text-sm text-slate-500">Loading…</p>
      ) : facts.length === 0 ? (
        <p className="mt-2 text-sm text-slate-500">No memory facts yet.</p>
      ) : (
        <dl className="mt-2 space-y-2">
          {facts.map((fact) => (
            <div
              key={fact.name}
              className="rounded bg-slate-950/60 px-3 py-2 border border-slate-800/60"
            >
              <div className="flex items-baseline justify-between gap-2">
                <dt className="text-xs font-medium uppercase tracking-wide text-sky-400">
                  {fact.name}
                </dt>
                <span className="text-xs text-slate-500">
                  {new Date(fact.updated_at).toLocaleDateString()}
                </span>
              </div>
              <dd className="mt-0.5 text-sm text-slate-100">{fact.value}</dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}

export function UserDetailPage() {
  const params = useParams<{ userId: string }>();
  const userId = Number(params.userId);
  const [searchParams, setSearchParams] = useSearchParams();
  const page = Math.max(1, Number(searchParams.get('page') ?? '1') || 1);
  const [data, setData] = useState<MessagePage | null>(null);
  const [facts, setFacts] = useState<UserFact[] | null>(null);
  const [reminders, setReminders] = useState<UserReminder[] | null>(null);
  const [user, setUser] = useState<TelegramUser | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [prevUserId, setPrevUserId] = useState(userId);
  if (prevUserId !== userId) {
    setPrevUserId(userId);
    setFacts(null);
    setReminders(null);
    setUser(null);
    setError(null);
  }
  const pageKey = `${userId}/${page}`;
  const [prevPageKey, setPrevPageKey] = useState(pageKey);
  if (prevPageKey !== pageKey) {
    setPrevPageKey(pageKey);
    setData(null);
  }

  useEffect(() => {
    api.listUserFacts(userId).then(setFacts, () => setFacts([]));
    api.listUserReminders(userId).then(setReminders, () => setReminders([]));
    api.getTelegramUser(userId).then(setUser, () => setError('failed to load user'));
  }, [userId]);

  useEffect(() => {
    api.listUserMessages(userId, page).then(setData, () => setError('failed to load messages'));
  }, [userId, page]);

  const goToPage = (target: number) => {
    setSearchParams({ page: String(target) });
  };

  if (error !== null) {
    return (
      <p role="alert" className="text-sm text-red-400">
        {error}
      </p>
    );
  }
  if (data === null) {
    return <p className="text-slate-400">Loading…</p>;
  }
  return (
    <div>
      <div className="mb-4 flex items-baseline justify-between">
        <h1 className="text-lg font-semibold">
          User {userId}
          <span className="ml-3 text-sm font-normal text-slate-400">
            {data.total} messages
          </span>
        </h1>
        <Link to="/users" className="text-sm text-sky-400 hover:text-sky-300">
          ← all users
        </Link>
      </div>
      <div className="flex flex-col gap-6 lg:flex-row">
        <div className="lg:w-1/2 lg:shrink-0 space-y-6">
          <IdentityPanel user={user} />
          <MemoryPanel facts={facts} />
          <RemindersPanel reminders={reminders} />
        </div>
        <div className="lg:w-1/2">
          {data.items.length === 0 ? (
            <p className="text-slate-400">No messages.</p>
          ) : (
            <ol className="space-y-3">
              {data.items.map((message) => (
                <MessageItem
                  key={`${message.direction}-${message.telegram_message_id}`}
                  message={message}
                />
              ))}
            </ol>
          )}
          {data.pages > 1 && (
            <nav
              className="mt-6 flex items-center justify-center gap-4"
              aria-label="pagination"
            >
              {/* Page numbering runs backwards through history: page 1 is the
                  newest slice, the last page the oldest. */}
              <button
                onClick={() => goToPage(1)}
                disabled={page <= 1}
                className="rounded bg-slate-800 px-3 py-1.5 text-sm text-slate-200 hover:bg-slate-700 disabled:opacity-40"
              >
                « First
              </button>
              <button
                onClick={() => goToPage(page - 1)}
                disabled={page <= 1}
                className="rounded bg-slate-800 px-3 py-1.5 text-sm text-slate-200 hover:bg-slate-700 disabled:opacity-40"
              >
                ← Newer
              </button>
              <span className="text-sm text-slate-400">
                page {data.page} of {data.pages}
              </span>
              <button
                onClick={() => goToPage(page + 1)}
                disabled={page >= data.pages}
                className="rounded bg-slate-800 px-3 py-1.5 text-sm text-slate-200 hover:bg-slate-700 disabled:opacity-40"
              >
                Older →
              </button>
              <button
                onClick={() => goToPage(data.pages)}
                disabled={page >= data.pages}
                className="rounded bg-slate-800 px-3 py-1.5 text-sm text-slate-200 hover:bg-slate-700 disabled:opacity-40"
              >
                Last »
              </button>
            </nav>
          )}
        </div>
      </div>
    </div>
  );
}
