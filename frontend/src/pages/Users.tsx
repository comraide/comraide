import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../api';
import type { TelegramUser } from '../api';

function displayName(user: TelegramUser): string {
  return [user.first_name, user.last_name].filter((part) => part !== null).join(' ');
}

export function UsersPage() {
  const [users, setUsers] = useState<TelegramUser[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listTelegramUsers()
      .then(setUsers)
      .catch(() => setError('failed to load users'));
  }, []);

  if (error !== null) {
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
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-slate-800 text-slate-400">
            <th className="py-2 pr-4 font-medium">User ID</th>
            <th className="py-2 pr-4 font-medium">Name</th>
            <th className="py-2 pr-4 font-medium">Username</th>
            <th className="py-2 pr-4 font-medium">Language</th>
            <th className="py-2 font-medium">Messages</th>
          </tr>
        </thead>
        <tbody>
          {users.map((user) => (
            <tr key={user.telegram_user_id} className="border-b border-slate-800/60">
              <td className="py-2 pr-4">
                <Link
                  to={`/users/${user.telegram_user_id}`}
                  className="text-sky-400 hover:text-sky-300"
                >
                  {user.telegram_user_id}
                </Link>
              </td>
              <td className="py-2 pr-4 text-slate-300">{displayName(user) || '—'}</td>
              <td className="py-2 pr-4 text-slate-400">
                {user.username !== null ? `@${user.username}` : '—'}
              </td>
              <td className="py-2 pr-4 text-slate-400">{user.language_code ?? '—'}</td>
              <td className="py-2 text-slate-400">{user.message_count}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
