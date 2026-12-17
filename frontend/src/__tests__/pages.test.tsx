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
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(adminPayload));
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
    expect(screen.getAllByText('squats').length).toBeGreaterThan(0);
    expect(screen.getAllByText('workout').length).toBeGreaterThan(0);
    expect(screen.getByText('reps')).toBeInTheDocument();
    expect(screen.getByText('page 1 of 3')).toBeInTheDocument();
    expect(screen.getByText('45 messages')).toBeInTheDocument();

    const urls = fetchMock.mock.calls.map((call) => String(call[0]));
    expect(urls).toContain('/api/telegram-users/42/messages?page=1');

    const older = screen.getByRole('button', { name: /older/i });
    const newer = screen.getByRole('button', { name: /newer/i });
    expect(older).toBeDisabled();
    expect(newer).toBeEnabled();
  });
});
