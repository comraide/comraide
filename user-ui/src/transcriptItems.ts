import type { TranscriptMessage } from './api';

export type TranscriptItem =
  | { kind: 'header'; key: string; label: string }
  | { kind: 'empty-today'; key: string; label: string }
  | { kind: 'message'; message: TranscriptMessage };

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

  for (const message of messages) {
    const sentAt = new Date(message.sent_at);
    const key = dayKeyOf(sentAt);
    if (key !== lastDayKey) {
      pushHeader(key, sentAt);
    }
    items.push({ kind: 'message', message });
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
