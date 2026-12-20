import { Navigate, Route, Routes } from 'react-router-dom';
import { useAuth } from './auth';
import { useI18n } from './i18n';
import { MessengerPage } from './pages/Messenger';
import { SignInPage } from './pages/SignIn';

export default function App() {
  const { user, loading } = useAuth();
  const { t } = useI18n();

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-400">
        {t('webui.loading')}
      </div>
    );
  }
  if (user === null) {
    return (
      <Routes>
        <Route path="*" element={<SignInPage />} />
      </Routes>
    );
  }
  return (
    <Routes>
      <Route path="/" element={<MessengerPage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
