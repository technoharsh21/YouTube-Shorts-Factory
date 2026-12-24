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
  API_URL,
  AUTH_CHANGED_EVENT,
  ApiError,
  DEFAULT_API_URL,
  api,
  clearApiUrlOverride,
  clearAuthToken,
  getAuthToken,
  normalizeApiUrl,
  setApiUrlOverride,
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
  const [serverReachable, setServerReachable] = useState<boolean>(true);
  const [editingServer, setEditingServer] = useState<boolean>(false);
  const [serverInput, setServerInput] = useState<string>(API_URL);
  const [serverBusy, setServerBusy] = useState<boolean>(false);
  const [serverError, setServerError] = useState<string | null>(null);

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
    try {
      const st = await api<{ has_users: boolean }>('/auth/status');
      setServerReachable(true);
      setHasUsers(st.has_users);
      if (!st.has_users) setMode('register');
    } catch (err) {
      if (err instanceof ApiError && err.status === 0) {
        setServerReachable(false);
        setUser(null);
        setChecking(false);
        return;
      }
    }

    if (!token) {
      setUser(null);
      setChecking(false);
      return;
    }

    try {
      const me = await api<AuthUser>('/auth/me');
      setUser(me);
      setServerReachable(true);
      setError(null);
    } catch (err) {
      if (err instanceof ApiError && err.status === 0) {
        setServerReachable(false);
        setUser(null);
      } else {
        clearAuthToken();
        setUser(null);
      }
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

  const handleConnectServer = async (e: FormEvent) => {
    e.preventDefault();
    setServerError(null);
    const normalized = normalizeApiUrl(serverInput);
    if (!normalized) {
      setServerError('Enter a valid http:// or https:// server URL.');
      return;
    }
    setServerBusy(true);
    try {
      const res = await fetch(`${normalized}/health`, { cache: 'no-store' });
      if (!res.ok) {
        setServerError(`Server responded with status ${res.status}. Check the URL and try again.`);
        setServerBusy(false);
        return;
      }
      const saved = setApiUrlOverride(normalized);
      if (!saved.ok) {
        setServerError(saved.error);
        setServerBusy(false);
        return;
      }
      window.location.reload();
    } catch {
      setServerError(
        `Could not reach ${normalized}. Verify the backend is running and CORS/tunnel is active.`,
      );
      setServerBusy(false);
    }
  };

  const handleRetryConnection = async () => {
    setServerError(null);
    setServerBusy(true);
    await loadSession();
    setServerBusy(false);
  };

  const handleResetServer = () => {
    clearApiUrlOverride();
    window.location.reload();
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
      if (err instanceof ApiError && err.status === 0) {
        setServerReachable(false);
      }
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
          <span>Connecting to workspace…</span>
        </div>
      </div>
    );
  }

  if (!serverReachable || editingServer) {
    const isOverridden = API_URL !== DEFAULT_API_URL;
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
              <h1 className="auth-brand-title">Connect to Server</h1>
              <p className="auth-brand-sub">Shorts Factory backend endpoint</p>
            </div>
          </div>

          <div className="auth-server-bar">
            <div className="auth-server-info">
              <span
                className={`auth-status-dot${serverReachable ? '' : ' offline'}`}
                aria-hidden="true"
              />
              <span>{serverReachable ? 'Connected:' : 'Unreachable:'}</span>
              <span className="auth-server-url">{API_URL}</span>
            </div>
          </div>

          {!serverReachable && (
            <div className="auth-banner">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0, marginTop: 2 }} aria-hidden="true">
                <circle cx="12" cy="12" r="10" />
                <path d="M12 8v4 M12 16h.01" />
              </svg>
              <span>
                Cannot reach the backend server at <strong>{API_URL}</strong>. Enter your deployed API or tunnel URL below to continue to sign in.
              </span>
            </div>
          )}

          <form onSubmit={handleConnectServer} className="auth-form">
            <div className="auth-field">
              <label htmlFor="auth-server-url" className="auth-label">
                <span>Backend Server URL</span>
              </label>
              <input
                id="auth-server-url"
                type="url"
                required
                value={serverInput}
                onChange={(e) => {
                  setServerInput(e.target.value);
                  if (serverError) setServerError(null);
                }}
                placeholder="https://your-tunnel.trycloudflare.com"
                className="auth-input"
              />
            </div>

            {serverError && (
              <div className="auth-error" role="alert">
                {serverError}
              </div>
            )}

            <button
              type="submit"
              disabled={serverBusy}
              className="auth-submit"
            >
              {serverBusy ? 'Testing connection…' : 'Connect & Continue'}
            </button>

            <div className="auth-btn-row">
              {editingServer && serverReachable ? (
                <button
                  type="button"
                  className="auth-btn-secondary"
                  onClick={() => {
                    setEditingServer(false);
                    setServerError(null);
                  }}
                >
                  Back to Sign in
                </button>
              ) : (
                <button
                  type="button"
                  disabled={serverBusy}
                  className="auth-btn-secondary"
                  onClick={() => void handleRetryConnection()}
                >
                  Retry current URL
                </button>
              )}
              {isOverridden && (
                <button
                  type="button"
                  disabled={serverBusy}
                  className="auth-btn-secondary"
                  onClick={handleResetServer}
                >
                  Reset to default
                </button>
              )}
            </div>
          </form>

          <p className="auth-footer-note">
            Tip: you can also pass <code style={{ fontFamily: 'var(--font-mono)' }}>?api=https://…</code> in the page URL.
          </p>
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

          <div className="auth-server-bar">
            <div className="auth-server-info">
              <span className="auth-status-dot" aria-hidden="true" />
              <span className="auth-server-url">{API_URL}</span>
            </div>
            <button
              type="button"
              className="auth-link-btn"
              onClick={() => {
                setServerInput(API_URL);
                setServerError(null);
                setEditingServer(true);
              }}
            >
              Change
            </button>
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
