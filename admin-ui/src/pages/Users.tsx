import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api';
import type { TelegramUser } from '../api';

function displayName(user: TelegramUser): string {
  return [user.first_name, user.last_name].filter((part) => part !== null).join(' ');
}

function formatInstant(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function UsersPage() {
  const [users, setUsers] = useState<TelegramUser[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmingDeleteId, setConfirmingDeleteId] = useState<number | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const reload = useCallback(() => api.listTelegramUsers().then(setUsers), []);

  useEffect(() => {
    reload().catch(() => setError('failed to load users'));
  }, [reload]);

  const run = async (userId: number, action: () => Promise<void>) => {
    setBusyId(userId);
    setError(null);
    try {
      await action();
      await reload();
    } catch {
      setError('the action failed');
    } finally {
      setBusyId(null);
      setConfirmingDeleteId(null);
    }
  };

  if (error !== null && users === null) {
    return (
      <p role="alert" className="text-sm text-red-400">
        {error}
      </p>
    );
  }
  if (users === null) {
    return <p className="text-slate-400">Loading…</p>;
  }
  if (users.length === 0) {
    return <p className="text-slate-400">No telegram users yet.</p>;
  }
  return (
    <div>
      <h1 className="mb-4 text-lg font-semibold">Telegram users</h1>
      {error !== null && (
        <p role="alert" className="mb-2 text-sm text-red-400">
          {error}
        </p>
      )}
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-slate-800 text-slate-400">
            <th className="py-2 pr-4 font-medium">User ID</th>
            <th className="py-2 pr-4 font-medium">Name</th>
            <th className="py-2 pr-4 font-medium">Username</th>
            <th className="py-2 pr-4 font-medium">Language</th>
            <th className="py-2 pr-4 font-medium">Messages</th>
            <th className="py-2 font-medium">Actions</th>
          </tr>
        </thead>
        <tbody>
          {users.map((user) => {
            const blocked = user.blocked_at !== null;
            const busy = busyId === user.telegram_user_id;
            return (
              <tr key={user.telegram_user_id} className="border-b border-slate-800/60">
                <td className="py-2 pr-4">
                  <Link
                    to={`/users/${user.telegram_user_id}`}
                    className="text-sky-400 hover:text-sky-300"
                  >
                    {user.telegram_user_id}
                  </Link>
                </td>
                <td className="py-2 pr-4 text-slate-300">
                  {displayName(user) || '—'}
                  {blocked && user.blocked_at !== null && (
                    <span
                      className="ml-2 rounded bg-red-900/60 px-1.5 py-0.5 text-[10px] text-red-200"
                      title={`blocked since ${formatInstant(user.blocked_at)}`}
                    >
                      blocked
                    </span>
                  )}
                </td>
                <td className="py-2 pr-4 text-slate-400">
                  {user.username !== null ? `@${user.username}` : '—'}
                </td>
                <td className="py-2 pr-4 text-slate-400">{user.language_code ?? '—'}</td>
                <td className="py-2 pr-4 text-slate-400">{user.message_count}</td>
                <td className="py-2">
                  {confirmingDeleteId === user.telegram_user_id ? (
                    <span className="flex items-center gap-2 text-xs">
                      <span className="text-slate-300">Delete everything?</span>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          void run(user.telegram_user_id, () =>
                            api.deleteTelegramUser(user.telegram_user_id),
                          )
                        }
                        className="rounded bg-red-800/80 px-2 py-0.5 text-slate-100 hover:bg-red-700 disabled:opacity-50"
                      >
                        Yes, delete
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => setConfirmingDeleteId(null)}
                        className="rounded border border-slate-600 px-2 py-0.5 text-slate-300 hover:bg-slate-700 disabled:opacity-50"
                      >
                        Cancel
                      </button>
                    </span>
                  ) : (
                    <span className="flex items-center gap-2 text-xs">
                      <button
                        type="button"
                        disabled={busy}
                        title={
                          blocked
                            ? 'unblock: intake resumes immediately'
                            : 'block: incoming messages are neither stored nor processed'
                        }
                        onClick={() =>
                          void run(user.telegram_user_id, () =>
                            blocked
                              ? api.unblockTelegramUser(user.telegram_user_id)
                              : api.blockTelegramUser(user.telegram_user_id),
                          )
                        }
                        className="rounded border border-amber-700/70 px-2 py-0.5 text-amber-300 hover:bg-amber-900/40 disabled:opacity-50"
                      >
                        {blocked ? 'Unblock' : 'Block'}
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        title="delete the user with all channels, messages, events and reminders"
                        onClick={() => setConfirmingDeleteId(user.telegram_user_id)}
                        className="rounded border border-red-800/70 px-2 py-0.5 text-red-300 hover:bg-red-900/40 disabled:opacity-50"
                      >
                        Delete
                      </button>
                    </span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
