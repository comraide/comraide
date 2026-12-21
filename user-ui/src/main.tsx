import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import { AuthProvider, useAuth } from './auth';
import { fetchUiStrings } from './api';
import type { UiStrings } from './api';
import { FALLBACK_STRINGS, I18nProvider } from './i18n';
import './index.css';

// Registering the minimal service worker makes the journal installable to the
// home screen in Chromium-based browsers; it caches nothing, so the live
// polling transcript is unaffected. iOS ignores this entirely and uses the
// apple-touch meta tags instead.
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => undefined);
  });
}

function LocalizedShell() {
  const { user, loading } = useAuth();
  const [uiStrings, setUiStrings] = useState<UiStrings>({
    locale: 'en',
    strings: FALLBACK_STRINGS,
  });

  // The server resolves the locale from the session's stored preference when
  // signed in and from the browser's Accept-Language when not. Re-fetching on
  // every auth transition keeps the copy aligned: after sign-out the sign-in
  // page follows the browser language again rather than the last user's
  // preference. Nothing user-facing renders before auth resolves, so waiting
  // for it costs no flash of fallback copy.
  useEffect(() => {
    if (loading) {
      return;
    }
    let cancelled = false;
    fetchUiStrings()
      .then((strings) => {
        if (!cancelled) {
          setUiStrings(strings);
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [user, loading]);

  return (
    <I18nProvider value={uiStrings}>
      <App />
    </I18nProvider>
  );
}

function Root() {
  return (
    <AuthProvider>
      <LocalizedShell />
    </AuthProvider>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <Root />
    </BrowserRouter>
  </StrictMode>,
);
