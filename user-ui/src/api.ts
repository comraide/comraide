export interface UiStrings {
  locale: string;
  strings: Record<string, string>;
}

export interface UserInfo {
  id: number;
  username: string | null;
  first_name: string | null;
  last_name: string | null;
  locale: string;
}

export interface ReminderSource {
  id: number;
  body: string;
}

export interface TranscriptMessage {
  id: number;
  direction: string;
  body: string;
  sent_at: string;
  channel_type: string;
  status: string;
  in_reply_to_id: number | null;
  source_changed_at: string;
  reminder_source: ReminderSource | null;
  html: string | null;
  event_parent_message_id?: number | null;
  event_child_message_ids?: number[] | null;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    credentials: 'same-origin',
    headers: { 'content-type': 'application/json' },
    ...init,
  });
  if (!response.ok) {
    throw Object.assign(new Error(`request failed: ${response.status}`), {
      status: response.status,
    });
  }
  return (await response.json()) as T;
}

export function fetchUiStrings(): Promise<UiStrings> {
  return request<UiStrings>('/api/i18n');
}

export function fetchMe(): Promise<UserInfo> {
  return request<UserInfo>('/api/auth/me');
}

export async function signOut(): Promise<void> {
  await fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin' });
}

export function fetchMessages(beforeId?: number): Promise<TranscriptMessage[]> {
  const query = beforeId === undefined ? '' : `?before_id=${beforeId}`;
  return request<TranscriptMessage[]>(`/api/messages${query}`);
}

export function fetchMessagesAfter(
  afterId: number,
  changedSince: string,
): Promise<TranscriptMessage[]> {
  const watermark = changedSince === '' ? '' : `&changed_since=${encodeURIComponent(changedSince)}`;
  return request<TranscriptMessage[]>(`/api/messages?after_id=${afterId}${watermark}`);
}

export function sendMessage(body: string): Promise<TranscriptMessage> {
  return request<TranscriptMessage>('/api/messages', {
    method: 'POST',
    body: JSON.stringify({ body }),
  });
}

export function editMessage(id: number, body: string): Promise<TranscriptMessage> {
  return request<TranscriptMessage>(`/api/messages/${id}`, {
    method: 'PUT',
    body: JSON.stringify({ body }),
  });
}

export async function deleteMessage(id: number): Promise<void> {
  const response = await fetch(`/api/messages/${id}`, {
    method: 'DELETE',
    credentials: 'same-origin',
  });
  if (!response.ok) {
    throw Object.assign(new Error(`request failed: ${response.status}`), {
      status: response.status,
    });
  }
}

export interface OngoingState {
  finish_label: string;
}

export function fetchOngoing(): Promise<OngoingState | null> {
  return request<OngoingState | null>('/api/events/ongoing');
}

export function finishOngoing(): Promise<{ finished: boolean }> {
  return request<{ finished: boolean }>('/api/events/ongoing/finish', {
    method: 'POST',
  });
}

export function fetchMessagesAround(messageId: number): Promise<TranscriptMessage[]> {
  return request<TranscriptMessage[]>(`/api/messages/around/${messageId}`);
}
