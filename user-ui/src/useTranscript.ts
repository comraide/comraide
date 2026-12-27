import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchMessages, fetchMessagesAfter, fetchMessagesAround } from './api';
import type { TranscriptMessage } from './api';

const TRANSCRIPT_PAGE_SIZE = 30;
const POLL_INTERVAL_MS = 3000;

export interface Transcript {
  messages: TranscriptMessage[];
  loading: boolean;
  hasMore: boolean;
  gapsBefore: ReadonlySet<number>;
  gapsAfter: ReadonlySet<number>;
  loadOlder: () => Promise<void>;
  loadAround: (messageId: number) => Promise<void>;
  loadGapBefore: (messageId: number) => Promise<void>;
  loadGapAfter: (messageId: number) => Promise<void>;
  trackSent: (row: TranscriptMessage) => void;
  applyEdit: (row: TranscriptMessage) => void;
  removeWithAnswers: (messageId: number) => void;
}

// Rows keyed by id and ordered by it: the identity column is the chronological
// order across channels. Incoming rows overwrite copies when their source
// watermark, processing state or server-derived event grouping moved.
function sameChildIds(left: number[] | null | undefined, right: number[] | null | undefined): boolean {
  if (!Array.isArray(left) || !Array.isArray(right)) {
    return !Array.isArray(left) && !Array.isArray(right);
  }
  return left.length === right.length && left.every((id, index) => id === right[index]);
}

function rowChanged(existing: TranscriptMessage, incoming: TranscriptMessage): boolean {
  return (
    existing.source_changed_at !== incoming.source_changed_at ||
    existing.body !== incoming.body ||
    existing.status !== incoming.status ||
    (existing.event_parent_message_id ?? null) !== (incoming.event_parent_message_id ?? null) ||
    !sameChildIds(existing.event_child_message_ids, incoming.event_child_message_ids)
  );
}

function isFeedAnchor(row: TranscriptMessage): boolean {
  return (row.event_parent_message_id ?? null) === null;
}

function anchorIds(rows: TranscriptMessage[]): number[] {
  return rows.filter(isFeedAnchor).map((row) => row.id);
}

function mergeRows(
  current: TranscriptMessage[],
  incoming: TranscriptMessage[],
): TranscriptMessage[] {
  const byId = new Map(current.map((row) => [row.id, row]));
  for (const row of incoming) {
    const existing = byId.get(row.id);
    if (existing === undefined || rowChanged(existing, row)) {
      byId.set(row.id, row);
    }
  }
  for (const parent of incoming) {
    if (!Array.isArray(parent.event_child_message_ids)) {
      continue;
    }
    const attached = new Set(parent.event_child_message_ids);
    for (const row of [...byId.values()]) {
      if ((row.event_parent_message_id ?? null) === parent.id && !attached.has(row.id)) {
        byId.set(row.id, { ...row, event_parent_message_id: null });
      }
    }
  }
  return [...byId.values()].sort((a, b) => a.id - b.id);
}

