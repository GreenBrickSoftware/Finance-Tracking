import { FormEvent, useEffect, useState } from "react";
import { Download, KeyRound, LogOut, ShieldCheck, Trash2, Wallet } from "lucide-react";
import { ApiError, api } from "./api/client";
import type { UserResponse } from "./types/api";

type AuthMode = "login" | "register";

export default function App() {
  const [user, setUser] = useState<UserResponse | null>(null);
  const [allowRegistration, setAllowRegistration] = useState<boolean>(true);
  const [mode, setMode] = useState<AuthMode>("login");
  const [loading, setLoading] = useState<boolean>(true);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Auth form fields
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");

  // Password change fields
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");

  useEffect(() => {
    let active = true;
    async function bootstrap() {
      try {
        const config = await api.getAuthConfig();
        if (active) {
          setAllowRegistration(config.allow_registration);
        }
      } catch {
        // Keep default if backend is not yet running during static preview.
      }
      try {
        const currentUser = await api.getMe();
        if (active) {
          setUser(currentUser);
        }
      } catch {
        if (active) {
          setUser(null);
        }
      } finally {
        if (active) {
          setLoading(false);
        }
      }
    }
    void bootstrap();
    return () => {
      active = false;
    };
  }, []);

  async function handleAuthSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);

    try {
      const authenticated =
        mode === "register"
          ? await api.register({ username, email, password })
          : await api.login({ username, password });
      setUser(authenticated);
      setPassword("");
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Authentication failed");
    }
  }

  async function handleLogout() {
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await api.logout();
      setUser(null);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Sign out failed");
    }
  }

  async function handlePasswordUpdate(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await api.updatePassword({
        current_password: currentPassword,
        new_password: newPassword,
      });
      setStatusMsg(res.detail);
      setCurrentPassword("");
      setNewPassword("");
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Password update failed");
    }
  }

  async function handleDeleteAccount() {
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await api.deleteAccount();
      setUser(null);
      setStatusMsg("Account permanently deleted.");
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Account deletion failed");
    }
  }

  if (loading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-950 text-slate-300">
        Loading Debt &amp; Cashflow Tracker...
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="border-b border-slate-800 bg-slate-900/70 backdrop-blur">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-4">
          <div className="flex items-center gap-2.5">
            <Wallet className="h-6 w-6 text-emerald-400" />
            <div>
              <h1 className="text-base font-semibold tracking-tight text-white">
                Debt &amp; Cashflow Tracker
              </h1>
              <p className="text-xs text-slate-400">Manual entry • Private &amp; self-hosted</p>
            </div>
          </div>

          {user && (
            <button
              type="button"
              onClick={handleLogout}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-sm font-medium text-slate-200 transition hover:bg-slate-700"
            >
              <LogOut className="h-4 w-4" />
              Sign out
            </button>
          )}
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-4 py-10">
        {errorMsg && (
          <div className="mb-6 rounded-lg border border-rose-500/40 bg-rose-950/60 px-4 py-3 text-sm text-rose-200">
            {errorMsg}
          </div>
        )}
        {statusMsg && (
          <div className="mb-6 rounded-lg border border-emerald-500/40 bg-emerald-950/60 px-4 py-3 text-sm text-emerald-200">
            {statusMsg}
          </div>
        )}

        {!user ? (
          <section className="mx-auto max-w-md rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-xl">
            <div className="mb-6 flex items-center justify-between">
              <h2 className="text-xl font-semibold text-white">
                {mode === "login" ? "Sign in" : "Create account"}
              </h2>
              {allowRegistration && (
                <button
                  type="button"
                  onClick={() => {
                    setMode(mode === "login" ? "register" : "login");
                    setErrorMsg(null);
                  }}
                  className="text-sm font-medium text-emerald-400 hover:text-emerald-300"
                >
                  {mode === "login" ? "Register" : "Back to sign in"}
                </button>
              )}
            </div>

            <form onSubmit={handleAuthSubmit} className="space-y-4">
              <div>
                <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-400">
                  {mode === "login" ? "Username or Email" : "Username"}
                </label>
                <input
                  type="text"
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white outline-none focus:border-emerald-500"
                />
              </div>

              {mode === "register" && (
                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-400">
                    Email
                  </label>
                  <input
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white outline-none focus:border-emerald-500"
                  />
                </div>
              )}

              <div>
                <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-400">
                  Password
                </label>
                <input
                  type="password"
                  required
                  minLength={mode === "register" ? 8 : 1}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white outline-none focus:border-emerald-500"
                />
              </div>

              <button
                type="submit"
                className="w-full rounded-lg bg-emerald-500 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-emerald-400"
              >
                {mode === "login" ? "Sign in" : "Create account"}
              </button>
            </form>
          </section>
        ) : (
          <div className="grid gap-6 md:grid-cols-2">
            <section className="rounded-2xl border border-slate-800 bg-slate-900 p-6">
              <div className="mb-4 flex items-center gap-2 text-emerald-400">
                <ShieldCheck className="h-5 w-5" />
                <h2 className="text-lg font-semibold text-white">Authenticated Session</h2>
              </div>
              <dl className="space-y-2 text-sm">
                <div className="flex justify-between">
                  <dt className="text-slate-400">Username</dt>
                  <dd className="font-medium text-white">{user.username}</dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-slate-400">Email</dt>
                  <dd className="font-medium text-white">{user.email}</dd>
                </div>
              </dl>

              <div className="mt-6 flex flex-wrap gap-3">
                <a
                  href={api.getExportUrl("json")}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm font-medium text-slate-100 hover:bg-slate-700"
                >
                  <Download className="h-4 w-4" />
                  Export JSON
                </a>
                <a
                  href={api.getExportUrl("csv")}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm font-medium text-slate-100 hover:bg-slate-700"
                >
                  <Download className="h-4 w-4" />
                  Export CSV
                </a>
              </div>
            </section>

            <section className="rounded-2xl border border-slate-800 bg-slate-900 p-6">
              <div className="mb-4 flex items-center gap-2 text-emerald-400">
                <KeyRound className="h-5 w-5" />
                <h2 className="text-lg font-semibold text-white">Account Security</h2>
              </div>

              <form onSubmit={handlePasswordUpdate} className="space-y-3">
                <input
                  type="password"
                  required
                  placeholder="Current password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white outline-none focus:border-emerald-500"
                />
                <input
                  type="password"
                  required
                  minLength={8}
                  placeholder="New password (min 8 characters)"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white outline-none focus:border-emerald-500"
                />
                <button
                  type="submit"
                  className="rounded-lg bg-emerald-500 px-4 py-2 text-sm font-semibold text-slate-950 hover:bg-emerald-400"
                >
                  Update password
                </button>
              </form>

              <div className="mt-6 border-t border-slate-800 pt-4">
                <button
                  type="button"
                  onClick={handleDeleteAccount}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-950/60 px-3 py-2 text-sm font-medium text-rose-200 hover:bg-rose-900/70"
                >
                  <Trash2 className="h-4 w-4" />
                  Delete account &amp; all data
                </button>
              </div>
            </section>
          </div>
        )}
      </main>
    </div>
  );
}
