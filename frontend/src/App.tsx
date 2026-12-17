import { Navigate, Route, Routes } from 'react-router-dom';
import { useAuth } from './auth';
import { Layout } from './components/Layout';
import { AdminsPage } from './pages/Admins';
import { LoginPage } from './pages/Login';
import { UserDetailPage } from './pages/UserDetail';
import { UsersPage } from './pages/Users';

function FullPageSpinner() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-400">
      Loading…
    </div>
  );
}

export default function App() {
  const { admin, loading } = useAuth();

  if (loading) {
    return <FullPageSpinner />;
  }
  if (admin === null) {
    return (
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="*" element={<Navigate to="/login" replace />} />
      </Routes>
    );
  }
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/users" element={<UsersPage />} />
        <Route path="/users/:userId" element={<UserDetailPage />} />
        <Route path="/admins" element={<AdminsPage />} />
        <Route path="*" element={<Navigate to="/users" replace />} />
      </Route>
    </Routes>
  );
}
