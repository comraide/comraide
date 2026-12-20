import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchMessages } from '../api';
import type { TranscriptMessage } from '../api';
import { useAuth } from '../auth';
import { useI18n } from '../i18n';

const TRANSCRIPT_PAGE_SIZE = 30;

function formatInstant(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    day: 'numeric',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function MessengerPage() {
  const { t } = useI18n();
  const { user, signOut } = useAuth();
  const [messages, setMessages] = useState<TranscriptMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [hasMore, setHasMore] = useState(false);
  const bottomRef = useRef<HTMLDivElement>(null);
  const scrollRef = useRef<HTMLElement>(null);
  const initialScrollDone = useRef(false);
  const prependHeight = useRef<number | null>(null);

  const loadInitial = useCallback(async () => {
    try {
      const batch = await fetchMessages();
      setMessages([...batch].reverse());
      setHasMore(batch.length === TRANSCRIPT_PAGE_SIZE);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadInitial();
  }, [loadInitial]);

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

  const displayName =
    user && (user.first_name ?? user.username ?? `#${user.id}`);

  return (
    <div className="flex min-h-screen flex-col bg-slate-950">
      <header className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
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
      <main ref={scrollRef} className="mx-auto flex w-full max-w-2xl flex-1 flex-col overflow-y-auto px-4 py-6">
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
          {messages.map((message) => (
            <div
              key={message.id}
              className={`max-w-[80%] rounded-2xl px-4 py-2 ${
                message.direction === 'inbound'
                  ? 'self-end bg-emerald-900/60 text-slate-100'
                  : 'self-start bg-slate-800 text-slate-200'
              }`}
            >
              <p className="whitespace-pre-wrap text-sm">{message.body}</p>
              <p className="mt-1 text-right text-[10px] text-slate-400">
                {formatInstant(message.sent_at)}
              </p>
            </div>
          ))}
        </div>
        <div ref={bottomRef} />
      </main>
    </div>
  );
}
