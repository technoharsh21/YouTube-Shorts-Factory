'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react';
import {
  AUTH_CHANGED_EVENT,
  ApiError,
  api,
  clearAuthToken,
  getAuthToken,
  setAuthToken,
} from '@/lib/api';

export interface AuthUser {
  id: string;
  username: string;
  display_name: string;
  is_admin: boolean;
}

interface AuthContextValue {
  user: AuthUser | null;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue>({
  user: null,
  logout: async () => {},
});

export function useAuth(): AuthContextValue {
  return useContext(AuthContext);
}

export default function AuthGate({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [checking, setChecking] = useState(true);
  const [hasUsers, setHasUsers] = useState<boolean>(true);
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [username, setUsername] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadSession = useCallback(async () => {
    const token = getAuthToken();
    if (!token) {
      setUser(null);
      try {
        const st = await api<{ has_users: boolean }>('/auth/status');
        setHasUsers(st.has_users);
        if (!st.has_users) setMode('register');
      } catch {
        /* ignore offline status check */
      }
      setChecking(false);
      return;
    }
    try {
      const me = await api<AuthUser>('/auth/me');
      setUser(me);
      setError(null);
    } catch {
      clearAuthToken();
      setUser(null);
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    void loadSession();
    const onAuthChanged = () => {
      void loadSession();
    };
    window.addEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
    return () => window.removeEventListener(AUTH_CHANGED_EVENT, onAuthChanged);
  }, [loadSession]);

  const logout = useCallback(async () => {
    try {
      await api('/auth/logout', { method: 'POST' });
    } catch {
      /* ignore network errors on logout */
    }
    clearAuthToken();
    setUser(null);
    setPassword('');
    setShowPassword(false);
  }, []);

  const switchMode = (next: 'login' | 'register') => {
    setMode(next);
    setError(null);
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const path = mode === 'register' ? '/auth/register' : '/auth/login';
      const payload =
        mode === 'register'
          ? { username, password, display_name: displayName }
          : { username, password };
      const res = await api<{ token: string; user: AuthUser }>(path, {
        method: 'POST',
        json: payload,
      });
      setAuthToken(res.token);
      setUser(res.user);
      setPassword('');
      setShowPassword(false);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : 'Could not authenticate. Please try again.',
      );
    } finally {
      setSubmitting(false);
    }
  };

  if (checking) {
    return (
      <div className="auth-screen">
        <div className="auth-loading">
          <div className="auth-spinner" aria-hidden="true" />
          <span>Loading workspace…</span>
        </div>
      </div>
    );
  }

  if (!user) {
    return (
      <div className="auth-screen">
        <div className="auth-card">
          <div className="auth-brand">
            <div className="auth-brand-icon" aria-hidden="true">
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                <path d="M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2z M10 9l5 3-5 3z" />
              </svg>
            </div>
            <div>
              <h1 className="auth-brand-title">Shorts Factory</h1>
              <p className="auth-brand-sub">Production workspace</p>
            </div>
          </div>

          <div className="auth-tabs" role="tablist" aria-label="Authentication mode">
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'login'}
              className={`auth-tab${mode === 'login' ? ' active' : ''}`}
              onClick={() => switchMode('login')}
            >
              Sign in
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === 'register'}
              className={`auth-tab${mode === 'register' ? ' active' : ''}`}
              onClick={() => switchMode('register')}
            >
              Create account
            </button>
          </div>

          {mode === 'register' && !hasUsers && (
            <div className="auth-banner">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0, marginTop: 2 }} aria-hidden="true">
                <circle cx="12" cy="12" r="10" />
                <path d="M12 16v-4 M12 8h.01" />
              </svg>
              <span>
                <strong>First account setup:</strong> You will become the workspace admin and inherit any existing projects.
              </span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="auth-form">
            <div className="auth-field">
              <label htmlFor="auth-username" className="auth-label">
                <span>Username</span>
              </label>
              <input
                id="auth-username"
                type="text"
                required
                minLength={2}
                maxLength={64}
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="e.g. alex"
                className="auth-input"
              />
            </div>

            {mode === 'register' && (
              <div className="auth-field">
                <label htmlFor="auth-display-name" className="auth-label">
                  <span>Display name</span>
                  <span className="auth-label-opt">Optional</span>
                </label>
                <input
                  id="auth-display-name"
                  type="text"
                  maxLength={80}
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="e.g. Alex"
                  className="auth-input"
                />
              </div>
            )}

            <div className="auth-field">
              <label htmlFor="auth-password" className="auth-label">
                <span>Password</span>
              </label>
              <div className="auth-input-wrap">
                <input
                  id="auth-password"
                  type={showPassword ? 'text' : 'password'}
                  required
                  minLength={4}
                  autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter your password"
                  className="auth-input has-toggle"
                />
                <button
                  type="button"
                  className="auth-pw-toggle"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                >
                  {showPassword ? 'Hide' : 'Show'}
                </button>
              </div>
            </div>

            {error && (
              <div className="auth-error" role="alert">
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="auth-submit"
            >
              {submitting
                ? 'Please wait…'
                : mode === 'register'
                  ? 'Create account & enter'
                  : 'Sign in'}
            </button>
          </form>

          <p className="auth-footer-note">
            Your projects, videos, and shorts are private to your account.
            <br />
            AI models, templates, and system settings are shared across the workspace.
          </p>
        </div>
      </div>
    );
  }

  return (
    <AuthContext.Provider value={{ user, logout }}>
      {children}
    </AuthContext.Provider>
  );
}
