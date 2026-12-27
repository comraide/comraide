import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../auth';
import { MessengerPage } from '../pages/Messenger';
import { buildTranscriptItems } from '../transcriptItems';
import { useTranscript } from '../useTranscript';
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
              reminder_source: null,
              html: null,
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
              reminder_source: null,
              html: null,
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

    // the direct answer merges into one composite below its origin message
    const bubble = screen.getByTestId('inbound-bubble');
    const merged = screen.getByTestId('merged-answer');
    expect(bubble).toHaveTextContent('I made a workout');
    expect(merged).toHaveTextContent('Noted in your journal.');
    expect(bubble.className).toContain('rounded-t-2xl');
    expect(bubble.className).not.toContain('rounded-b');
    expect(merged.className).toContain('rounded-b-2xl');
    expect(merged.className).not.toContain('rounded-t');
    // the composite spans the full chat width and the answer carries no datetime
    expect(bubble.parentElement?.className).toContain('flex-1');
    expect(merged.textContent).not.toContain('Jan');
    // the answer half directly follows the message half inside the roll-out
    // animation track, with no margin
    const rollout = bubble.nextSibling as HTMLElement;
    expect(rollout.className).toContain('grid-rows-[1fr]');
    expect(rollout.contains(merged)).toBe(true);
    // the time inside the message is clock-only: no date month anywhere
    expect(bubble.textContent).not.toContain('Jan');
  });

  it('renders parent and continuation messages as one separated sources-then-answers block', async () => {
    const ascending = [
      transcriptRow(1, {
        body: 'Started the workout',
        event_child_message_ids: [3, 4],
      }),
      transcriptRow(2, { body: 'An unrelated note' }),
      transcriptRow(3, {
        body: 'Bench press 60kg 4x8',
        event_parent_message_id: 1,
      }),
      transcriptRow(4, {
        body: 'Squats 80kg 4x8',
        event_parent_message_id: 1,
      }),
      transcriptRow(5, {
        direction: 'outbound',
        body: 'Saved: workout',
        in_reply_to_id: 1,
      }),
      transcriptRow(6, {
        direction: 'outbound',
        body: 'Saved: workout, bench press',
        in_reply_to_id: 3,
      }),
      transcriptRow(7, {
        direction: 'outbound',
        body: 'Saved: workout, squats',
        in_reply_to_id: 4,
      }),
    ];
    mockTranscriptApi((url) =>
      url === '/api/messages' ? jsonResponse([...ascending].reverse()) : null,
    );

    renderMessenger();

    const group = await screen.findByTestId('event-group');
    const sources = within(group).getAllByTestId('event-group-source');
    expect(sources.map((element) => element.textContent)).toEqual([
      expect.stringContaining('Started the workout'),
      expect.stringContaining('Bench press 60kg 4x8'),
      expect.stringContaining('Squats 80kg 4x8'),
    ]);
    const editButtons = within(group).getAllByLabelText('Edit');
    expect(editButtons).toHaveLength(3);
    for (const button of editButtons) {
      expect(button.closest('[data-testid="event-group-source"]')).toBeNull();
    }
    const answers = within(group).getAllByTestId('event-group-answer');
    expect(answers.map((element) => element.textContent)).toEqual([
      'Saved: workout',
      'Saved: workout, bench press',
      'Saved: workout, squats',
    ]);
    expect(within(group).getAllByTestId('event-group-source-separator')).toHaveLength(2);
    expect(within(group).queryByTestId('event-group-section-separator')).not.toBeInTheDocument();
    expect(within(group).getAllByTestId('event-group-answer-separator')).toHaveLength(2);
    expect(within(group).queryByText('An unrelated note')).not.toBeInTheDocument();

    const unrelated = screen.getByText('An unrelated note');
    expect(
      group.compareDocumentPosition(unrelated) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it('shows a spinner beside an unanswered message and hides it once answered', async () => {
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
              id: 1,
              direction: 'inbound',
              body: 'I made a workout',
              sent_at: '2026-01-01T12:00:00Z',
              channel_type: 'telegram',
              status: 'pending',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T12:00:00Z',
              reminder_source: null,
              html: null,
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
    expect(screen.getByTestId('answer-spinner')).toBeInTheDocument();
    // an unanswered message stays a narrow right-aligned bubble
    expect(screen.queryByTestId('merged-answer')).not.toBeInTheDocument();
  });

  it('does not show a spinner once the direct answer exists', async () => {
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
              body: 'Noted.',
              sent_at: '2026-01-01T12:01:00Z',
              channel_type: 'telegram',
              status: 'ignored',
              in_reply_to_id: 1,
              source_changed_at: '2026-01-01T12:01:00Z',
              reminder_source: null,
              html: null,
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
              reminder_source: null,
              html: null,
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

    await waitFor(() => expect(screen.getByTestId('merged-answer')).toBeInTheDocument());
    expect(screen.queryByTestId('answer-spinner')).not.toBeInTheDocument();
  });

  it('renders reminder notifications without a reply link as standalone bubbles', async () => {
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
              id: 3,
              direction: 'outbound',
              body: 'Reminder: stretch',
              sent_at: '2026-01-01T13:00:00Z',
              channel_type: 'telegram',
              status: 'ignored',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T13:00:00Z',
              reminder_source: null,
              html: null,
            },
            {
              id: 1,
              direction: 'inbound',
              body: 'note without answer',
              sent_at: '2026-01-01T12:00:00Z',
              channel_type: 'telegram',
              status: 'pending',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T12:00:00Z',
              reminder_source: null,
              html: null,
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

    await waitFor(() => expect(screen.getByText('Reminder: stretch')).toBeInTheDocument());
    // standalone outbound bubble, left-aligned, with its datetime
    const bubble = screen.getByText('Reminder: stretch').closest('.group');
    expect(bubble?.className).toContain('self-start');
    expect(screen.queryByTestId('merged-answer')).not.toBeInTheDocument();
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

  it('renders the reminder reply row with the truncated source excerpt', async () => {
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
              id: 9,
              direction: 'outbound',
              body: 'Reminder: stretch',
              sent_at: '2026-01-01T13:00:00Z',
              channel_type: 'telegram',
              status: 'ignored',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T13:00:00Z',
              reminder_source: { id: 5, body: 'remind me to stretch every morning' },
              html: null,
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

    const row = await screen.findByTestId('reminder-reply-row');
    expect(row).toHaveTextContent('remind me to stretch every morning');
    // same hue family as the user bubbles but much darker and desaturated,
    // so the row never reads as one of the user's own messages
    expect(row.className).toContain('bg-[#0c1714]');
    expect(row.className).not.toContain('bg-emerald-900');
  });

  it('renders rich server-rendered html instead of the plain body', async () => {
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
              id: 9,
              direction: 'outbound',
              body: 'Reminder: stretch',
              sent_at: '2026-01-01T13:00:00Z',
              channel_type: 'telegram',
              status: 'ignored',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T13:00:00Z',
              reminder_source: { id: 5, body: 'remind me to stretch every morning' },
              html: '<div class="reminder-notification"><svg class="rn-icon"></svg><div class="rn-text"><header>Reminder:</header><section>stretch</section></div></div>',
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

    const container = await screen.findByTestId('reminder-reply-row');
    expect(container).toBeInTheDocument();
    const rich = document.querySelector('.reminder-notification');
    expect(rich).not.toBeNull();
    expect(rich?.querySelector('header')?.textContent).toBe('Reminder:');
    expect(rich?.querySelector('section')?.textContent).toBe('stretch');
    // the plain body text does not duplicate the rich rendering
    const bubble = rich?.closest('.bg-slate-800');
    expect(bubble?.textContent).not.toContain('Reminder: stretch');
  });

  it('scrolls to the source with a blink when it is already loaded', async () => {
    const scrollSpy = vi.fn();
    Element.prototype.scrollIntoView = scrollSpy;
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
              id: 9,
              direction: 'outbound',
              body: 'Reminder: stretch',
              sent_at: '2026-01-01T13:00:00Z',
              channel_type: 'telegram',
              status: 'ignored',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T13:00:00Z',
              reminder_source: { id: 5, body: 'remind me to stretch every morning' },
              html: null,
            },
            {
              id: 5,
              direction: 'inbound',
              body: 'remind me to stretch every morning',
              sent_at: '2026-01-01T12:00:00Z',
              channel_type: 'telegram',
              status: 'ready',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T12:00:00Z',
              reminder_source: null,
              html: null,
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

    const row = await screen.findByTestId('reminder-reply-row');
    fireEvent.click(row);

    await waitFor(() => expect(scrollSpy).toHaveBeenCalled());
    // The blink is deferred until scrolling settles - in jsdom no scroll
    // events fire, so the initial quiet timer schedules it shortly after.
    const target = document.querySelector('[data-message-id="5"]');
    await waitFor(() => expect(target?.classList.contains('message-blink')).toBe(true));
  });

  it('defers the blink until scrolling settles instead of blinking mid-flight', async () => {
    const scrollSpy = vi.fn();
    Element.prototype.scrollIntoView = scrollSpy;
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
              id: 9,
              direction: 'outbound',
              body: 'Reminder: stretch',
              sent_at: '2026-01-01T13:00:00Z',
              channel_type: 'telegram',
              status: 'ignored',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T13:00:00Z',
              reminder_source: { id: 5, body: 'remind me to stretch every morning' },
              html: null,
            },
            {
              id: 5,
              direction: 'inbound',
              body: 'remind me to stretch every morning',
              sent_at: '2026-01-01T12:00:00Z',
              channel_type: 'telegram',
              status: 'ready',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T12:00:00Z',
              reminder_source: null,
              html: null,
            },
          ]),
        );
      }
      return Promise.resolve(jsonResponse([]));
    });

    render(
      <MemoryRouter>
        <AuthProvider>
          <MessengerPage />
        </AuthProvider>
      </MemoryRouter>,
    );
    const row = await screen.findByTestId('reminder-reply-row');

    vi.useFakeTimers();
    try {
      fireEvent.click(row);
      await vi.advanceTimersByTimeAsync(0);
      const target = document.querySelector('[data-message-id="5"]');
      const container = document.querySelector('main') as HTMLElement;

      // While scroll events keep arriving - the smooth animation is still
      // running - the quiet timer keeps resetting and no blink starts.
      for (let step = 0; step < 5; step += 1) {
        await vi.advanceTimersByTimeAsync(100);
        fireEvent.scroll(container);
      }
      await vi.advanceTimersByTimeAsync(100);
      expect(target?.classList.contains('message-blink')).toBe(false);

      // Once the events stop, the blink lands after the quiet beat.
      await vi.advanceTimersByTimeAsync(200);
      expect(target?.classList.contains('message-blink')).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it('deletes an independent notification through the right-side column', async () => {
    const deleted: string[] = [];
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url === '/api/auth/me') {
        return Promise.resolve(jsonResponse(userPayload));
      }
      if (url === '/api/messages') {
        return Promise.resolve(
          jsonResponse([
            {
              id: 50,
              direction: 'outbound',
              body: 'Reminder: stretch',
              sent_at: '2026-01-01T13:00:00Z',
              channel_type: 'telegram',
              status: 'ignored',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T13:00:00Z',
              reminder_source: { id: 6, body: 'remind me to stretch' },
              html: null,
            },
          ]),
        );
      }
      if (url === '/api/messages/50' && init?.method === 'DELETE') {
        deleted.push(url);
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      return Promise.resolve(jsonResponse([]));
    });

    render(
      <MemoryRouter>
        <AuthProvider>
          <MessengerPage />
        </AuthProvider>
      </MemoryRouter>,
    );

    await screen.findByText('Reminder: stretch');
    // delete only — a system message has nothing to edit
    const deleteButton = screen.getByRole('button', { name: /delete/i });
    expect(deleteButton.closest('[data-message-id="50"]')).not.toBeNull();
    expect(screen.queryByRole('button', { name: /edit/i })).not.toBeInTheDocument();

    fireEvent.click(deleteButton);
    const confirm = await screen.findByRole('button', { name: /yes/i });
    fireEvent.click(confirm);

    await waitFor(() => expect(screen.queryByText('Reminder: stretch')).not.toBeInTheDocument());
    expect(deleted).toEqual(['/api/messages/50']);
  });

  it('loads the source window with seam buttons when it is not loaded', async () => {
    const scrollSpy = vi.fn();
    Element.prototype.scrollIntoView = scrollSpy;
    const aroundRows = [5, 6, 7].map((id) => ({
      id,
      direction: 'inbound',
      body: `history ${id}`,
      sent_at: '2026-01-01T11:00:00Z',
      channel_type: 'telegram',
      status: 'ready',
      in_reply_to_id: null,
      source_changed_at: '2026-01-01T11:00:00Z',
      reminder_source: null,
      html: null,
    }));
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
              id: 50,
              direction: 'outbound',
              body: 'Reminder: stretch',
              sent_at: '2026-01-01T13:00:00Z',
              channel_type: 'telegram',
              status: 'ignored',
              in_reply_to_id: null,
              source_changed_at: '2026-01-01T13:00:00Z',
              reminder_source: { id: 6, body: 'remind me to stretch' },
              html: null,
            },
          ]),
        );
      }
      if (url === '/api/messages/around/6') {
        return Promise.resolve(jsonResponse(aroundRows));
      }
      return Promise.resolve(jsonResponse([]));
    });

    render(
      <MemoryRouter>
        <AuthProvider>
          <MessengerPage />
        </AuthProvider>
      </MemoryRouter>,
    );

    const row = await screen.findByTestId('reminder-reply-row');
    fireEvent.click(row);

    // the spliced island appears in chronological order with both seam buttons
    await waitFor(() => expect(screen.getByText('history 5')).toBeInTheDocument());
    expect(screen.getByText('history 6')).toBeInTheDocument();
    expect(screen.getByTestId('load-gap-before')).toBeInTheDocument();
    expect(screen.getByTestId('load-gap-after')).toBeInTheDocument();
    const positions = screen.getByText('history 5').compareDocumentPosition(screen.getByText('Reminder: stretch'));
    expect(positions & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // and the jump still lands on the source
    await waitFor(() => expect(scrollSpy).toHaveBeenCalled());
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
      reminder_source: null,
      html: null,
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
      reminder_source: null,
      html: null,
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
            reminder_source: null,
            html: null,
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

  it('writes a newline on bare Enter and sends only on Ctrl+Enter', async () => {
    const fetchMock = mockTranscriptApi((url, init) => {
      if (url === '/api/messages' && init?.method === 'POST') {
        return jsonResponse(
          {
            id: 3,
            direction: 'inbound',
            body: 'line one',
            sent_at: '2026-01-01T12:02:00Z',
            channel_type: 'web',
            status: 'pending',
            in_reply_to_id: null,
            source_changed_at: '2026-01-01T12:02:00Z',
            reminder_source: null,
            html: null,
          },
          201,
        );
      }
      return null;
    });

    renderMessenger();
    await waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());

    const box = screen.getByPlaceholderText(/write a message/i);
    fireEvent.change(box, { target: { value: 'line one' } });
    fireEvent.keyDown(box, { key: 'Enter' });

    // Bare Enter is a plain newline keystroke now: nothing is sent and the
    // textarea keeps its value untouched.
    expect(
      fetchMock.mock.calls.some(
        (call) => String(call[0]) === '/api/messages' && (call[1]?.method ?? '') === 'POST',
      ),
    ).toBe(false);
    expect((box as HTMLTextAreaElement).value).toBe('line one');

    fireEvent.keyDown(box, { key: 'Enter', ctrlKey: true });
    await waitFor(() =>
      expect(
        fetchMock.mock.calls.some(
          (call) => String(call[0]) === '/api/messages' && (call[1]?.method ?? '') === 'POST',
        ),
      ).toBe(true),
    );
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
          reminder_source: null,
          html: null,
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
              reminder_source: null,
              html: null,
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

  it('moves a continuation message into its parent block when extraction links it', async () => {
    vi.useFakeTimers();
    try {
      const initialAscending = [
        transcriptRow(1, { body: 'Started the workout' }),
        transcriptRow(2, {
          direction: 'outbound',
          body: 'Saved: workout',
          in_reply_to_id: 1,
        }),
        transcriptRow(3, { body: 'Squats 80kg 4x8', status: 'pending' }),
      ];
      const pollRows = [
        transcriptRow(1, {
          body: 'Started the workout',
          event_child_message_ids: [3],
        }),
        transcriptRow(3, {
          body: 'Squats 80kg 4x8',
          status: 'ready',
          event_parent_message_id: 1,
        }),
        transcriptRow(4, {
          direction: 'outbound',
          body: 'Saved: workout, squats',
          in_reply_to_id: 3,
        }),
      ];
      mockTranscriptApi((url) => {
        if (url === '/api/messages') {
          return jsonResponse([...initialAscending].reverse());
        }
        if (url.startsWith('/api/messages?after_id=')) {
          return jsonResponse(pollRows);
        }
        return null;
      });

      renderMessenger();
      await vi.waitFor(() => expect(screen.getByText('Squats 80kg 4x8')).toBeInTheDocument());
      expect(screen.queryByTestId('event-group')).not.toBeInTheDocument();

      await vi.advanceTimersByTimeAsync(4000);

      await vi.waitFor(() => expect(screen.getByTestId('event-group')).toBeInTheDocument());
      const group = screen.getByTestId('event-group');
      const sources = within(group).getAllByTestId('event-group-source');
      expect(sources.map((element) => element.textContent)).toEqual([
        expect.stringContaining('Started the workout'),
        expect.stringContaining('Squats 80kg 4x8'),
      ]);
      expect(within(group).getByText('Saved: workout')).toBeInTheDocument();
      expect(within(group).getByText('Saved: workout, squats')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('MessengerPage bottom pinning', () => {
  const polledMessage = {
    id: 7,
    direction: 'outbound',
    body: 'Reminder: stretch',
    sent_at: '2026-01-01T13:00:00Z',
    channel_type: 'telegram',
    status: 'ignored',
    in_reply_to_id: null,
    source_changed_at: '2026-01-01T13:00:00Z',
    reminder_source: null,
    html: null,
  };

  function mockScrollPosition(
    main: HTMLElement,
    metrics: { scrollHeight: number; clientHeight: number; scrollTop: number },
  ) {
    let top = metrics.scrollTop;
    Object.defineProperty(main, 'scrollHeight', {
      get: () => metrics.scrollHeight,
      configurable: true,
    });
    Object.defineProperty(main, 'clientHeight', {
      get: () => metrics.clientHeight,
      configurable: true,
    });
    Object.defineProperty(main, 'scrollTop', {
      get: () => top,
      set: (value) => {
        top = value;
      },
      configurable: true,
    });
    return {
      get top() {
        return top;
      },
    };
  }

  it('keeps the end in view when new messages arrive while at the bottom', async () => {
    vi.useFakeTimers();
    try {
      mockTranscriptApi((url) => {
        if (url.startsWith('/api/messages?after_id=')) {
          return jsonResponse([polledMessage]);
        }
        return null;
      });
      const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView');

      renderMessenger();
      await vi.waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());
      scrollSpy.mockClear();

      await vi.advanceTimersByTimeAsync(4000);
      await vi.waitFor(() => expect(screen.getByText('Reminder: stretch')).toBeInTheDocument());

      // jsdom has no layout, so the distance from the end is zero: the pin
      // holds and the arrival scrolled the list to the end again.
      expect(scrollSpy).toHaveBeenCalledWith({ behavior: 'smooth' });
      expect(screen.queryByTestId('jump-to-bottom')).not.toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('stays put when scrolled up, shows the jump button and jumps instantly', async () => {
    vi.useFakeTimers();
    try {
      mockTranscriptApi((url) => {
        if (url.startsWith('/api/messages?after_id=')) {
          return jsonResponse([polledMessage]);
        }
        return null;
      });
      const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView');

      renderMessenger();
      await vi.waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());

      const main = document.querySelector('main');
      expect(main).not.toBeNull();
      const position = mockScrollPosition(main as HTMLElement, {
        scrollHeight: 1000,
        clientHeight: 500,
        scrollTop: 100,
      });
      fireEvent.scroll(main as HTMLElement);

      // 400px above the fresh end: the button appears and polling moves nothing.
      // vi.waitFor advances fake timers itself; testing-library's findBy would deadlock.
      await vi.waitFor(() => expect(screen.getByTestId('jump-to-bottom')).toBeInTheDocument());
      scrollSpy.mockClear();

      await vi.advanceTimersByTimeAsync(4000);
      await vi.waitFor(() => expect(screen.getByText('Reminder: stretch')).toBeInTheDocument());
      expect(scrollSpy).not.toHaveBeenCalled();

      // The jump is instant: scrollTop is set to the scroll height directly.
      fireEvent.click(screen.getByTestId('jump-to-bottom'));
      expect(position.top).toBe(1000);
    } finally {
      vi.useRealTimers();
    }
  });

  it('re-anchors the pinned end when the container itself resizes', async () => {
    // jsdom has no ResizeObserver: a fake captures the callback the component
    // registers, so the test can fire layout notifications directly.
    const callbacks: ResizeObserverCallback[] = [];
    class FakeResizeObserver {
      constructor(callback: ResizeObserverCallback) {
        callbacks.push(callback);
      }
      observe() {}
      unobserve() {}
      disconnect() {}
    }
    vi.stubGlobal('ResizeObserver', FakeResizeObserver);
    try {
      mockTranscriptApi();
      const scrollSpy = vi.spyOn(Element.prototype, 'scrollIntoView');

      renderMessenger();
      await waitFor(() => expect(screen.getByText('I made a workout')).toBeInTheDocument());
      scrollSpy.mockClear();

      const main = document.querySelector('main') as HTMLElement;
      const fireResize = () => {
        for (const callback of callbacks) {
          callback([], {} as ResizeObserver);
        }
      };

      // Pinned at the end (jsdom distances are zero), a container resize -
      // the finish-activity bar appearing - re-anchors the end.
      fireResize();
      expect(scrollSpy).toHaveBeenCalledWith({ behavior: 'smooth' });

      // Scrolled up beyond the threshold the same resize moves nothing.
      let top = 100;
      Object.defineProperty(main, 'scrollHeight', { get: () => 1000, configurable: true });
      Object.defineProperty(main, 'clientHeight', { get: () => 500, configurable: true });
      Object.defineProperty(main, 'scrollTop', {
        get: () => top,
        set: (value) => {
          top = value;
        },
        configurable: true,
      });
      fireEvent.scroll(main);
      await waitFor(() => expect(screen.getByTestId('jump-to-bottom')).toBeInTheDocument());
      scrollSpy.mockClear();
      fireResize();
      expect(scrollSpy).not.toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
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
    reminder_source: null,
    html: null,
  };
}

describe('buildTranscriptItems', () => {
  const now = new Date(2026, 11, 21, 10, 0, 0); // December 21, 2026 local time

  it('merges the first direct answer into its origin and skips it as a row', () => {
    const origin = fixtureMessage(1, new Date(2026, 11, 21, 9));
    const answer = {
      ...fixtureMessage(2, new Date(2026, 11, 21, 9, 1), 'outbound'),
      in_reply_to_id: 1,
    };
    const items = buildTranscriptItems([origin, answer], 'en', 'Today', 'Nothing here yet.', now);
    const rows = items.filter((item) => item.kind === 'message');
    expect(rows).toHaveLength(1);
    if (rows[0].kind === 'message') {
      expect(rows[0].message.id).toBe(1);
      expect(rows[0].answer?.id).toBe(2);
    }
  });

  it('merges the answer even when other messages arrived in between', () => {
    // the race condition: the user wrote message 3 before the answer to 1 arrived
    const origin = fixtureMessage(1, new Date(2026, 11, 21, 9));
    const inBetween = fixtureMessage(2, new Date(2026, 11, 21, 9, 0, 30));
    const answer = {
      ...fixtureMessage(3, new Date(2026, 11, 21, 9, 2), 'outbound'),
      in_reply_to_id: 1,
    };
    const items = buildTranscriptItems([origin, inBetween, answer], 'en', 'Today', 'Nothing here yet.', now);
    const rows = items.filter((item) => item.kind === 'message');
    expect(rows).toHaveLength(2);
    if (rows[0].kind === 'message') {
      expect(rows[0].message.id).toBe(1);
      expect(rows[0].answer?.id).toBe(3);
    }
    if (rows[1].kind === 'message') {
      expect(rows[1].message.id).toBe(2);
      expect(rows[1].answer).toBeNull();
    }
  });

  it('keeps outbound rows without a reply link as standalone messages', () => {
    const notification = fixtureMessage(2, new Date(2026, 11, 21, 9, 1), 'outbound');
    const items = buildTranscriptItems(
      [fixtureMessage(1, new Date(2026, 11, 21, 9)), notification],
      'en',
      'Today',
      'Nothing here yet.',
      now,
    );
    const rows = items.filter((item) => item.kind === 'message');
    expect(rows).toHaveLength(2);
    if (rows[1].kind === 'message') {
      expect(rows[1].message.id).toBe(2);
      expect(rows[1].answer).toBeNull();
    }
  });

  it('keeps an answer standalone when its origin is outside the loaded window', () => {
    const orphan = {
      ...fixtureMessage(5, new Date(2026, 11, 21, 9, 1), 'outbound'),
      in_reply_to_id: 99,
    };
    const items = buildTranscriptItems(
      [fixtureMessage(1, new Date(2026, 11, 21, 9)), orphan],
      'en',
      'Today',
      'Nothing here yet.',
      now,
    );
    const rows = items.filter((item) => item.kind === 'message');
    expect(rows).toHaveLength(2);
  });

  it('merges only the first direct answer when a fallback chain exists', () => {
    const origin = fixtureMessage(1, new Date(2026, 11, 21, 9));
    const first = {
      ...fixtureMessage(2, new Date(2026, 11, 21, 9, 1), 'outbound'),
      in_reply_to_id: 1,
    };
    const fallback = {
      ...fixtureMessage(3, new Date(2026, 11, 21, 9, 2), 'outbound'),
      in_reply_to_id: 1,
    };
    const items = buildTranscriptItems([origin, first, fallback], 'en', 'Today', 'Nothing here yet.', now);
    const rows = items.filter((item) => item.kind === 'message');
    expect(rows).toHaveLength(2);
    if (rows[0].kind === 'message') {
      expect(rows[0].answer?.id).toBe(2);
    }
    if (rows[1].kind === 'message') {
      expect(rows[1].message.id).toBe(3);
      expect(rows[1].answer).toBeNull();
    }
  });

  it('groups cross-message event children at their parent outside chronological order', () => {
    const parent = {
      ...fixtureMessage(1, new Date(2026, 11, 21, 9)),
      event_child_message_ids: [3, 4],
    };
    const unrelated = fixtureMessage(2, new Date(2026, 11, 21, 9, 10));
    const firstChild = {
      ...fixtureMessage(3, new Date(2026, 11, 21, 9, 20)),
      event_parent_message_id: 1,
    };
    const secondChild = {
      ...fixtureMessage(4, new Date(2026, 11, 21, 9, 30)),
      event_parent_message_id: 1,
    };
    const answers = [1, 3, 4].map((origin, index) => ({
      ...fixtureMessage(10 + index, new Date(2026, 11, 21, 9, 40 + index), 'outbound'),
      in_reply_to_id: origin,
    }));
    const items = buildTranscriptItems(
      [parent, unrelated, firstChild, secondChild, ...answers],
      'en',
      'Today',
      'Nothing here yet.',
      now,
    );

    const groups = items.filter((item) => item.kind === 'event-group');
    expect(groups).toHaveLength(1);
    const group = groups[0];
    if (group.kind === 'event-group') {
      expect(group.parts.map((part) => part.message.id)).toEqual([1, 3, 4]);
      expect(group.parts.map((part) => part.answer?.in_reply_to_id)).toEqual([1, 3, 4]);
    }
    const standalone = items.filter((item) => item.kind === 'message');
    expect(standalone).toHaveLength(1);
    if (standalone[0].kind === 'message') {
      expect(standalone[0].message.id).toBe(2);
    }
  });

  it('keeps a child standalone while its parent is outside the loaded window', () => {
    const child = {
      ...fixtureMessage(3, new Date(2026, 11, 21, 9, 20)),
      event_parent_message_id: 1,
    };
    const items = buildTranscriptItems([child], 'en', 'Today', 'Nothing here yet.', now);
    const rows = items.filter((item) => item.kind === 'message');
    expect(rows).toHaveLength(1);
    expect(items.some((item) => item.kind === 'event-group')).toBe(false);
  });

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
function transcriptRow(id: number, overrides: Record<string, unknown> = {}) {
  return {
    id,
    direction: 'inbound',
    body: `message ${id}`,
    sent_at: new Date(2026, 0, 1, 12, id).toISOString(),
    channel_type: 'web',
    status: 'ready',
    in_reply_to_id: null,
    source_changed_at: new Date(2026, 0, 1, 12, id).toISOString(),
    reminder_source: null,
    html: null,
    ...overrides,
  };
}

describe('useTranscript event hierarchy merges', () => {
  it('clears a stale child link when the parent no longer lists that child', async () => {
    vi.useFakeTimers();
    try {
      const parent = transcriptRow(1, { event_child_message_ids: [2] });
      const child = transcriptRow(2, { event_parent_message_id: 1 });
      const detachedParent = transcriptRow(1, {
        event_child_message_ids: [],
        source_changed_at: '2026-01-01T13:00:00.000Z',
      });
      const fetchMock = vi.spyOn(globalThis, 'fetch');
      fetchMock.mockImplementation((input) => {
        const url = String(input);
        if (url === '/api/messages') {
          return Promise.resolve(jsonResponse([child, parent]));
        }
        if (url.startsWith('/api/messages?after_id=')) {
          return Promise.resolve(jsonResponse([detachedParent]));
        }
        return Promise.resolve(jsonResponse([]));
      });

      const { result } = renderHook(() => useTranscript());
      await vi.waitFor(() => expect(result.current.loading).toBe(false));
      expect(result.current.messages.find((row) => row.id === 2)?.event_parent_message_id).toBe(1);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000);
      });

      expect(
        result.current.messages.find((row) => row.id === 2)?.event_parent_message_id ?? null,
      ).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('useTranscript islands', () => {
  function mockFetchRoutes(routes: Record<string, unknown>) {
    const fetchMock = vi.spyOn(globalThis, 'fetch');
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      for (const [prefix, payload] of Object.entries(routes)) {
        if (url.startsWith(prefix)) {
          return Promise.resolve(jsonResponse(typeof payload === 'function' ? payload() : payload));
        }
      }
      return Promise.resolve(jsonResponse([]));
    });
    return fetchMock;
  }

  it('splices an around-chunk with seam buttons on both sides when nothing collides', async () => {
    const history = [transcriptRow(1), transcriptRow(2), transcriptRow(3)];
    const chunk = [transcriptRow(101), transcriptRow(102), transcriptRow(103)];
    mockFetchRoutes({
      '/api/messages?': [],
      '/api/messages/around/102': chunk,
      '/api/messages': history,
    });

    const { result } = renderHook(() => useTranscript());
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(async () => {
      await result.current.loadAround(102);
    });

    expect(result.current.messages.map((row) => row.id)).toEqual([1, 2, 3, 101, 102, 103]);
    expect(result.current.gapsBefore.has(101)).toBe(true);
    expect(result.current.gapsAfter.has(103)).toBe(true);
  });

  it('closes the seam on sides where the chunk collides with loaded rows', async () => {
    const history = [transcriptRow(1), transcriptRow(2), transcriptRow(101), transcriptRow(102)];
    const chunk = [transcriptRow(99), transcriptRow(100), transcriptRow(101), transcriptRow(102)];
    mockFetchRoutes({
      '/api/messages?': [],
      '/api/messages/around/101': chunk,
      '/api/messages': history,
    });

    const { result } = renderHook(() => useTranscript());
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(async () => {
      await result.current.loadAround(101);
    });

    // rows are deduplicated and sorted; only the beginning is disconnected
    expect(result.current.messages.map((row) => row.id)).toEqual([1, 2, 99, 100, 101, 102]);
    expect(result.current.gapsBefore.has(99)).toBe(true);
    expect(result.current.gapsAfter.size).toBe(0);
  });

  it('drops seam markers that end up inside the merged island', async () => {
    // a first island [101..103] with a seam before 101, then a chunk [99..101]
    // that connects into it: the old seam position is interior now
    const history = [transcriptRow(1), transcriptRow(2)];
    const firstChunk = [transcriptRow(101), transcriptRow(102), transcriptRow(103)];
    const connectingChunk = [transcriptRow(99), transcriptRow(100), transcriptRow(101)];
    mockFetchRoutes({
      '/api/messages?': [],
      '/api/messages/around/102': firstChunk,
      '/api/messages/around/100': connectingChunk,
      '/api/messages': history,
    });

    const { result } = renderHook(() => useTranscript());
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(async () => {
      await result.current.loadAround(102);
    });
    expect(result.current.gapsBefore.has(101)).toBe(true);

    await act(async () => {
      await result.current.loadAround(100);
    });
    expect(result.current.gapsBefore.has(101)).toBe(false);
    // the connecting chunk's start did not collide, so the seam moved there
    expect(result.current.gapsBefore.has(99)).toBe(true);
  });

  it('closes a before-seam when the older batch reaches the start of history', async () => {
    const history = [transcriptRow(1), transcriptRow(2)];
    const chunk = [transcriptRow(101), transcriptRow(102)];
    const older = [transcriptRow(3)];
    mockFetchRoutes({
      '/api/messages?before_id=101': older,
      '/api/messages?': [],
      '/api/messages/around/101': chunk,
      '/api/messages': history,
    });

    const { result } = renderHook(() => useTranscript());
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(async () => {
      await result.current.loadAround(101);
    });
    expect(result.current.gapsBefore.has(101)).toBe(true);

    await act(async () => {
      await result.current.loadGapBefore(101);
    });
    // short batch: nothing older exists, the seam is gone
    expect(result.current.gapsBefore.size).toBe(0);
    expect(result.current.messages.map((row) => row.id)).toEqual([1, 2, 3, 101, 102]);
  });
});
