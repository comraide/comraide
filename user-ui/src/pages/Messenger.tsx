import { useCallback, useEffect, useRef, useState } from 'react';
import {
  deleteMessage,
  editMessage,
  fetchMessages,
  fetchMessagesAfter,
  sendMessage,
} from '../api';
import type { TranscriptMessage } from '../api';
import { useAuth } from '../auth';
import { useI18n } from '../i18n';

const TRANSCRIPT_PAGE_SIZE = 30;
const POLL_INTERVAL_MS = 3000;

function formatInstant(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function isTouchDevice(): boolean {
  return 'ontouchstart' in window || navigator.maxTouchPoints > 0;
}

function PencilIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" className="h-3.5 w-3.5" aria-hidden="true">
      <path d="M13.586 3.586a2 2 0 1 1 2.828 2.828l-.793.793-2.828-2.828.793-.793zM11.379 5.793 3 14.172V17h2.828l8.38-8.379-2.83-2.828z" />
    </svg>
  );
}

function TrashIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="currentColor" className="h-3.5 w-3.5" aria-hidden="true">
      <path
        fillRule="evenodd"
        d="M9 2a1 1 0 0 0-.894.553L7.382 4H4a1 1 0 0 0 0 2v10a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V6a1 1 0 1 0 0-2h-3.382l-.724-1.447A1 1 0 0 0 11 2H9zM7 8a1 1 0 0 1 2 0v6a1 1 0 1 1-2 0V8zm5-1a1 1 0 0 0-1 1v6a1 1 0 1 0 2 0V8a1 1 0 0 0-1-1z"
        clipRule="evenodd"
      />
    </svg>
  );
}

interface MessageActionsProps {
  message: TranscriptMessage;
  visible: boolean;
  confirmingDelete: boolean;
  onEdit: () => void;
  onDeleteRequest: () => void;
  onDeleteConfirm: () => void;
  onDeleteCancel: () => void;
}

function MessageActions(props: MessageActionsProps) {
  const { t } = useI18n();
  const visibility = props.visible
    ? 'opacity-100'
    : 'opacity-0 group-hover:opacity-100 focus-within:opacity-100';
  if (props.confirmingDelete) {
    return (
      <div
        onClick={(event) => event.stopPropagation()}
        className={`mt-1 flex items-center gap-2 text-[11px] transition-opacity ${visibility}`}
      >
        <span className="text-slate-300">{t('webui.delete_confirm')}</span>
        <button
          type="button"
          onClick={props.onDeleteConfirm}
          className="rounded bg-red-800/80 px-2 py-0.5 text-slate-100 hover:bg-red-700"
        >
          {t('webui.yes')}
        </button>
        <button
          type="button"
          onClick={props.onDeleteCancel}
          className="rounded border border-slate-600 px-2 py-0.5 text-slate-300 hover:bg-slate-700"
        >
          {t('webui.cancel')}
        </button>
      </div>
    );
  }
  return (
    <div
      onClick={(event) => event.stopPropagation()}
      className={`mt-1 flex items-center gap-2 transition-opacity ${visibility}`}
    >
      <button
        type="button"
        aria-label={t('webui.edit')}
        title={t('webui.edit')}
        onClick={props.onEdit}
        className="rounded p-1 text-slate-400 hover:bg-slate-700 hover:text-slate-200"
      >
        <PencilIcon />
      </button>
      <button
        type="button"
        aria-label={t('webui.delete')}
        title={t('webui.delete_title')}
        onClick={props.onDeleteRequest}
        className="rounded p-1 text-slate-400 hover:bg-slate-700 hover:text-red-300"
      >
        <TrashIcon />
      </button>
    </div>
  );
}

