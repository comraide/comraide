import { createContext, useContext } from 'react';
import type { UiStrings } from './api';

export const FALLBACK_STRINGS: Record<string, string> = {
  'webui.app_title': 'Comraide',
  'webui.tagline': 'Your personal journal',
  'webui.sign_in_with_telegram': 'Sign in with Telegram',
  'webui.sign_out': 'Sign out',
  'webui.empty_transcript': 'No messages yet.',
  'webui.load_older': 'Load older messages',
  'webui.loading': 'Loading…',
  'webui.sign_in_failed': 'Sign-in failed. Please try again.',
  'webui.access_denied': 'This account is not allowed on this deployment.',
};

const I18nContext = createContext<UiStrings>({ locale: 'en', strings: FALLBACK_STRINGS });

export const I18nProvider = I18nContext.Provider;

export function useI18n() {
  const { locale, strings } = useContext(I18nContext);
  const t = (key: string): string => strings[key] ?? FALLBACK_STRINGS[key] ?? key;
  return { locale, t };
}
