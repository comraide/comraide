import { useEffect, useState } from 'react';
import { useI18n } from '../i18n';

const ERROR_KEYS: Record<string, string> = {
  access_denied: 'webui.access_denied',
  signin_failed: 'webui.sign_in_failed',
};

function consumeAuthError(): string | null {
  const params = new URLSearchParams(window.location.search);
  const code = params.get('auth_error');
  if (code === null) {
    return null;
  }
  params.delete('auth_error');
  const rest = params.toString();
  const clean = rest === '' ? window.location.pathname : `${window.location.pathname}?${rest}`;
  window.history.replaceState(null, '', clean);
  return code in ERROR_KEYS ? ERROR_KEYS[code] : ERROR_KEYS.signin_failed;
}

export function SignInPage() {
  const { t } = useI18n();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const key = consumeAuthError();
    if (key !== null) {
      setError(key);
    }
  }, []);

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-slate-950 px-4">
      <h1 className="text-4xl font-semibold tracking-tight text-slate-100">
        {t('webui.app_title')}
      </h1>
      <p className="mt-2 text-slate-400">{t('webui.tagline')}</p>
      <a
        className="mt-10 inline-flex items-center gap-2 rounded-lg bg-sky-600 px-5 py-2.5 text-sm font-medium text-white transition hover:bg-sky-500"
        href="/api/auth/telegram/start"
      >
        {t('webui.sign_in_with_telegram')}
      </a>
      {error !== null && <p className="mt-4 text-sm text-rose-400">{t(error)}</p>}
    </div>
  );
}