export function MessengerPage() {
  const { t } = useI18n();
  const { user, signOut } = useAuth();
  const [messages, setMessages] = useState<TranscriptMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [hasMore, setHasMore] = useState(false);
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
  // The poll cursors must track the newest row id and source watermark even
  // between renders.
  const newestIdRef = useRef(0);
  const watermarkRef = useRef('');

  const trackNewest = useCallback((rows: TranscriptMessage[]) => {
    for (const row of rows) {
      newestIdRef.current = Math.max(newestIdRef.current, row.id);
      if (row.source_changed_at > watermarkRef.current) {
        watermarkRef.current = row.source_changed_at;
      }
    }
  }, []);

  const loadInitial = useCallback(async () => {
    try {
      const batch = await fetchMessages();
      trackNewest(batch);
      setMessages([...batch].reverse());
      setHasMore(batch.length === TRANSCRIPT_PAGE_SIZE);
    } finally {
      setLoading(false);
    }
  }, [trackNewest]);

  useEffect(() => {
    loadInitial();
  }, [loadInitial]);

  // Live polling: system answers and activity written through other channels
  // arrive as rows newer than the id cursor, while rows rewritten in place
  // (updated answers, edits from other channels) re-arrive through the source
  // watermark and are merged over their stale copies. Deleted rows are applied
  // locally by the action that caused them.
  useEffect(() => {
    const timer = window.setInterval(() => {
      void (async () => {
        try {
          const fresh = await fetchMessagesAfter(newestIdRef.current, watermarkRef.current);
          if (fresh.length === 0) {
            return;
          }
          trackNewest(fresh);
          setMessages((current) => {
            const indexById = new Map(current.map((row, index) => [row.id, index]));
            const merged = [...current];
            for (const row of fresh) {
              const position = indexById.get(row.id);
              if (position === undefined) {
                // New rows arrive oldest first and belong at the end, in order.
                indexById.set(row.id, merged.length);
                merged.push(row);
              } else if (row.source_changed_at !== merged[position].source_changed_at) {
                merged[position] = row;
              }
            }
            return merged;
          });
        } catch {
          // A failed poll retries on the next tick; the transcript stays as is.
        }
      })();
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [trackNewest]);

  useEffect(() => {
    const container = scrollRef.current;
    if (!initialScrollDone.current && messages.length > 0) {
      bottomRef.current?.scrollIntoView();
      initialScrollDone.current = true;
    } else if (container && prependHeight.current !== null) {
      container.scrollTop += container.scrollHeight - prependHeight.current;
      prependHeight.current = null;
    }
  }, [messages]);

  const scrollToBottomSoon = useCallback(() => {
    window.setTimeout(() => bottomRef.current?.scrollIntoView({ behavior: 'smooth' }), 0);
  }, []);

  const loadOlder = useCallback(async () => {
    const oldest = messages[0];
    if (oldest === undefined) {
      return;
    }
    if (scrollRef.current) {
      prependHeight.current = scrollRef.current.scrollHeight;
    }
    const batch = await fetchMessages(oldest.id);
    setMessages((current) => [...[...batch].reverse(), ...current]);
    if (batch.length < TRANSCRIPT_PAGE_SIZE) {
      setHasMore(false);
    }
  }, [messages]);

  const submit = useCallback(async () => {
    const body = draft.trim();
    if (!body || sending) {
      return;
    }
    setSending(true);
    try {
      const sent = await sendMessage(body);
      newestIdRef.current = Math.max(newestIdRef.current, sent.id);
      setMessages((current) =>
        current.some((row) => row.id === sent.id) ? current : [...current, sent],
      );
      setDraft('');
      scrollToBottomSoon();
    } finally {
      setSending(false);
    }
  }, [draft, sending, scrollToBottomSoon]);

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
      setMessages((current) =>
        current.map((row) =>
          row.id === updated.id ? { ...row, body: updated.body, status: updated.status } : row,
        ),
      );
      setEditingId(null);
    } catch {
      // The edit box stays open so the text is not lost; the user can retry.
    }
  }, [editingId, editDraft]);

  const confirmDelete = useCallback(async (message: TranscriptMessage) => {
    try {
      await deleteMessage(message.id);
      // The server cascades the deletion to the system's answers; mirror it
      // locally through the reply linkage carried by the transcript rows.
      setMessages((current) =>
        current.filter(
          (row) => row.id !== message.id && row.in_reply_to_id !== message.id,
        ),
      );
      setConfirmingDeleteId(null);
      setActiveId(null);
    } catch {
      setConfirmingDeleteId(null);
    }
  }, []);

  const toggleActive = useCallback((message: TranscriptMessage) => {
    if (!isTouchDevice() || message.direction !== 'inbound') {
      return;
    }
    setActiveId((current) => (current === message.id ? null : message.id));
    setConfirmingDeleteId(null);
  }, []);

  const displayName =
    user && (user.first_name ?? user.username ?? `#${user.id}`);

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
      <main
        ref={scrollRef}
        className="mx-auto flex min-h-0 w-full max-w-2xl flex-1 flex-col overflow-y-auto px-4 py-6"
      >
        {loading && <p className="text-center text-sm text-slate-500">{t('webui.loading')}</p>}
        {!loading && messages.length === 0 && (
          <p className="mt-20 text-center text-sm text-slate-500">{t('webui.empty_transcript')}</p>
        )}
        {!loading && messages.length > 0 && hasMore && (
          <button
            type="button"
            onClick={() => void loadOlder()}
            className="mx-auto mb-4 rounded-md border border-slate-700 px-3 py-1 text-xs text-slate-400 hover:bg-slate-800"
          >
            {t('webui.load_older')}
          </button>
        )}
        <div className="flex flex-col gap-2">
          {messages.map((message) => {
            const inbound = message.direction === 'inbound';
            return (
              <div
                key={message.id}
                onClick={() => toggleActive(message)}
                className={`group max-w-[80%] rounded-2xl px-4 py-2 ${
                  inbound
                    ? 'self-end bg-emerald-900/60 text-slate-100'
                    : 'self-start bg-slate-800 text-slate-200'
                }`}
              >
                {editingId === message.id ? (
                  <div onClick={(event) => event.stopPropagation()} className="flex flex-col gap-2">
                    <textarea
                      value={editDraft}
                      onChange={(event) => setEditDraft(event.target.value)}
                      rows={3}
                      className="w-full resize-y rounded-md border border-slate-600 bg-slate-900 px-2 py-1 text-sm text-slate-100 focus:border-emerald-500 focus:outline-none"
                    />
                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => setEditingId(null)}
                        className="rounded-md border border-slate-600 px-2 py-1 text-xs text-slate-300 hover:bg-slate-700"
                      >
                        {t('webui.cancel')}
                      </button>
                      <button
                        type="button"
                        onClick={() => void saveEdit()}
                        disabled={!editDraft.trim()}
                        className="rounded-md bg-emerald-700 px-2 py-1 text-xs text-slate-100 hover:bg-emerald-600 disabled:opacity-50"
                      >
                        {t('webui.save')}
                      </button>
                    </div>
                  </div>
                ) : (
                  <>
                    <p className="whitespace-pre-wrap text-sm">{message.body}</p>
                    <p className="mt-1 text-right text-[10px] text-slate-400">
                      {formatInstant(message.sent_at)}
                    </p>
                    {inbound && (
                      <MessageActions
                        message={message}
                        visible={activeId === message.id}
                        confirmingDelete={confirmingDeleteId === message.id}
                        onEdit={() => startEdit(message)}
                        onDeleteRequest={() => setConfirmingDeleteId(message.id)}
                        onDeleteConfirm={() => void confirmDelete(message)}
                        onDeleteCancel={() => setConfirmingDeleteId(null)}
                      />
                    )}
                  </>
                )}
              </div>
            );
          })}
        </div>
        <div ref={bottomRef} />
      </main>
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
              if (event.key === 'Enter' && !event.shiftKey) {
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
            disabled={!draft.trim() || sending}
            className="rounded-xl bg-emerald-700 px-4 py-2 text-sm font-medium text-slate-100 hover:bg-emerald-600 disabled:opacity-50"
          >
            {t('webui.send')}
          </button>
        </form>
      </footer>
    </div>
  );
}
