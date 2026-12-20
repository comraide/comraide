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
  it('injects the telegram widget with the configured bot username', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/config') {
        return Promise.resolve(jsonResponse({ bot_username: 'comraide_test_bot' }));
      }
      return Promise.resolve(jsonResponse({ detail: 'unauthorized' }, 401));
    });

    const { container } = render(
      <MemoryRouter>
        <AuthProvider>
          <SignInPage />
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => {
      const script = container.querySelector('script[data-telegram-login]');
      expect(script).not.toBeNull();
      expect(script?.getAttribute('data-telegram-login')).toBe('comraide_test_bot');
      expect(script?.getAttribute('data-onauth')).toBe('onTelegramAuth(user)');
    });
  });

  it('shows a failure notice when no bot username is configured', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/config') {
        return Promise.resolve(jsonResponse({ bot_username: null }));
      }
      return Promise.resolve(jsonResponse({ detail: 'unauthorized' }, 401));
    });

    render(
      <MemoryRouter>
        <AuthProvider>
          <SignInPage />
        </AuthProvider>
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
