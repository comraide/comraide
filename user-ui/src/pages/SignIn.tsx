import { useEffect, useRef, useState } from 'react';
import { fetchTelegramConfig } from '../api';
import type { TelegramAuthPayload } from '../api';
import { useAuth } from '../auth';
import { useI18n } from '../i18n';

declare global {
  interface Window {
    onTelegramAuth?: (payload: TelegramAuthPayload) => void;
  }
}

export function SignInPage() {
  const { t } = useI18n();
  const { signIn } = useAuth();
  const widgetRef = useRef<HTMLDivElement>(null);
  const [botUsername, setBotUsername] = useState<string | null>(null);
  const [configLoaded, setConfigLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    window.onTelegramAuth = (payload: TelegramAuthPayload) => {
      signIn(payload).catch((failure: unknown) => {
        const status = (failure as { status?: number }).status;
        setError(status === 403 ? t('webui.access_denied') : t('webui.sign_in_failed'));
      });
    };
    return () => {
      delete window.onTelegramAuth;
    };
  }, [signIn, t]);

  useEffect(() => {
    fetchTelegramConfig()
      .then((config) => {
        setBotUsername(config.bot_username);
        setConfigLoaded(true);
      })
      .catch(() => setConfigLoaded(true));
  }, []);

  useEffect(() => {
    const container = widgetRef.current;
    if (!container || botUsername === null) {
      return;
    }
    container.innerHTML = '';
    const script = document.createElement('script');
    script.src = 'https://telegram.org/js/telegram-widget.js?22';
    script.async = true;
    script.setAttribute('data-telegram-login', botUsername);
    script.setAttribute('data-size', 'large');
    script.setAttribute('data-onauth', 'onTelegramAuth(user)');
    script.setAttribute('data-radius', '8');
    container.appendChild(script);
  }, [botUsername]);

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-slate-950 px-4">
      <h1 className="text-4xl font-semibold tracking-tight text-slate-100">
        {t('webui.app_title')}
      </h1>
      <p className="mt-2 text-slate-400">{t('webui.tagline')}</p>
      <div className="mt-10 flex h-10 items-center justify-center" ref={widgetRef}>
        {!configLoaded && <span className="text-sm text-slate-500">{t('webui.loading')}</span>}
        {configLoaded && botUsername === null && (
          <span className="text-sm text-slate-500">{t('webui.sign_in_failed')}</span>
        )}
      </div>
      {error !== null && <p className="mt-4 text-sm text-rose-400">{error}</p>}
    </div>
  );
}
