import { useEffect, useState, type FormEvent } from "react";
import { Lock, Moon, ShieldCheck, Sun, UserPlus, Wallet } from "lucide-react";
import { ApiError, api } from "../api/client";
import type { Theme } from "../hooks/useTheme";
import type { UserResponse, WorkspaceInvitePublicResponse } from "../types/api";

type AuthMode = "login" | "register";

interface AuthPageProps {
  allowRegistration?: boolean;
  theme: Theme;
  onToggleTheme: () => void;
  onAuthenticated: (user: UserResponse) => void;
  notice?: string | null;
  inviteToken?: string | null;
  onClearInvite?: () => void;
}

export function AuthPage({
  allowRegistration: initialAllowRegistration,
  theme,
  onToggleTheme,
  onAuthenticated,
  notice,
  inviteToken,
  onClearInvite,
}: AuthPageProps) {
  const [allowRegistration, setAllowRegistration] = useState<boolean>(
    initialAllowRegistration ?? false
  );
  const [configLoaded, setConfigLoaded] = useState<boolean>(initialAllowRegistration !== undefined);
  const [mode, setMode] = useState<AuthMode>("login");
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [inviteInfo, setInviteInfo] = useState<WorkspaceInvitePublicResponse | null>(null);
  const [inviteLoading, setInviteLoading] = useState<boolean>(Boolean(inviteToken));
  const [inviteError, setInviteError] = useState<string | null>(null);

  useEffect(() => {
    if (!inviteToken) {
      setInviteInfo(null);
      setInviteError(null);
      setInviteLoading(false);
      return;
    }
    let active = true;
    setInviteLoading(true);
    setInviteError(null);
    async function loadInvite() {
      try {
        const data = await api.getPublicInvite(inviteToken as string);
        if (active) {
          setInviteInfo(data);
        }
      } catch (err) {
        if (active) {
          setInviteInfo(null);
          setInviteError(
            err instanceof ApiError ? err.message : "This invitation link is invalid or expired."
          );
        }
      } finally {
        if (active) {
          setInviteLoading(false);
        }
      }
    }
    void loadInvite();
    return () => {
      active = false;
    };
  }, [inviteToken]);

  useEffect(() => {
    let active = true;
    async function loadConfig() {
      try {
        const config = await api.getAuthConfig();
        if (active) {
          setAllowRegistration(config.allow_registration);
          if (!config.allow_registration) {
            setMode("login");
          }
        }
      } catch {
        // Keep current config state if backend is unreachable.
      } finally {
        if (active) {
          setConfigLoaded(true);
        }
      }
    }
    void loadConfig();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (initialAllowRegistration !== undefined) {
      setAllowRegistration(initialAllowRegistration);
      if (!initialAllowRegistration) {
        setMode("login");
      }
    }
  }, [initialAllowRegistration]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    setSubmitting(true);

    try {
      const authenticated =
        inviteToken && inviteInfo
          ? await api.acceptInvite(inviteToken, { username: username.trim(), password })
          : mode === "register" && allowRegistration
            ? await api.register({ username: username.trim(), email: email.trim(), password })
            : await api.login({ username: username.trim(), password });
      setPassword("");
      onAuthenticated(authenticated);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Authentication failed");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col bg-slate-50 text-slate-900 transition-colors dark:bg-slate-950 dark:text-slate-100">
      <header className="flex items-center justify-between px-6 py-4">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
            <Wallet className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-sm font-semibold tracking-tight text-slate-900 dark:text-white">
              Debt &amp; Cashflow Tracker
            </h1>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Manual-entry • Self-hosted &amp; Private
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={onToggleTheme}
          aria-label="Toggle color theme"
          className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-600 transition hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
        >
          {theme === "dark" ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
        </button>
      </header>

      <main className="flex flex-1 items-center justify-center px-4 py-10">
        <div className="w-full max-w-md">
          {notice && (
            <div className="mb-4 rounded-xl border border-emerald-500/30 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
              {notice}
            </div>
          )}

          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-xl shadow-slate-900/5 dark:border-slate-800 dark:bg-slate-900 dark:shadow-none sm:p-8">
            <div className="mb-6 text-center">
              <div className="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                {inviteToken || mode === "register" ? (
                  <UserPlus className="h-6 w-6" />
                ) : (
                  <Lock className="h-6 w-6" />
                )}
              </div>
              <h2 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-white">
                {inviteToken
                  ? "Accept Invitation"
                  : mode === "login"
                    ? "Welcome back"
                    : "Create your account"}
              </h2>
              <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                {inviteToken
                  ? inviteInfo
                    ? `Join ${inviteInfo.workspace_owner_username}'s workspace with ${inviteInfo.role === "full" ? "Full" : "Read Only"} access.`
                    : inviteLoading
                      ? "Validating your invitation..."
                      : "This invitation could not be loaded."
                  : mode === "login"
                    ? "Sign in to manage your debts, balances, and cashflow forecast."
                    : "Track debts, payoff strategies, and cashflow privately."}
              </p>
            </div>

            {inviteToken && inviteError && (
              <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
                <p>{inviteError}</p>
                {onClearInvite && (
                  <button
                    type="button"
                    onClick={onClearInvite}
                    className="mt-2 text-xs font-semibold underline"
                  >
                    Return to sign in
                  </button>
                )}
              </div>
            )}

            {inviteToken && inviteInfo && (
              <div className="mb-4 rounded-xl border border-emerald-500/30 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200">
                Invited email: <span className="font-semibold">{inviteInfo.email}</span> • Role:{" "}
                <span className="font-semibold">
                  {inviteInfo.role === "full" ? "Full" : "Read Only"}
                </span>
              </div>
            )}

            {!inviteToken && configLoaded && allowRegistration && (
              <div
                role="tablist"
                aria-label="Authentication mode"
                className="mb-6 grid grid-cols-2 rounded-xl bg-slate-100 p-1 dark:bg-slate-950"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === "login"}
                  onClick={() => {
                    setMode("login");
                    setErrorMsg(null);
                  }}
                  className={`rounded-lg py-2 text-sm font-medium transition ${
                    mode === "login"
                      ? "bg-white text-slate-900 shadow-sm dark:bg-slate-800 dark:text-white"
                      : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
                  }`}
                >
                  Sign In
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={mode === "register"}
                  onClick={() => {
                    setMode("register");
                    setErrorMsg(null);
                  }}
                  className={`rounded-lg py-2 text-sm font-medium transition ${
                    mode === "register"
                      ? "bg-white text-slate-900 shadow-sm dark:bg-slate-800 dark:text-white"
                      : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
                  }`}
                >
                  Register
                </button>
              </div>
            )}

            {errorMsg && (
              <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
                {errorMsg}
              </div>
            )}

            {(!inviteToken || inviteInfo) && (
            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label
                  htmlFor="auth-username"
                  className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  {inviteToken || mode === "register" ? "Choose a Username" : "Username or Email"}
                </label>
                <input
                  id="auth-username"
                  type="text"
                  required
                  minLength={inviteToken || mode === "register" ? 3 : 1}
                  autoComplete="username"
                  placeholder={mode === "login" ? "jane or jane@example.com" : "jane_doe"}
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 outline-none transition focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>

              {!inviteToken && mode === "register" && allowRegistration && (
                <div>
                  <label
                    htmlFor="auth-email"
                    className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Email Address
                  </label>
                  <input
                    id="auth-email"
                    type="email"
                    required
                    autoComplete="email"
                    placeholder="jane@example.com"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 outline-none transition focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>
              )}

              <div>
                <label
                  htmlFor="auth-password"
                  className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Password
                </label>
                <input
                  id="auth-password"
                  type="password"
                  required
                  minLength={inviteToken || mode === "register" ? 8 : 1}
                  autoComplete={inviteToken || mode === "register" ? "new-password" : "current-password"}
                  placeholder={inviteToken || mode === "register" ? "At least 8 characters" : "Enter your password"}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 outline-none transition focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>

              <button
                type="submit"
                disabled={submitting}
                className="w-full rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                {submitting
                  ? inviteToken
                    ? "Accepting..."
                    : mode === "login"
                      ? "Signing in..."
                      : "Creating account..."
                  : inviteToken
                    ? "Accept Invitation & Create Account"
                    : mode === "login"
                      ? "Sign In"
                      : "Create Account"}
              </button>
            </form>
            )}

            <div className="mt-6 flex items-center justify-center gap-2 border-t border-slate-200 pt-4 text-xs text-slate-500 dark:border-slate-800 dark:text-slate-400">
              <ShieldCheck className="h-4 w-4 text-emerald-500" />
              <span>HTTP-only encrypted session cookies • Zero bank sync</span>
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}
