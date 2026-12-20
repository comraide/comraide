import { useEffect, useState } from 'react';
import { useI18n } from '../i18n';

const ERROR_KEYS: Record<string, string> = {
  access_denied: 'webui.access_denied',
  signin_failed: 'webui.sign_in_failed',
};

function TelegramLogo({ className }: { className: string }) {
  // The paper-plane element of the official Telegram logo verbatim
  // (telegram.org/img/t_logo.svg), cropped from the logo canvas to the
  // plane's bounds so the glyph centers in its own box.
  return (
    <svg
      aria-hidden="true"
      className={className}
      fill="currentColor"
      viewBox="23.93 38.52 69.82 57.93"
      xmlns="http://www.w3.org/2000/svg"
    >
      <path d="M28.9700376,63.3244248 C47.6273373,55.1957357 60.0684594,49.8368063 66.2934036,47.2476366 C84.0668845,39.855031 87.7600616,38.5708563 90.1672227,38.528 C90.6966555,38.5191258 91.8804274,38.6503351 92.6472251,39.2725385 C93.294694,39.7979149 93.4728387,40.5076237 93.5580865,41.0057381 C93.6433345,41.5038525 93.7494885,42.63857 93.6651041,43.5252052 C92.7019529,53.6451182 88.5344133,78.2034783 86.4142057,89.5379542 C85.5170662,94.3339958 83.750571,95.9420841 82.0403991,96.0994568 C78.3237996,96.4414641 75.5015827,93.6432685 71.9018743,91.2836143 C66.2690414,87.5912212 63.0868492,85.2926952 57.6192095,81.6896017 C51.3004058,77.5256038 55.3966232,75.2369981 58.9976911,71.4967761 C59.9401076,70.5179421 76.3155302,55.6232293 76.6324771,54.2720454 C76.6721165,54.1030573 76.7089039,53.4731496 76.3346867,53.1405352 C75.9604695,52.8079208 75.4081573,52.921662 75.0095933,53.0121213 C74.444641,53.1403447 65.4461175,59.0880351 48.0140228,70.8551922 C45.4598218,72.6091037 43.1463059,73.4636682 41.0734751,73.4188859 C38.7883453,73.3695169 34.3926725,72.1268388 31.1249416,71.0646282 C27.1169366,69.7617838 23.931454,69.0729605 24.208838,66.8603276 C24.3533167,65.7078514 25.9403832,64.5292172 28.9700376,63.3244248 Z" />
    </svg>
  );
}

function readAuthError(): string | null {
  const code = new URLSearchParams(window.location.search).get('auth_error');
  if (code === null) {
    return null;
  }
  return code in ERROR_KEYS ? ERROR_KEYS[code] : ERROR_KEYS.signin_failed;
}

function clearAuthErrorParam(): void {
  const params = new URLSearchParams(window.location.search);
  if (params.get('auth_error') === null) {
    return;
  }
  params.delete('auth_error');
  const rest = params.toString();
  const clean = rest === '' ? window.location.pathname : `${window.location.pathname}?${rest}`;
  window.history.replaceState(null, '', clean);
}

export function SignInPage() {
  const { t } = useI18n();
  const [error] = useState(readAuthError);

  useEffect(() => {
    clearAuthErrorParam();
  }, []);

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-slate-950 px-4">
      <img src="/logo.png" alt="" className="mb-6 h-24 w-24" />
      <h1 className="text-4xl font-semibold tracking-tight text-slate-100">
        {t('webui.app_title')}
      </h1>
      <p className="mt-2 text-slate-400">{t('webui.tagline')}</p>
      <a
        className="mt-10 inline-flex items-center gap-2 rounded-lg bg-sky-600 px-5 py-2.5 text-sm font-medium text-white transition hover:bg-sky-500"
        href="/api/auth/telegram/start"
      >
        <TelegramLogo className="h-5 w-5" />
        {t('webui.sign_in_with_telegram')}
      </a>
      {error !== null && <p className="mt-4 text-sm text-rose-400">{t(error)}</p>}
    </div>
  );
}
