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

export interface TranscriptMessage {
  id: number;
  direction: string;
  body: string;
  sent_at: string;
  channel_type: string;
}

export interface TelegramAuthPayload {
  id: number;
  first_name?: string;
  last_name?: string;
  username?: string;
  photo_url?: string;
  auth_date: number;
  hash: string;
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

export function fetchTelegramConfig(): Promise<{ bot_username: string | null }> {
  return request('/api/auth/config');
}

export function signInWithTelegram(payload: TelegramAuthPayload): Promise<UserInfo> {
  return request<UserInfo>('/api/auth/telegram', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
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
