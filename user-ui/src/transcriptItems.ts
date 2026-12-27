import type { TranscriptMessage } from './api';

export interface GroupedMessagePart {
  message: TranscriptMessage;
  answer: TranscriptMessage | null;
}

export type TranscriptItem =
  | { kind: 'header'; key: string; label: string }
  | { kind: 'empty-today'; key: string; label: string }
  | { kind: 'message'; message: TranscriptMessage; answer: TranscriptMessage | null }
  | {
      kind: 'event-group';
      key: string;
      message: TranscriptMessage;
      parts: GroupedMessagePart[];
    };

function dayKeyOf(date: Date): string {
  return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
}

function formatDay(date: Date, locale: string, currentYear: number): string {
  const options: Intl.DateTimeFormatOptions = {
    weekday: 'short',
    day: 'numeric',
    month: 'long',
  };
  if (date.getFullYear() !== currentYear) {
    options.year = 'numeric';
  }
  return new Intl.DateTimeFormat(locale, options).format(date);
}

// Interleaves day-boundary headers into the transcript for rendering. Days
// are calendar days in the viewer's local timezone. A header appears wherever
// the day changes between consecutive messages, labeled in the interface
// locale; the header for the current day is prefixed with the localized
// Today. A trailing Today header is always appended when nothing was written
// today yet, so the composer context is visible before the first message.
export function buildTranscriptItems(
  messages: TranscriptMessage[],
  locale: string,
  todayLabel: string,
  emptyTodayLabel: string,
  now: Date = new Date(),
): TranscriptItem[] {
  const todayKey = dayKeyOf(now);
  const items: TranscriptItem[] = [];
  let lastDayKey: string | null = null;

  const pushHeader = (dayKey: string, date: Date) => {
    const formatted = formatDay(date, locale, now.getFullYear());
    const label = dayKey === todayKey ? `${todayLabel}, ${formatted}` : formatted;
    items.push({ kind: 'header', key: `day-${dayKey}`, label });
    lastDayKey = dayKey;
  };

  // Direct answers (outbound rows replying to an inbound message) do not
  // render as separate bubbles: the first one merges into its origin message
  // as the bottom half of one composite block, wherever chronology placed it.
  // Answers whose origin is outside the loaded window, and the rare fallback
  // chain answers beyond the first, keep rendering as standalone rows.
  const inboundIds = new Set(
    messages.filter((message) => message.direction === 'inbound').map((message) => message.id),
  );
  const firstAnswerByOrigin = new Map<number, TranscriptMessage>();
  for (const message of messages) {
    if (
      message.direction === 'outbound' &&
      message.in_reply_to_id !== null &&
      inboundIds.has(message.in_reply_to_id) &&
      !firstAnswerByOrigin.has(message.in_reply_to_id)
    ) {
      firstAnswerByOrigin.set(message.in_reply_to_id, message);
    }
  }
  const mergedAnswerIds = new Set(
    [...firstAnswerByOrigin.values()].map((answer) => answer.id),
  );

  const messagesById = new Map(messages.map((message) => [message.id, message]));
  const parentByChild = new Map<number, number>();
  for (const message of messages) {
    const parentId = message.event_parent_message_id ?? null;
    const parent = parentId === null ? undefined : messagesById.get(parentId);
    if (
      message.direction === 'inbound' &&
      parentId !== null &&
      parentId < message.id &&
      parent?.direction === 'inbound'
    ) {
      parentByChild.set(message.id, parentId);
    }
  }
  const rootOf = (messageId: number): number => {
    let current = messageId;
    const seen = new Set<number>();
    while (parentByChild.has(current) && !seen.has(current)) {
      seen.add(current);
      current = parentByChild.get(current) as number;
    }
    return current;
  };
  const membersByRoot = new Map<number, TranscriptMessage[]>();
  for (const message of messages) {
    if (message.direction !== 'inbound') {
      continue;
    }
    const root = rootOf(message.id);
    const members = membersByRoot.get(root) ?? [];
    members.push(message);
    membersByRoot.set(root, members);
  }
  const groupsByRoot = new Map(
    [...membersByRoot.entries()]
      .map(([root, members]) => [
        root,
        [...members].sort((left, right) => left.id - right.id),
      ] as const)
      .filter(([, members]) => members.length > 1),
  );
  const groupedChildIds = new Set<number>();
  for (const [root, members] of groupsByRoot) {
    for (const member of members) {
      if (member.id !== root) {
        groupedChildIds.add(member.id);
      }
    }
  }

  for (const message of messages) {
    if (mergedAnswerIds.has(message.id) || groupedChildIds.has(message.id)) {
      continue;
    }
    const sentAt = new Date(message.sent_at);
    const key = dayKeyOf(sentAt);
    if (key !== lastDayKey) {
      pushHeader(key, sentAt);
    }
    const groupMembers = groupsByRoot.get(message.id);
    if (groupMembers !== undefined) {
      items.push({
        kind: 'event-group',
        key: `event-group-${message.id}`,
        message,
        parts: groupMembers.map((member) => ({
          message: member,
          answer: firstAnswerByOrigin.get(member.id) ?? null,
        })),
      });
      continue;
    }
    const answer =
      message.direction === 'inbound' ? (firstAnswerByOrigin.get(message.id) ?? null) : null;
    items.push({ kind: 'message', message, answer });
  }
  if (lastDayKey !== todayKey) {
    pushHeader(todayKey, now);
    if (messages.length > 0) {
      // A day-level invite once there is older history: the fully empty
      // transcript already carries its own prominent empty-state hint.
      items.push({ kind: 'empty-today', key: 'empty-today', label: emptyTodayLabel });
    }
  }
  return items;
}
