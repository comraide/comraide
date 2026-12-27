import { Fragment, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { deleteMessage, editMessage, sendMessage } from '../api';
import type { TranscriptMessage } from '../api';
import { useAuth } from '../auth';
import { EventGroupBubble, MessageBubble } from '../components/MessageBubble';
import { useI18n } from '../i18n';
import { useTranscript } from '../useTranscript';
import { useOngoingEvent } from '../useOngoingEvent';
import { buildTranscriptItems } from '../transcriptItems';

function isTouchDevice(): boolean {
  return 'ontouchstart' in window || navigator.maxTouchPoints > 0;
}

// The distance from the fresh end within which the user counts as being at
// the bottom: auto-scroll pinning holds and the jump button stays hidden.
const AT_BOTTOM_THRESHOLD_PX = 16;

export function MessengerPage() {
  const { t, locale } = useI18n();
  const { user, signOut } = useAuth();
  const {
    messages,
    loading,
    hasMore,
    gapsBefore,
    gapsAfter,
    loadOlder,
    loadAround,
    loadGapBefore,
    loadGapAfter,
    trackSent,
    applyEdit,
    removeWithAnswers,
  } = useTranscript();
  const { finishLabel, finishing, finish } = useOngoingEvent();
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState('');
  const [confirmingDeleteId, setConfirmingDeleteId] = useState<number | null>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLElement>(null);
  const initialScrollDone = useRef(false);
  const prependHeight = useRef<number | null>(null);
  // Pinned-to-bottom tracking: the ref feeds the scroll effects without a
  // render round-trip, the state drives the jump button visibility. Both share
  // the 16px threshold - within it the user counts as being at the fresh end.
  const atBottomRef = useRef(true);
  const [atBottom, setAtBottom] = useState(true);

  const handleScroll = useCallback(() => {
    const container = scrollRef.current;
    if (!container) {
      return;
    }
    const distance = container.scrollHeight - container.scrollTop - container.clientHeight;
    atBottomRef.current = distance <= AT_BOTTOM_THRESHOLD_PX;
    setAtBottom(atBottomRef.current);
  }, []);

  // Scroll adjustments run before paint so neither the pinning nor the
  // prepend restore ever flashes a wrong frame.
  useLayoutEffect(() => {
    const container = scrollRef.current;
    if (!initialScrollDone.current && messages.length > 0) {
      bottomRef.current?.scrollIntoView();
      initialScrollDone.current = true;
    } else if (container && prependHeight.current !== null) {
      container.scrollTop += container.scrollHeight - prependHeight.current;
      prependHeight.current = null;
    } else if (container && atBottomRef.current) {
      // While the user rests at the fresh end the list stays pinned: newly
      // sent or polled messages keep the end in view. Scrolling up beyond the
      // threshold lifts the pin and arriving messages stop moving the list.
      bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
    }
  }, [messages]);

  // Layout-driven pinning: the finish-activity bar appearing or disappearing
  // and window resizing change the scroll container's own box without any
  // transcript change, so the messages effect above never fires for them -
  // yet a shrink hides the freshly pinned end behind the new chrome. While
  // the pin holds, container resizes re-anchor the end as well.
  useEffect(() => {
    const container = scrollRef.current;
    if (!container || typeof ResizeObserver === 'undefined') {
      return;
    }
    const observer = new ResizeObserver(() => {
      if (atBottomRef.current) {
        bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
      }
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  const jumpToBottom = useCallback(() => {
    const container = scrollRef.current;
    if (container) {
      container.scrollTop = container.scrollHeight;
    }
  }, []);

  const [pendingScrollId, setPendingScrollId] = useState<number | null>(null);

  const handleReplyClick = useCallback(
    async (sourceId: number) => {
      if (!messages.some((row) => row.id === sourceId)) {
        try {
          await loadAround(sourceId);
        } catch {
          // A missing or unreachable source simply does not jump.
          return;
        }
      }
      setPendingScrollId(sourceId);
    },
    [messages, loadAround],
  );

  // The jump lands after the render that carries the target row: splice
  // inserts resolve through one state round-trip before the element exists.
  useEffect(() => {
    if (pendingScrollId === null) {
      return;
    }
    const container = scrollRef.current;
    const element = container?.querySelector(`[data-message-id="${pendingScrollId}"]`);
    if (!container || !element) {
      return;
    }
    element.scrollIntoView({ behavior: 'smooth', block: 'center' });
    setPendingScrollId(null);
    // The blink waits for the scrolling to settle: a far jump animates long
    // enough that an immediate blink would be over before the row arrives in
    // view. Scrolling counts as finished once no scroll events have fired for
    // a beat; when no scrolling is needed at all, the initial quiet timer
    // fires the blink on its own. No cleanup on purpose: the scheduling is
    // fire-once per jump and survives unrelated transcript updates that re-run
    // this effect, while the leftover listener detaches itself when it fires.
    const blink = () => {
      container.removeEventListener('scroll', onScroll);
      element.classList.add('message-blink');
      window.setTimeout(() => element.classList.remove('message-blink'), 550);
    };
    const onScroll = () => {
      window.clearTimeout(settled);
      settled = window.setTimeout(blink, 150);
    };
    let settled = window.setTimeout(blink, 150);
    container.addEventListener('scroll', onScroll);
  }, [pendingScrollId, messages]);

  const handleLoadOlder = useCallback(async () => {
    if (messages.length === 0) {
      return;
    }
    if (scrollRef.current) {
      prependHeight.current = scrollRef.current.scrollHeight;
    }
    await loadOlder();
  }, [messages, loadOlder]);

  const submit = useCallback(async () => {
    const body = draft.trim();
    if (!body || sending) {
      return;
    }
    setSending(true);
    try {
      const sent = await sendMessage(body);
      trackSent(sent);
      setDraft('');
    } finally {
      setSending(false);
    }
  }, [draft, sending, trackSent]);

  const startEdit = useCallback((message: TranscriptMessage) => {
    setEditingId(message.id);
    setEditDraft(message.body);
    setConfirmingDeleteId(null);
  }, []);

  const saveEdit = useCallback(async () => {
    if (editingId === null) {
      return;
    }
    const body = editDraft.trim();
    if (!body) {
      return;
    }
    try {
      const updated = await editMessage(editingId, body);
      applyEdit(updated);
      setEditingId(null);
    } catch {
      // The edit box stays open so the text is not lost; the user can retry.
    }
  }, [editingId, editDraft, applyEdit]);

  const confirmDelete = useCallback(
    async (message: TranscriptMessage) => {
      try {
        await deleteMessage(message.id);
        removeWithAnswers(message.id);
        setConfirmingDeleteId(null);
        setActiveId(null);
      } catch {
        setConfirmingDeleteId(null);
      }
    },
    [removeWithAnswers],
  );

  const toggleActive = useCallback((message: TranscriptMessage) => {
    if (!isTouchDevice()) {
      return;
    }
    setActiveId((current) => (current === message.id ? null : message.id));
    setConfirmingDeleteId(null);
  }, []);

  const displayName =
    user && (user.first_name ?? user.username ?? `#${user.id}`);

  const items = buildTranscriptItems(messages, locale, t('webui.today'), t('webui.empty_today'));

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-slate-950">
      <header className="flex shrink-0 items-center justify-between border-b border-slate-800 px-4 py-3">
        <div className="flex items-center gap-2">
          <img src="/logo.png" alt="" className="h-7 w-7" />
          <h1 className="text-lg font-semibold text-slate-100">{t('webui.app_title')}</h1>
        </div>
        <div className="flex items-center gap-3">
          <span className="text-sm text-slate-400">{displayName}</span>
          <button
            type="button"
            onClick={() => void signOut()}
            className="rounded-md border border-slate-700 px-3 py-1 text-sm text-slate-300 hover:bg-slate-800"
          >
            {t('webui.sign_out')}
          </button>
        </div>
      </header>
      <div className="relative mx-auto flex min-h-0 w-full max-w-2xl flex-1 flex-col">
      <main
        ref={scrollRef}
        onScroll={handleScroll}
        className="flex min-h-0 flex-1 flex-col overflow-y-auto px-4 py-6"
      >
        {/* mt-auto anchors sparse content to the bottom, messenger-style; once the
            transcript overflows, the margin collapses and scrolling is unaffected. */}
        <div className="mt-auto flex flex-col">
        {loading && <p className="text-center text-sm text-slate-500">{t('webui.loading')}</p>}
        {!loading && messages.length === 0 && (
          <p className="mb-6 text-center text-sm text-slate-500">{t('webui.empty_transcript')}</p>
        )}
        {/* When a spliced island starts the list, its own seam button already
            covers this exact load, so the top button would duplicate it. */}
        {!loading && messages.length > 0 && hasMore && !gapsBefore.has(messages[0].id) && (
          <button
            type="button"
            onClick={() => void handleLoadOlder()}
            className="mx-auto mb-4 rounded-md border border-slate-700 px-3 py-1 text-xs text-slate-400 hover:bg-slate-800"
          >
            {t('webui.load_older')}
          </button>
        )}
        {!loading && (
          <div className="flex flex-col gap-5">
            {items.map((item) =>
              item.kind === 'header' ? (
                <div
                  key={item.key}
                  className="mt-8 mb-4 flex items-center gap-3 first:mt-0"
                  data-testid="day-header"
                >
                  <div className="h-px flex-1 bg-slate-800" />
                  <span className="text-xl font-semibold text-slate-400">{item.label}</span>
                  <div className="h-px flex-1 bg-slate-800" />
                </div>
              ) : item.kind === 'empty-today' ? (
                <p key={item.key} className="mt-2 text-center text-sm text-slate-500">
                  {item.label}
                </p>
              ) : (
                <Fragment key={item.message.id}>
                  {gapsBefore.has(item.message.id) && (
                    <button
                      type="button"
                      data-testid="load-gap-before"
                      onClick={() => void loadGapBefore(item.message.id)}
                      className="mx-auto my-1 rounded-md border border-slate-700 px-3 py-1 text-xs text-slate-400 hover:bg-slate-800"
                    >
                      {t('webui.load_more')}
                    </button>
                  )}
                  {item.kind === 'event-group' ? (
                    <EventGroupBubble
                      parts={item.parts}
                      editingId={editingId}
                      editDraft={editDraft}
                      activeId={activeId}
                      confirmingDeleteId={confirmingDeleteId}
                      onToggleActive={toggleActive}
                      onEditDraftChange={setEditDraft}
                      onEditStart={startEdit}
                      onEditCancel={() => setEditingId(null)}
                      onEditSave={() => void saveEdit()}
                      onDeleteRequest={(message) => setConfirmingDeleteId(message.id)}
                      onDeleteConfirm={(message) => void confirmDelete(message)}
                      onDeleteCancel={() => setConfirmingDeleteId(null)}
                    />
                  ) : (
                    <MessageBubble
                      message={item.message}
                      answer={item.answer}
                      editing={editingId === item.message.id}
                      editDraft={editDraft}
                      active={activeId === item.message.id}
                      confirmingDelete={confirmingDeleteId === item.message.id}
                      onToggleActive={() => toggleActive(item.message)}
                      onEditDraftChange={setEditDraft}
                      onEditStart={() => startEdit(item.message)}
                      onEditCancel={() => setEditingId(null)}
                      onEditSave={() => void saveEdit()}
                      onDeleteRequest={() => setConfirmingDeleteId(item.message.id)}
                      onDeleteConfirm={() => void confirmDelete(item.message)}
                      onDeleteCancel={() => setConfirmingDeleteId(null)}
                      onReplyClick={(sourceId) => void handleReplyClick(sourceId)}
                    />
                  )}
                  {gapsAfter.has(item.message.id) && (
                    <button
                      type="button"
                      data-testid="load-gap-after"
                      onClick={() => void loadGapAfter(item.message.id)}
                      className="mx-auto my-1 rounded-md border border-slate-700 px-3 py-1 text-xs text-slate-400 hover:bg-slate-800"
                    >
                      {t('webui.load_more')}
                    </button>
                  )}
                </Fragment>
              ),
            )}
          </div>
        )}
        <div ref={bottomRef} />
        </div>
      </main>
      {!atBottom && (
        <button
          type="button"
          data-testid="jump-to-bottom"
          aria-label={t('webui.jump_to_bottom')}
          title={t('webui.jump_to_bottom')}
          onClick={jumpToBottom}
          className="absolute right-6 bottom-4 z-10 flex h-10 w-10 items-center justify-center rounded-full bg-slate-700/60 text-slate-200 shadow-lg backdrop-blur-sm transition-colors hover:bg-slate-600/80"
        >
          <svg viewBox="0 0 20 20" fill="currentColor" className="h-5 w-5" aria-hidden="true">
            <path d="M10 3a1 1 0 0 1 1 1v9.59l3.3-3.3a1 1 0 1 1 1.4 1.42l-5 5a1 1 0 0 1-1.4 0l-5-5a1 1 0 1 1 1.4-1.42l3.3 3.3V4a1 1 0 0 1 1-1z" />
          </svg>
        </button>
      )}
      </div>
      {finishLabel !== null && (
        <div className="shrink-0 border-t border-slate-800 px-4 pt-3">
          <button
            type="button"
            data-testid="finish-ongoing"
            disabled={finishing}
            onClick={() => void finish()}
            className="mx-auto block w-full max-w-2xl rounded-xl bg-emerald-800 px-4 py-2.5 text-sm font-semibold text-slate-100 hover:bg-emerald-700 disabled:opacity-50"
          >
            {finishLabel}
          </button>
        </div>
      )}
      <footer className="shrink-0 border-t border-slate-800 px-4 py-3">
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
          className="mx-auto flex w-full max-w-2xl items-end gap-2"
        >
          <textarea
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              // Bare Enter writes a newline; sending is deliberate, Ctrl+Enter
              // (Cmd+Enter on macOS) only.
              if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
                event.preventDefault();
                void submit();
              }
            }}
            rows={2}
            placeholder={t('webui.compose_placeholder')}
            className="flex-1 resize-none rounded-xl border border-slate-700 bg-slate-900 px-3 py-2 text-sm text-slate-100 placeholder-slate-500 focus:border-emerald-500 focus:outline-none"
          />
          <button
            type="submit"
            aria-label={t('webui.send')}
            title={t('webui.send')}
            disabled={!draft.trim() || sending}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-emerald-700 text-slate-100 hover:bg-emerald-600 disabled:opacity-50"
          >
            <svg viewBox="0 0 24 24" fill="currentColor" className="h-5 w-5" aria-hidden="true">
              <path d="M3.4 20.4 20.85 12 3.4 3.6l-.01 6.53L14 12 3.39 13.87z" />
            </svg>
          </button>
        </form>
      </footer>
    </div>
  );
}
