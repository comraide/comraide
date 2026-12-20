import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import { AuthProvider } from './auth';
import { fetchUiStrings } from './api';
import type { UiStrings } from './api';
import { FALLBACK_STRINGS, I18nProvider } from './i18n';
import './index.css';

function Root() {
  const [uiStrings, setUiStrings] = useState<UiStrings>({
    locale: 'en',
    strings: FALLBACK_STRINGS,
  });

  useEffect(() => {
    fetchUiStrings()
      .then(setUiStrings)
      .catch(() => undefined);
  }, []);

  return (
    <I18nProvider value={uiStrings}>
      <AuthProvider>
        <App />
      </AuthProvider>
    </I18nProvider>
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <Root />
    </BrowserRouter>
  </StrictMode>,
);
