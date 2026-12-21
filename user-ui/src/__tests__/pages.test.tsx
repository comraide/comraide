import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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
              status: 'ignored',
              in_reply_to_id: 1,
              source_changed_at: '2026-01-01T12:01:00Z',
            },
            {
              id: 1,
              direction: 'inbound',
              body: 'I made a workout',
              sent_at: '2026-01-01T12:00:00Z',
              channel_type: 'telegram',
              status: 'ready',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T12:00:00Z',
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

function transcriptFixture() {
  return [
    {
      id: 2,
      direction: 'outbound',
      body: 'Noted in your journal.',
      sent_at: '2026-01-01T12:01:00Z',
      channel_type: 'telegram',
      status: 'ignored',
      in_reply_to_id: 1,
      source_changed_at: '2026-01-01T12:01:00Z',
    },
    {
      id: 1,
      direction: 'inbound',
      body: 'I made a workout',
      sent_at: '2026-01-01T12:00:00Z',
      channel_type: 'telegram',
      status: 'ready',
      in_reply_to_id: null,
      source_changed_at: '2026-01-01T12:00:00Z',
    },
  ];
}

function mockTranscriptApi(extra?: (url: string, init?: RequestInit) => Response | null) {
  const fetchMock = vi.spyOn(globalThis, 'fetch');
  fetchMock.mockImplementation((input, init) => {
    const url = String(input);
    if (url === '/api/auth/me') {
      return Promise.resolve(jsonResponse(userPayload));
    }
    const custom = extra?.(url, init);
    if (custom) {
      return Promise.resolve(custom);
    }
    if (url === '/api/messages') {
      return Promise.resolve(jsonResponse(transcriptFixture()));
    }
    if (url.startsWith('/api/messages?after_id=')) {
      return Promise.resolve(jsonResponse([]));
    }
    return Promise.resolve(jsonResponse({ detail: 'unexpected' }, 404));
  });
  return fetchMock;
}

function renderMessenger() {
  return render(
    <MemoryRouter>
      <AuthProvider>
        <MessengerPage />
      </AuthProvider>
    </MemoryRouter>,
  );
}

describe('MessengerPage composing', () => {
  it('sends the draft and appends the new message', async () => {
    const fetchMock = mockTranscriptApi((url, init) => {
      if (url === '/api/messages' && init?.method === 'POST') {
        return jsonResponse(
          {
            id: 3,
            direction: 'inbound',
            body: 'Ran 5 km',
            sent_at: '2026-01-01T12:02:00Z',
            channel_type: 'web',
            status: 'pending',
            in_reply_to_id: null,
            source_changed_at: '2026-01-01T12:02:00Z',
          },
          201,
        );
      }
      return null;
    });

    renderMessenger();
    await waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());

    fireEvent.change(screen.getByPlaceholderText(/write a message/i), {
      target: { value: 'Ran 5 km' },
    });
    fireEvent.click(screen.getByRole('button', { name: /^send$/i }));

    await waitFor(() => expect(screen.getByText('Ran 5 km')).toBeInTheDocument());
    const post = fetchMock.mock.calls.find(
      (call) => String(call[0]) === '/api/messages' && (call[1]?.method ?? '') === 'POST',
    );
    expect(post).toBeDefined();
    expect(JSON.parse(String(post![1]?.body))).toEqual({ body: 'Ran 5 km' });
  });

  it('edits an inbound message inline and saves the new text', async () => {
    const fetchMock = mockTranscriptApi((url, init) => {
      if (url === '/api/messages/1' && init?.method === 'PUT') {
        return jsonResponse({
          id: 1,
          direction: 'inbound',
          body: 'I made a long workout',
          sent_at: '2026-01-01T12:00:00Z',
          channel_type: 'telegram',
          status: 'pending',
          in_reply_to_id: null,
          source_changed_at: '2026-01-01T12:05:00Z',
        });
      }
      return null;
    });

    renderMessenger();
    await waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /^edit$/i }));
    fireEvent.change(screen.getByDisplayValue('I made a workout'), {
      target: { value: 'I made a long workout' },
    });
    fireEvent.click(screen.getByRole('button', { name: /^save$/i }));

    await waitFor(() => expect(screen.getByText('I made a long workout')).toBeInTheDocument());
    const put = fetchMock.mock.calls.find(
      (call) => String(call[0]) === '/api/messages/1' && (call[1]?.method ?? '') === 'PUT',
    );
    expect(put).toBeDefined();
    expect(screen.queryByText('I made a workout')).not.toBeInTheDocument();
  });

  it('deletes a message with its linked answer after confirmation', async () => {
    const fetchMock = mockTranscriptApi((url, init) => {
      if (url === '/api/messages/1' && init?.method === 'DELETE') {
        return new Response(null, { status: 204 });
      }
      return null;
    });

    renderMessenger();
    await waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /^delete$/i }));
    fireEvent.click(screen.getByRole('button', { name: /^yes$/i }));

    await waitFor(() => expect(screen.queryByText('I made a workout')).not.toBeInTheDocument());
    // The system's answer cascades with the message in the local transcript too.
    expect(screen.queryByText('Noted in your journal.')).not.toBeInTheDocument();
    const del = fetchMock.mock.calls.find(
      (call) => String(call[0]) === '/api/messages/1' && (call[1]?.method ?? '') === 'DELETE',
    );
    expect(del).toBeDefined();
  });

  it('delete requires confirmation and cancel keeps the message', async () => {
    mockTranscriptApi();

    renderMessenger();
    await waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /^delete$/i }));
    fireEvent.click(screen.getByRole('button', { name: /^cancel$/i }));

    expect(screen.getByText('I made a workout')).toBeInTheDocument();
  });
});

describe('MessengerPage polling merge', () => {
  it('merges a rewritten answer over its stale copy instead of duplicating it', async () => {
    vi.useFakeTimers();
    try {
      mockTranscriptApi((url) => {
        if (url.startsWith('/api/messages?after_id=')) {
          // The answer row was rewritten in place: same id, newer watermark.
          return jsonResponse([
            {
              id: 2,
              direction: 'outbound',
              body: 'Updated: workout, 90 min',
              sent_at: '2026-01-01T12:01:00Z',
              channel_type: 'telegram',
              status: 'ignored',
              in_reply_to_id: 1,
              source_changed_at: '2026-01-01T12:10:00Z',
            },
          ]);
        }
        return null;
      });

      renderMessenger();
      await vi.waitFor(() => expect(screen.getByText('Noted in your journal.')).toBeInTheDocument());

      await vi.advanceTimersByTimeAsync(4000);

      await vi.waitFor(() => expect(screen.getByText('Updated: workout, 90 min')).toBeInTheDocument());
      expect(screen.queryByText('Noted in your journal.')).not.toBeInTheDocument();

      const pollUrls = vi
        .spyOn(globalThis, 'fetch')
        .mock.calls.map((call) => String(call[0]))
        .filter((url) => url.includes('after_id='));
      expect(pollUrls[0]).toContain('changed_since=');
    } finally {
      vi.useRealTimers();
    }
  });
});
