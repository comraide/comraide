import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { LoginPage } from '../pages/Login';
import { UserDetailPage } from '../pages/UserDetail';
import { AuthProvider } from '../auth';

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

const adminPayload = { id: 1, email: 'admin@example.com', created_at: '2026-01-01T00:00:00Z' };
const userPayload = {
  telegram_user_id: 42,
  language_code: 'en',
  username: 'runner',
  first_name: 'Ran',
  last_name: 'Ner',
  message_count: 45,
  blocked_at: null,
};

beforeEach(() => {
  vi.restoreAllMocks();
});

afterEach(cleanup);

describe('LoginPage', () => {
  it('submits credentials and shows server errors', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse({ detail: 'unauthorized' }, 401));
      }
      return Promise.resolve(jsonResponse({ detail: 'invalid email or password' }, 401));
    });

    render(
      <MemoryRouter>
        <AuthProvider>
          <LoginPage />
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    fireEvent.change(screen.getByLabelText(/email/i), { target: { value: 'a@example.com' } });
    fireEvent.change(screen.getByLabelText(/password/i), { target: { value: 'secret-secret' } });
    fireEvent.click(screen.getByRole('button', { name: /sign in/i }));

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('invalid email or password'));
    const loginCall = fetchMock.mock.calls[1];
    expect(loginCall[0]).toBe('/api/auth/login');
    expect(JSON.parse(String((loginCall[1] as RequestInit).body))).toEqual({
      email: 'a@example.com',
      password: 'secret-secret',
    });
  });
});

