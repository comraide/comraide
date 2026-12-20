import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../auth';
import { MessengerPage } from '../pages/Messenger';
import { SignInPage } from '../pages/SignIn';

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

const userPayload = {
  id: 42,
  username: 'runner',
  first_name: 'Ran',
  last_name: 'Ner',
  locale: 'en',
};

beforeEach(() => {
  vi.restoreAllMocks();
});

afterEach(cleanup);

describe('SignInPage', () => {
  it('renders the telegram sign-in link to the backend flow', () => {
    window.history.replaceState(null, '', '/');
    render(
      <MemoryRouter>
        <SignInPage />
      </MemoryRouter>,
    );

    const link = screen.getByRole('link', { name: /sign in with telegram/i });
    expect(link).toHaveAttribute('href', '/api/auth/telegram/start');
  });

  it('shows the access-denied notice from the callback error redirect', async () => {
    window.history.replaceState(null, '', '/?auth_error=access_denied');
    render(
      <MemoryRouter>
        <SignInPage />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/not allowed/i)).toBeInTheDocument();
    });
    // The error parameter is consumed so a refresh does not repeat the notice.
    expect(window.location.search).not.toContain('auth_error');
  });

  it('shows the generic failure notice for a failed sign-in exchange', async () => {
    window.history.replaceState(null, '', '/?auth_error=signin_failed');
    render(
      <MemoryRouter>
        <SignInPage />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(screen.getByText(/sign-in failed/i)).toBeInTheDocument();
    });
  });
});

describe('MessengerPage', () => {
  it('renders the transcript with inbound messages on the right', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(userPayload));
      }
      if (url === '/api/messages') {
        return Promise.resolve(
          jsonResponse([
            {
              id: 2,
              direction: 'outbound',
              body: 'Noted in your journal.',
              sent_at: '2026-01-01T12:01:00Z',
              channel_type: 'telegram',
            },
            {
              id: 1,
              direction: 'inbound',
              body: 'I made a workout',
              sent_at: '2026-01-01T12:00:00Z',
              channel_type: 'telegram',
            },
          ]),
        );
      }
      return Promise.resolve(jsonResponse({ detail: 'unexpected' }, 404));
    });

    render(
      <MemoryRouter>
        <AuthProvider>
          <MessengerPage />
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());
    expect(screen.getByText('Noted in your journal.')).toBeInTheDocument();

    // newest-first API order must render oldest first (messenger reading order)
    const inbound = screen.getByText('I made a workout').closest('div');
    const outbound = screen.getByText('Noted in your journal.').closest('div');
    expect(inbound?.className).toContain('self-end');
    expect(outbound?.className).toContain('self-start');
    const positions = inbound!.compareDocumentPosition(outbound!);
    expect(positions & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('shows the empty-transcript hint when nothing is stored', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(userPayload));
      }
      if (url === '/api/messages') {
        return Promise.resolve(jsonResponse([]));
      }
      return Promise.resolve(jsonResponse({ detail: 'unexpected' }, 404));
    });

    render(
      <MemoryRouter>
        <AuthProvider>
          <MessengerPage />
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText(/no messages yet/i)).toBeInTheDocument());
  });
});