// Transcript list state with live polling and disconnected-island splicing.
// Rows arrive through two cursors: system answers and cross-channel activity
// come as rows newer than the id cursor, while rows rewritten in place (updated
// answers, edits from other channels) re-arrive through the source watermark
// and are merged over their stale copies. Jumping to a reply reference far
// outside the loaded window splices an island into the middle; the seam
// positions are tracked in gapsBefore/gapsAfter so the interface can offer
// directional load-more buttons, and overlaps close the seams they connect.
export function useTranscript(): Transcript {
  const [messages, setMessages] = useState<TranscriptMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [hasMore, setHasMore] = useState(false);
  const [gapsBefore, setGapsBefore] = useState<ReadonlySet<number>>(new Set());
  const [gapsAfter, setGapsAfter] = useState<ReadonlySet<number>>(new Set());
  const newestIdRef = useRef(0);
  const oldestAnchorIdRef = useRef(0);
  const watermarkRef = useRef('');
  const messagesRef = useRef<TranscriptMessage[]>([]);

  useEffect(() => {
    messagesRef.current = messages;
  }, [messages]);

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
        const anchors = anchorIds(batch);
        if (anchors.length > 0) {
          oldestAnchorIdRef.current = Math.min(...anchors);
        }
        setMessages([...batch].reverse());
        setHasMore(anchors.length === TRANSCRIPT_PAGE_SIZE);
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
          setMessages((current) => mergeRows(current, fresh));
        } catch {
          // A failed poll retries on the next tick; the transcript stays as is.
        }
      })();
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [trackNewest]);

  const loadOlder = useCallback(async () => {
    const beforeId = oldestAnchorIdRef.current;
    if (beforeId === 0) {
      return;
    }
    const batch = await fetchMessages(beforeId);
    const anchors = anchorIds(batch);
    if (anchors.length > 0) {
      oldestAnchorIdRef.current = Math.min(...anchors);
    }
    setMessages((current) => mergeRows(current, [...batch].reverse()));
    if (anchors.length < TRANSCRIPT_PAGE_SIZE) {
      setHasMore(false);
    }
  }, []);

  const loadAround = useCallback(
    async (messageId: number) => {
      const chunk = await fetchMessagesAround(messageId);
      if (chunk.length === 0) {
        return;
      }
      trackNewest(chunk);
      // Collision rule: the island endpoints already being loaded means the
      // parts of the history connect on that side, so no seam button appears
      // there; overlaps inside the merged range lose their seam markers
      // because they no longer sit on a boundary.
      const existingIds = new Set(messagesRef.current.map((row) => row.id));
      const first = chunk[0];
      const last = chunk[chunk.length - 1];
      const firstCollision = existingIds.has(first.id);
      const lastCollision = existingIds.has(last.id);
      setMessages((current) => mergeRows(current, chunk));
      setGapsBefore((current) => {
        const next = new Set([...current].filter((id) => id < first.id || id > last.id));
        if (!firstCollision) {
          next.add(first.id);
        }
        return next;
      });
      setGapsAfter((current) => {
        const next = new Set([...current].filter((id) => id < first.id || id > last.id));
        if (!lastCollision) {
          next.add(last.id);
        }
        return next;
      });
    },
    [trackNewest],
  );

  const loadGapBefore = useCallback(async (messageId: number) => {
    // Rows immediately older than the seam extend the island contiguously by
    // construction. The seam closes when they overlap the next-older part or
    // when the short batch proves the start of the history; otherwise it
    // travels up to the batch's oldest row.
    const batch = await fetchMessages(messageId);
    const rows = [...batch].reverse();
    if (rows.length > 0) {
      trackNewest(rows);
      setMessages((current) => mergeRows(current, rows));
    }
    setGapsBefore((current) => {
      const next = new Set(current);
      next.delete(messageId);
      const existingIds = new Set(messagesRef.current.map((row) => row.id));
      const overlaps = rows.some((row) => existingIds.has(row.id) && row.id < messageId);
      if (!overlaps && rows.length === TRANSCRIPT_PAGE_SIZE && rows.length > 0) {
        next.add(rows[0].id);
      }
      return next;
    });
  }, [trackNewest]);

  const loadGapAfter = useCallback(async (messageId: number) => {
    const rows = await fetchMessagesAfter(messageId, '');
    const fresh = rows.filter((row) => row.id > messageId);
    if (fresh.length > 0) {
      trackNewest(fresh);
      setMessages((current) => mergeRows(current, fresh));
    }
    setGapsAfter((current) => {
      const next = new Set(current);
      next.delete(messageId);
      const existingIds = new Set(messagesRef.current.map((row) => row.id));
      const overlaps = fresh.some((row) => existingIds.has(row.id) && row.id > messageId);
      if (!overlaps && fresh.length === TRANSCRIPT_PAGE_SIZE) {
        next.add(fresh[fresh.length - 1].id);
      }
      return next;
    });
  }, [trackNewest]);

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

  return {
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
  };
}