describe('UserDetailPage', () => {
  it('renders messages with events and pagination', async () => {
    const pagePayload = {
      items: [
        {
          telegram_message_id: 5,
          direction: 'inbound',
          body: 'I made a workout',
          sent_at: '2026-01-01T12:00:00Z',
          status: 'ready',
          events: [
            {
              id: 9,
              parent_id: null,
              tags: ['workout'],
              event_date: '2026-01-01',
              data: {},
            },
            {
              id: 10,
              parent_id: 9,
              tags: ['workout', 'squats'],
              event_date: '2026-01-01',
              data: { exercise: 'squats', reps: 8 },
            },
          ],
        },
      ],
      page: 1,
      pages: 3,
      total: 45,
      per_page: 20,
    };
    const factsPayload = [
      { name: 'age', value: '35', updated_at: '2026-01-01T12:00:00Z' },
      { name: 'location', value: 'Mexico', updated_at: '2026-01-02T12:00:00Z' },
    ];
    const remindersPayload = [
      {
        id: 3,
        body: 'pay for the phone',
        cron: null,
        next_fire_at: '2026-01-08T12:00:00Z',
        timezone: 'UTC',
      },
      {
        id: 4,
        body: 'check the gas',
        cron: '0 9 21 * *',
        next_fire_at: '2026-01-21T09:00:00Z',
        timezone: 'UTC',
      },
    ];
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(adminPayload));
      }
      if (url === '/api/telegram-users/42/facts') {
        return Promise.resolve(jsonResponse(factsPayload));
      }
      if (url === '/api/telegram-users/42/reminders') {
        return Promise.resolve(jsonResponse(remindersPayload));
      }
      if (url === '/api/telegram-users/42') {
        return Promise.resolve(jsonResponse(userPayload));
      }
      return Promise.resolve(jsonResponse(pagePayload));
    });

    render(
      <MemoryRouter initialEntries={['/users/42?page=1']}>
        <AuthProvider>
          <Routes>
            <Route path="/users/:userId" element={<UserDetailPage />} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());

    // the memory panel lists the long-term facts with their values
    const memoryPanel = await screen.findByLabelText('memory');
    expect(memoryPanel).toHaveTextContent('location');
    expect(memoryPanel).toHaveTextContent('Mexico');
    expect(memoryPanel).toHaveTextContent('age');
    expect(memoryPanel).toHaveTextContent('35');

    // the identity panel shows the stored name and username
    const identityPanel = await screen.findByLabelText('identity');
    expect(identityPanel).toHaveTextContent('Ran Ner');
    expect(identityPanel).toHaveTextContent('@runner');

    // the reminders panel lists active reminders with their recurrence shape
    const remindersPanel = await screen.findByLabelText('reminders');
    expect(remindersPanel).toHaveTextContent('pay for the phone');
    expect(remindersPanel).toHaveTextContent('once');
    expect(remindersPanel).toHaveTextContent('check the gas');
    expect(remindersPanel).toHaveTextContent('repeats · 0 9 21 * *');

    // events are hidden by default behind the toggle button
    expect(screen.queryByText('reps')).not.toBeInTheDocument();
    const toggle = screen.getByRole('button', { name: /show events \(2\)/i });
    fireEvent.click(toggle);
    expect(screen.getAllByText('squats').length).toBeGreaterThan(0);
    expect(screen.getAllByText('workout').length).toBeGreaterThan(0);
    expect(screen.getByText('reps')).toBeInTheDocument();

    // the same button collapses the events again
    fireEvent.click(screen.getByRole('button', { name: /hide events/i }));
    expect(screen.queryByText('reps')).not.toBeInTheDocument();

    expect(screen.getByText('page 1 of 3')).toBeInTheDocument();
    expect(screen.getByText('45 messages')).toBeInTheDocument();

    const urls = fetchMock.mock.calls.map((call) => String(call[0]));
    expect(urls).toContain('/api/telegram-users/42/messages?page=1');

    // page numbering runs backwards through history: page 1 is the newest
    // slice, so the backward-in-time navigation is disabled there
    const older = screen.getByRole('button', { name: /older/i });
    const newer = screen.getByRole('button', { name: /newer/i });
    const first = screen.getByRole('button', { name: /first/i });
    const last = screen.getByRole('button', { name: /last/i });
    expect(newer).toBeDisabled();
    expect(first).toBeDisabled();
    expect(older).toBeEnabled();
    expect(last).toBeEnabled();
  });

  it('disables the forward-in-time navigation on the last page', async () => {
    const pagePayload = {
      items: [
        {
          telegram_message_id: 1,
          direction: 'inbound',
          body: 'oldest message',
          sent_at: '2026-01-01T12:00:00Z',
          status: 'ready',
          events: [],
        },
      ],
      page: 3,
      pages: 3,
      total: 45,
      per_page: 20,
    };
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input);
      if (url.includes('/messages')) {
        return Promise.resolve(jsonResponse(pagePayload));
      }
      if (url.includes('/facts')) {
        return Promise.resolve(jsonResponse([]));
      }
      if (url.includes('/reminders')) {
        return Promise.resolve(jsonResponse([]));
      }
      return Promise.resolve(
        jsonResponse({ id: 42, username: 'ada', first_name: null, last_name: null, blocked_at: null }),
      );
    });

    render(
      <MemoryRouter initialEntries={['/users/42?page=3']}>
        <Routes>
          <Route path="/users/:userId" element={<UserDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText('page 3 of 3')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /older/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /last/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /newer/i })).toBeEnabled();
    expect(screen.getByRole('button', { name: /first/i })).toBeEnabled();
  });

  it('truncates long messages and toggles expansion both ways', async () => {
    const longBody = Array.from({ length: 12 }, (_, index) => `line ${index + 1}`).join('\n');
    const pagePayload = {
      items: [
        {
          telegram_message_id: 7,
          direction: 'inbound',
          body: longBody,
          sent_at: '2026-01-01T12:00:00Z',
          status: 'ready',
          events: [],
        },
      ],
      page: 1,
      pages: 1,
      total: 1,
      per_page: 20,
    };
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(adminPayload));
      }
      if (url === '/api/telegram-users/42/facts') {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === '/api/telegram-users/42/reminders') {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === '/api/telegram-users/42') {
        return Promise.resolve(jsonResponse(userPayload));
      }
      return Promise.resolve(jsonResponse(pagePayload));
    });
    // jsdom has no layout; simulate a paragraph whose content overflows the clamp.
    const scrollHeight = vi
      .spyOn(HTMLElement.prototype, 'scrollHeight', 'get')
      .mockReturnValue(300);
    const clientHeight = vi
      .spyOn(HTMLElement.prototype, 'clientHeight', 'get')
      .mockReturnValue(100);

    render(
      <MemoryRouter initialEntries={['/users/42?page=1']}>
        <AuthProvider>
          <Routes>
            <Route path="/users/:userId" element={<UserDetailPage />} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    const paragraph = await screen.findByText((_, element) => {
      return element?.tagName === 'P' && (element.textContent ?? '').includes('line 1');
    });
    expect(paragraph.className).toContain('line-clamp-5');

    const more = await screen.findByRole('button', { name: /show more/i });
    fireEvent.click(more);
    expect(paragraph.className).not.toContain('line-clamp-5');

    const less = screen.getByRole('button', { name: /show less/i });
    fireEvent.click(less);
    expect(paragraph.className).toContain('line-clamp-5');

    scrollHeight.mockRestore();
    clientHeight.mockRestore();
  });

  it('does not offer expansion for short messages', async () => {
    const pagePayload = {
      items: [
        {
          telegram_message_id: 8,
          direction: 'inbound',
          body: 'short note',
          sent_at: '2026-01-01T12:00:00Z',
          status: 'ready',
          events: [],
        },
      ],
      page: 1,
      pages: 1,
      total: 1,
      per_page: 20,
    };
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(adminPayload));
      }
      if (url === '/api/telegram-users/42/facts') {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === '/api/telegram-users/42/reminders') {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === '/api/telegram-users/42') {
        return Promise.resolve(jsonResponse(userPayload));
      }
      return Promise.resolve(jsonResponse(pagePayload));
    });

    render(
      <MemoryRouter initialEntries={['/users/42?page=1']}>
        <AuthProvider>
          <Routes>
            <Route path="/users/:userId" element={<UserDetailPage />} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    await screen.findByText('short note');
    // jsdom reports zero overflow, matching a short message that fits the clamp.
    expect(screen.queryByRole('button', { name: /show more/i })).not.toBeInTheDocument();
  });
});


