import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../auth';
import { MessengerPage } from '../pages/Messenger';
import { buildTranscriptItems } from '../transcriptItems';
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

  it('shows the finish button with the derived label while an event is ongoing', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(userPayload));
      }
      if (url === '/api/messages') {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === '/api/events/ongoing') {
        return Promise.resolve(jsonResponse({ finish_label: 'Finish workout' }));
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

    await waitFor(() => expect(screen.getByTestId('finish-ongoing')).toBeInTheDocument());
    expect(screen.getByTestId('finish-ongoing')).toHaveTextContent('Finish workout');
  });

  it('hides the finish button when nothing is ongoing', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(userPayload));
      }
      if (url === '/api/messages') {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === '/api/events/ongoing') {
        return Promise.resolve(jsonResponse(null));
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
    expect(screen.queryByTestId('finish-ongoing')).not.toBeInTheDocument();
  });

  it('posts the finish and hides the button once the event closes', async () => {
    let ongoing: { finish_label: string } | null = { finish_label: 'Finish workout' };
    const finishCalls: string[] = [];
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(userPayload));
      }
      if (url === '/api/messages') {
        return Promise.resolve(jsonResponse([]));
      }
      if (url === '/api/events/ongoing') {
        return Promise.resolve(jsonResponse(ongoing));
      }
      if (url === '/api/events/ongoing/finish' && init?.method === 'POST') {
        finishCalls.push(url);
        ongoing = null;
        return Promise.resolve(jsonResponse({ finished: true }));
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

    const button = await screen.findByTestId('finish-ongoing');
    fireEvent.click(button);

    await waitFor(() => expect(screen.queryByTestId('finish-ongoing')).not.toBeInTheDocument());
    expect(finishCalls).toHaveLength(1);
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

function fixtureMessage(id: number, sentAt: Date, direction = 'inbound') {
  return {
    id,
    direction,
    body: `message ${id}`,
    sent_at: sentAt.toISOString(),
    channel_type: 'web',
    status: 'ready',
    in_reply_to_id: null,
    source_changed_at: sentAt.toISOString(),
  };
}

describe('buildTranscriptItems', () => {
  const now = new Date(2026, 11, 21, 10, 0, 0); // December 21, 2026 local time

  it('inserts a header wherever the day changes and not within one day', () => {
    const items = buildTranscriptItems(
      [
        fixtureMessage(1, new Date(2026, 11, 12, 9)),
        fixtureMessage(2, new Date(2026, 11, 12, 18)),
        fixtureMessage(3, new Date(2026, 11, 14, 8)),
      ],
      'en',
      'Today',
      'Nothing here yet.',
      now,
    );
    const headers = items.filter((item) => item.kind === 'header');
    // one header per distinct message day plus the trailing Today header
    expect(headers).toHaveLength(3);
    const sequence = items.map((item) => item.kind);
    expect(sequence).toEqual([
      'header',
      'message',
      'message',
      'header',
      'message',
      'header',
      'empty-today',
    ]);
  });

  it('ends with the Today header and the invite hint when nothing was written today', () => {
    const items = buildTranscriptItems([fixtureMessage(1, new Date(2026, 11, 12, 9))], 'en', 'Today', 'Nothing here yet.', now);
    const header = items[items.length - 2];
    expect(header.kind).toBe('header');
    if (header.kind === 'header') {
      expect(header.label).toMatch(/^Today, /);
    }
    const last = items[items.length - 1];
    expect(last.kind).toBe('empty-today');
    if (last.kind === 'empty-today') {
      expect(last.label).toBe('Nothing here yet.');
    }
  });

  it('omits the invite hint when today already has messages', () => {
    const items = buildTranscriptItems([fixtureMessage(1, new Date(2026, 11, 21, 8))], 'en', 'Today', 'Nothing here yet.', now);
    expect(items.some((item) => item.kind === 'empty-today')).toBe(false);
  });

  it('omits the invite hint in a completely empty transcript, which has its own hint', () => {
    const items = buildTranscriptItems([], 'en', 'Today', 'Nothing here yet.', now);
    expect(items.some((item) => item.kind === 'empty-today')).toBe(false);
  });

  it('labels the inline header for today without duplicating it at the end', () => {
    const items = buildTranscriptItems([fixtureMessage(1, new Date(2026, 11, 21, 8))], 'en', 'Today', 'Nothing here yet.', now);
    const headers = items.filter((item) => item.kind === 'header');
    expect(headers).toHaveLength(1);
    if (headers[0].kind === 'header') {
      expect(headers[0].label).toMatch(/^Today, /);
    }
  });

  it('shows the Today header even for a completely empty transcript', () => {
    const items = buildTranscriptItems([], 'en', 'Today', 'Nothing here yet.', now);
    expect(items).toHaveLength(1);
    expect(items[0].kind).toBe('header');
  });

  it('formats the header in the interface locale with weekday and month name', () => {
    const items = buildTranscriptItems([fixtureMessage(1, new Date(2026, 11, 14, 8))], 'en', 'Today', 'Nothing here yet.', now);
    const first = items[0];
    if (first.kind === 'header') {
      // December 14, 2026 is a Monday
      expect(first.label).toContain('Mon');
      expect(first.label).toContain('December');
      expect(first.label).toContain('14');
    }
  });

  it('formats russian dates with the russian month name', () => {
    const items = buildTranscriptItems([fixtureMessage(1, new Date(2026, 11, 14, 8))], 'ru', 'Сегодня', 'Nothing here yet.', now);
    const first = items[0];
    if (first.kind === 'header') {
      expect(first.label).toContain('декабря');
    }
  });

  it('includes the year only for days outside the current year', () => {
    const items = buildTranscriptItems(
      [
        fixtureMessage(1, new Date(2025, 11, 14, 8)),
        fixtureMessage(2, new Date(2026, 11, 14, 8)),
      ],
      'en',
      'Today',
      'Nothing here yet.',
      now,
    );
    const headers = items.filter((item) => item.kind === 'header');
    if (headers[0].kind === 'header') {
      expect(headers[0].label).toContain('2025');
    }
    if (headers[1].kind === 'header') {
      expect(headers[1].label).not.toContain('2026');
    }
  });
});

describe('MessengerPage day headers', () => {
  it('renders day headers between the messages and a trailing Today header', async () => {
    mockTranscriptApi();
    renderMessenger();
    await waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());

    const headers = screen.getAllByTestId('day-header');
    // both fixture messages share one past day, plus the trailing Today header
    expect(headers.length).toBeGreaterThanOrEqual(2);
    const lastLabel = headers[headers.length - 1].textContent ?? '';
    expect(lastLabel).toMatch(/^Today, /);
    // the header sits before the first message in the visual order
    const firstMessage = screen.getByText('I made a workout');
    expect(
      headers[0].compareDocumentPosition(firstMessage) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });
});
