export class ApiError extends Error {
  status: number;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
  }
}

type JsonBody = Record<string, unknown>;

async function request<T>(
  path: string,
  options: { method?: string; body?: JsonBody } = {},
): Promise<T> {
  const response = await fetch(path, {
    method: options.method ?? 'GET',
    credentials: 'same-origin',
    headers: options.body ? { 'Content-Type': 'application/json' } : undefined,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  if (!response.ok) {
    let detail = `request failed with status ${response.status}`;
    try {
      const payload = (await response.json()) as { detail?: string };
      if (typeof payload.detail === 'string') {
        detail = payload.detail;
      }
    } catch {
      // keep the generic detail
    }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export interface Admin {
  id: number;
  email: string;
  created_at: string;
}

export interface TelegramUser {
  telegram_user_id: number;
  language_code: string | null;
  username: string | null;
  first_name: string | null;
  last_name: string | null;
  message_count: number;
  blocked_at: string | null;
}

export interface UserFact {
  name: string;
  value: string;
  updated_at: string;
}

export interface UserReminder {
  id: number;
  body: string;
  cron: string | null;
  next_fire_at: string;
  timezone: string;
}

export interface EventEntry {
  id: number;
  parent_id: number | null;
  tags: string[];
  event_date: string;
  data: Record<string, unknown>;
  started_at: string | null;
  finished_at: string | null;
  ongoing: boolean;
}

export interface MessageEntry {
  telegram_message_id: number;
  direction: string;
  body: string;
  sent_at: string;
  status: string;
  events: EventEntry[];
}

export interface MessagePage {
  items: MessageEntry[];
  page: number;
  pages: number;
  total: number;
  per_page: number;
}

export const api = {
  login: (email: string, password: string) =>
    request<Admin>('/api/auth/login', { method: 'POST', body: { email, password } }),
  logout: () => request<void>('/api/auth/logout', { method: 'POST' }),
  me: () => request<Admin>('/api/auth/me'),
  listAdmins: () => request<Admin[]>('/api/admins'),
  createAdmin: (email: string, password: string) =>
    request<Admin>('/api/admins', { method: 'POST', body: { email, password } }),
  deleteAdmin: (id: number) => request<void>(`/api/admins/${id}`, { method: 'DELETE' }),
  resetPassword: (id: number, password: string) =>
    request<void>(`/api/admins/${id}/password`, { method: 'POST', body: { password } }),
  listTelegramUsers: () => request<TelegramUser[]>('/api/telegram-users'),
  deleteTelegramUser: (userId: number) =>
    request<void>(`/api/telegram-users/${userId}`, { method: 'DELETE' }),
  blockTelegramUser: (userId: number) =>
    request<void>(`/api/telegram-users/${userId}/block`, { method: 'POST' }),
  unblockTelegramUser: (userId: number) =>
    request<void>(`/api/telegram-users/${userId}/unblock`, { method: 'POST' }),
  getTelegramUser: (userId: number) =>
    request<TelegramUser>(`/api/telegram-users/${userId}`),
  listUserFacts: (userId: number) =>
    request<UserFact[]>(`/api/telegram-users/${userId}/facts`),
  listUserReminders: (userId: number) =>
    request<UserReminder[]>(`/api/telegram-users/${userId}/reminders`),
  listUserMessages: (userId: number, page: number) =>
    request<MessagePage>(`/api/telegram-users/${userId}/messages?page=${page}`),
};
