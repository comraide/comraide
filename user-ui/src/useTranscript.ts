import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchMessages, fetchMessagesAfter } from './api';
import type { TranscriptMessage } from './api';

const TRANSCRIPT_PAGE_SIZE = 30;
const POLL_INTERVAL_MS = 3000;

export interface Transcript {
  messages: TranscriptMessage[];
  loading: boolean;
  hasMore: boolean;
  loadOlder: (beforeId: number) => Promise<void>;
  trackSent: (row: TranscriptMessage) => void;
  applyEdit: (row: TranscriptMessage) => void;
  removeWithAnswers: (messageId: number) => void;
}

// Transcript list state with live polling. Rows arrive through two cursors:
// system answers and cross-channel activity come as rows newer than the id
// cursor, while rows rewritten in place (updated answers, edits from other
// channels) re-arrive through the source watermark and are merged over their
// stale copies. Deleted rows are applied locally by the action that caused
// them. The cursors live in refs so polling never goes stale between renders.
export function useTranscript(): Transcript {
  const [messages, setMessages] = useState<TranscriptMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [hasMore, setHasMore] = useState(false);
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

  useEffect(() => {
    void (async () => {
      try {
        const batch = await fetchMessages();
        trackNewest(batch);
        setMessages([...batch].reverse());
        setHasMore(batch.length === TRANSCRIPT_PAGE_SIZE);
      } finally {
        setLoading(false);
      }
    })();
  }, [trackNewest]);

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

  const loadOlder = useCallback(async (beforeId: number) => {
    const batch = await fetchMessages(beforeId);
    setMessages((current) => [...[...batch].reverse(), ...current]);
    if (batch.length < TRANSCRIPT_PAGE_SIZE) {
      setHasMore(false);
    }
  }, []);

  const trackSent = useCallback((row: TranscriptMessage) => {
    newestIdRef.current = Math.max(newestIdRef.current, row.id);
    setMessages((current) =>
      current.some((existing) => existing.id === row.id) ? current : [...current, row],
    );
  }, []);

  const applyEdit = useCallback((row: TranscriptMessage) => {
    setMessages((current) =>
      current.map((existing) =>
        existing.id === row.id ? { ...existing, body: row.body, status: row.status } : existing,
      ),
    );
  }, []);

  const removeWithAnswers = useCallback((messageId: number) => {
    // The server cascades the deletion to the system's answers; mirror it
    // locally through the reply linkage carried by the transcript rows.
    setMessages((current) =>
      current.filter((row) => row.id !== messageId && row.in_reply_to_id !== messageId),
    );
  }, []);

  return { messages, loading, hasMore, loadOlder, trackSent, applyEdit, removeWithAnswers };
}
