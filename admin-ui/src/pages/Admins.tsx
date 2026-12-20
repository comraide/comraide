import { useCallback, useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { api, ApiError } from '../api';
import type { Admin } from '../api';
import { useAuth } from '../auth';

const inputClass =
  'rounded border border-slate-700 bg-slate-900 px-3 py-1.5 text-sm text-slate-100 focus:border-sky-500 focus:outline-none';
const buttonClass =
  'rounded bg-sky-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-sky-500 disabled:opacity-50';
const dangerClass =
  'rounded bg-slate-800 px-2 py-1 text-xs text-red-300 hover:bg-red-900/40 disabled:opacity-40';

export function AdminsPage() {
  const { admin: currentAdmin } = useAuth();
  const [admins, setAdmins] = useState<Admin[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [resetFor, setResetFor] = useState<number | null>(null);
  const [resetPassword, setResetPassword] = useState('');
  const [notice, setNotice] = useState<string | null>(null);

  const reload = useCallback(() => api.listAdmins().then(setAdmins), []);

  useEffect(() => {
    reload().catch(() => setError('failed to load admins'));
  }, [reload]);

  const run = async (action: () => Promise<void>) => {
    setError(null);
    setNotice(null);
    try {
      await action();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : 'operation failed');
    }
  };

  const handleCreate = async (event: FormEvent) => {
    event.preventDefault();
    await run(async () => {
      await api.createAdmin(email, password);
      setEmail('');
      setPassword('');
      setNotice('admin created');
      await reload();
    });
  };

  const handleDelete = async (id: number) => {
    await run(async () => {
      await api.deleteAdmin(id);
      setNotice('admin deleted');
      await reload();
    });
  };

  const handleReset = async (event: FormEvent) => {
    event.preventDefault();
    if (resetFor === null) return;
    await run(async () => {
      await api.resetPassword(resetFor, resetPassword);
      setResetFor(null);
      setResetPassword('');
      setNotice('password updated');
    });
  };

  if (admins === null) {
    return <p className="text-slate-400">Loading…</p>;
  }
  return (
    <div className="space-y-8">
      <section>
        <h1 className="mb-4 text-lg font-semibold">Admin accounts</h1>
        {error !== null && (
          <p role="alert" className="mb-3 text-sm text-red-400">
            {error}
          </p>
        )}
        {notice !== null && <p className="mb-3 text-sm text-emerald-400">{notice}</p>}
        <table className="w-full text-left text-sm">
          <thead>
            <tr className="border-b border-slate-800 text-slate-400">
              <th className="py-2 pr-4 font-medium">Email</th>
              <th className="py-2 pr-4 font-medium">Created</th>
              <th className="py-2 font-medium">Actions</th>
            </tr>
          </thead>
          <tbody>
            {admins.map((entry) => (
              <tr key={entry.id} className="border-b border-slate-800/60">
                <td className="py-2 pr-4">
                  {entry.email}
                  {entry.id === currentAdmin?.id && (
                    <span className="ml-2 text-xs text-slate-500">(you)</span>
                  )}
                </td>
                <td className="py-2 pr-4 text-slate-400">
                  {new Date(entry.created_at).toLocaleDateString()}
                </td>
                <td className="py-2">
                  <div className="flex items-center gap-2">
                    {resetFor === entry.id ? (
                      <form onSubmit={handleReset} className="flex items-center gap-2">
                        <input
                          type="password"
                          required
                          minLength={12}
                          placeholder="new password"
                          aria-label="new password"
                          value={resetPassword}
                          onChange={(event) => setResetPassword(event.target.value)}
                          className={inputClass}
                        />
                        <button type="submit" className={buttonClass}>
                          Save
                        </button>
                        <button
                          type="button"
                          onClick={() => setResetFor(null)}
                          className="text-xs text-slate-400 hover:text-slate-200"
                        >
                          Cancel
                        </button>
                      </form>
                    ) : (
                      <button
                        onClick={() => {
                          setResetFor(entry.id);
                          setResetPassword('');
                        }}
                        className="rounded bg-slate-800 px-2 py-1 text-xs text-slate-200 hover:bg-slate-700"
                      >
                        Reset password
                      </button>
                    )}
                    <button
                      onClick={() => void handleDelete(entry.id)}
                      disabled={entry.id === currentAdmin?.id}
                      className={dangerClass}
                    >
                      Delete
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      <section>
        <h2 className="mb-3 text-base font-semibold">Create admin</h2>
        <form onSubmit={handleCreate} className="flex flex-wrap items-end gap-3">
          <input
            type="email"
            required
            placeholder="email"
            aria-label="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            className={inputClass}
          />
          <input
            type="password"
            required
            minLength={12}
            placeholder="password (12+ characters)"
            aria-label="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            className={inputClass}
          />
          <button type="submit" className={buttonClass}>
            Create
          </button>
        </form>
      </section>
    </div>
  );
}