describe('UsersPage', () => {
  function mockUsersApi(users: unknown[], extra?: (url: string, init?: RequestInit) => Response | null) {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(adminPayload));
      }
      const custom = extra?.(url, init);
      if (custom) {
        return Promise.resolve(custom);
      }
      if (url === '/api/telegram-users') {
        return Promise.resolve(jsonResponse(users));
      }
      return Promise.resolve(jsonResponse({ detail: 'unexpected' }, 404));
    });
    return fetchMock;
  }

  async function renderUsers() {
    const { UsersPage } = await import('../pages/Users');
    render(
      <MemoryRouter>
        <UsersPage />
      </MemoryRouter>,
    );
  }

  it('blocks and unblocks a user through the toggle', async () => {
    let blockedAt: string | null = null;
    const fetchMock = mockUsersApi([], (url) => {
      if (url === '/api/telegram-users') {
        return jsonResponse([{ ...userPayload, blocked_at: blockedAt }]);
      }
      if (url.endsWith('/block')) {
        blockedAt = '2026-01-02T10:00:00Z';
        return new Response(null, { status: 204 });
      }
      if (url.endsWith('/unblock')) {
        blockedAt = null;
        return new Response(null, { status: 204 });
      }
      return null;
    });

    await renderUsers();
    await waitFor(() => expect(screen.getByRole('button', { name: /^block$/i })).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /^block$/i }));
    await waitFor(() => expect(screen.getByText('blocked')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: /^unblock$/i })).toBeInTheDocument();
    const blockCall = fetchMock.mock.calls.find((call) => String(call[0]).endsWith('/block'));
    expect(blockCall).toBeDefined();
    expect((blockCall![1] as RequestInit).method).toBe('POST');

    fireEvent.click(screen.getByRole('button', { name: /^unblock$/i }));
    await waitFor(() => expect(screen.queryByText('blocked')).not.toBeInTheDocument());
  });

  it('deletes a user only after confirmation', async () => {
    let deleted = false;
    mockUsersApi([], (url, init) => {
      if (url === '/api/telegram-users') {
        return jsonResponse(deleted ? [] : [{ ...userPayload }]);
      }
      if (url === '/api/telegram-users/42' && init?.method === 'DELETE') {
        deleted = true;
        return new Response(null, { status: 204 });
      }
      return null;
    });

    await renderUsers();
    await waitFor(() => expect(screen.getByText('@runner')).toBeInTheDocument());

    // the first click only arms the confirmation
    fireEvent.click(screen.getByRole('button', { name: /^delete$/i }));
    expect(screen.getByText('@runner')).toBeInTheDocument();
    expect(deleted).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: /yes, delete/i }));
    await waitFor(() => expect(screen.queryByText('@runner')).not.toBeInTheDocument());
    expect(deleted).toBe(true);
  });

  it('cancel on the delete confirmation keeps the user', async () => {
    let deleted = false;
    mockUsersApi([], (url, init) => {
      if (url === '/api/telegram-users') {
        return jsonResponse([{ ...userPayload }]);
      }
      if (init?.method === 'DELETE') {
        deleted = true;
        return new Response(null, { status: 204 });
      }
      return null;
    });

    await renderUsers();
    await waitFor(() => expect(screen.getByText('@runner')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /^delete$/i }));
    fireEvent.click(screen.getByRole('button', { name: /^cancel$/i }));
    expect(screen.getByText('@runner')).toBeInTheDocument();
    expect(deleted).toBe(false);
  });
});
