import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  KeyRound,
  Plus,
  RefreshCw,
  Shield,
  Trash2,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type {
  ApiTokenCreateResponse,
  ApiTokenResponse,
  ApiTokenScope,
  ApiTokenStatus,
} from "../types/api";
import { formatDate, formatDateTime, formatRelativeTime } from "../utils/format";

interface ScopeOption {
  scope: ApiTokenScope;
  label: string;
  description: string;
}

interface ScopeGroup {
  group: string;
  options: ScopeOption[];
}

const SCOPE_GROUPS: ScopeGroup[] = [
  {
    group: "Debts",
    options: [
      { scope: "read:debts", label: "Read Debts", description: "View debt accounts, payments, and schedules" },
      { scope: "write:debts", label: "Write Debts", description: "Create, edit, reconcile, or delete debts" },
    ],
  },
  {
    group: "Assets & Banking",
    options: [
      { scope: "read:assets", label: "Read Assets", description: "View bank accounts, investments, and property" },
      { scope: "write:assets", label: "Write Assets", description: "Create, update, or delete asset accounts" },
    ],
  },
  {
    group: "Cashflows & Ledger",
    options: [
      { scope: "read:cashflows", label: "Read Cashflows", description: "View scheduled cashflows and ledger entries" },
      { scope: "write:cashflows", label: "Write Cashflows", description: "Manage schedules, post or reverse entries" },
    ],
  },
  {
    group: "Analytics & Export",
    options: [
      { scope: "read:analytics", label: "Read Analytics", description: "Dashboard summary, payoff plans, forecasts, reports" },
      { scope: "read:export", label: "Read Export", description: "Download full JSON or CSV workspace exports" },
    ],
  },
  {
    group: "Notifications",
    options: [
      { scope: "read:notifications", label: "Read Notifications", description: "View in-app notification center alerts" },
      { scope: "write:notifications", label: "Write Notifications", description: "Refresh, mark read, or dismiss alerts" },
    ],
  },
  {
    group: "Audit Trail",
    options: [
      { scope: "read:audit", label: "Read Audit", description: "Query workspace household audit log entries" },
    ],
  },
];

const ALL_SCOPES: ApiTokenScope[] = SCOPE_GROUPS.flatMap((g) => g.options.map((o) => o.scope));
const READ_ONLY_SCOPES: ApiTokenScope[] = ALL_SCOPES.filter((s) => s.startsWith("read:"));

type ExpirationChoice = "never" | "7" | "30" | "90" | "180" | "365" | "custom";

const STATUS_BADGE_CLASSES: Record<ApiTokenStatus, string> = {
  active:
    "bg-emerald-500/15 text-emerald-700 ring-1 ring-emerald-500/25 dark:text-emerald-300",
  revoked:
    "bg-slate-200 text-slate-600 ring-1 ring-slate-300/60 dark:bg-slate-800 dark:text-slate-400 dark:ring-slate-700",
  expired:
    "bg-rose-500/15 text-rose-700 ring-1 ring-rose-500/25 dark:text-rose-300",
};

const STATUS_LABELS: Record<ApiTokenStatus, string> = {
  active: "Active",
  revoked: "Revoked",
  expired: "Expired",
};

const HAS_CONTROL_CHARS = /[\r\n\0]/;

export function ApiTokensSection() {
  const [tokens, setTokens] = useState<ApiTokenResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Create form state
  const [name, setName] = useState("");
  const [selectedScopes, setSelectedScopes] = useState<ApiTokenScope[]>([
    "read:debts",
    "read:assets",
    "read:cashflows",
    "read:analytics",
  ]);
  const [expirationChoice, setExpirationChoice] = useState<ExpirationChoice>("90");
  const [customDays, setCustomDays] = useState("30");
  const [creating, setCreating] = useState(false);

  // One-time token reveal state
  const [createdToken, setCreatedToken] = useState<ApiTokenCreateResponse | null>(null);
  const [copiedToken, setCopiedToken] = useState(false);

  // Inline revoke confirmation state
  const [confirmRevokeId, setConfirmRevokeId] = useState<number | null>(null);
  const [revokingId, setRevokingId] = useState<number | null>(null);

  const loadTokens = useCallback(async (isRefresh = false) => {
    if (isRefresh) {
      setRefreshing(true);
    }
    setErrorMsg(null);
    try {
      const list = await api.listApiTokens();
      setTokens(list);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to load API tokens.");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadTokens();
  }, [loadTokens]);

  function toggleScope(scope: ApiTokenScope) {
    setSelectedScopes((prev) =>
      prev.includes(scope) ? prev.filter((item) => item !== scope) : [...prev, scope]
    );
  }

  function resolveExpiresInDays(): { value: number | null; error?: string } {
    if (expirationChoice === "never") {
      return { value: null };
    }
    const raw = expirationChoice === "custom" ? customDays : expirationChoice;
    const parsed = Number.parseInt(raw, 10);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 365) {
      return { value: null, error: "Expiration must be a whole number between 1 and 365 days." };
    }
    return { value: parsed };
  }

  async function handleCreateToken(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);

    const trimmedName = name.trim();
    if (!trimmedName) {
      setErrorMsg("Please enter a name for this API token.");
      return;
    }
    if (trimmedName.length > 100 || HAS_CONTROL_CHARS.test(name)) {
      setErrorMsg("Token name must be 1–100 characters without line breaks.");
      return;
    }
    if (selectedScopes.length === 0) {
      setErrorMsg("Select at least one permission scope for this token.");
      return;
    }

    const expiry = resolveExpiresInDays();
    if (expiry.error) {
      setErrorMsg(expiry.error);
      return;
    }

    setCreating(true);
    try {
      const created = await api.createApiToken({
        name: trimmedName,
        scopes: selectedScopes,
        expires_in_days: expiry.value,
      });
      setCreatedToken(created);
      setCopiedToken(false);
      setName("");
      setStatusMsg(`Created API token "${created.name}". Copy it now — it will not be shown again.`);
      setTokens((prev) => [
        {
          id: created.id,
          name: created.name,
          token_prefix: created.token_prefix,
          scopes: created.scopes,
          status: created.status,
          expires_at: created.expires_at,
          last_used_at: created.last_used_at,
          revoked_at: created.revoked_at,
          created_at: created.created_at,
        },
        ...prev,
      ]);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to create API token.");
    } finally {
      setCreating(false);
    }
  }

  async function handleCopyToken() {
    if (!createdToken) return;
    try {
      await navigator.clipboard.writeText(createdToken.token);
      setCopiedToken(true);
      window.setTimeout(() => setCopiedToken(false), 2500);
    } catch {
      setErrorMsg("Unable to access clipboard automatically. Please select and copy the token manually.");
    }
  }

  async function handleRevokeToken(token: ApiTokenResponse) {
    setErrorMsg(null);
    setStatusMsg(null);
    setRevokingId(token.id);
    try {
      await api.revokeApiToken(token.id);
      setConfirmRevokeId(null);
      setStatusMsg(`Revoked API token "${token.name}". It can no longer authenticate requests.`);
      if (createdToken?.id === token.id) {
        setCreatedToken(null);
      }
      await loadTokens(true);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to revoke API token.");
    } finally {
      setRevokingId(null);
    }
  }

  const activeCount = tokens.filter((t) => t.status === "active").length;

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-2.5">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-violet-500/15 text-violet-600 dark:text-violet-400">
            <KeyRound className="h-5 w-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                Fine-Grained API Tokens
              </h2>
              <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                {activeCount} active
              </span>
            </div>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Generate scoped Bearer tokens (
              <code className="rounded bg-slate-100 px-1 py-0.5 font-mono text-[11px] text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                Authorization: Bearer ft_live_...
              </code>
              ) for scripts, integrations, or external AI agents. Owner only.
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => void loadTokens(true)}
          disabled={refreshing || loading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {errorMsg && (
        <div className="mb-4 flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {statusMsg && !createdToken && (
        <div className="mb-4 flex items-start gap-2 rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{statusMsg}</span>
        </div>
      )}

      {/* One-time plaintext token reveal */}
      {createdToken && (
        <div className="mb-6 rounded-xl border border-amber-400/70 bg-amber-50/90 p-4 dark:border-amber-500/40 dark:bg-amber-950/35">
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-start gap-2.5">
              <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-amber-600 dark:text-amber-400" />
              <div>
                <p className="text-sm font-semibold text-amber-900 dark:text-amber-200">
                  Copy your new API token now — it will only be shown once
                </p>
                <p className="mt-0.5 text-xs text-amber-800/90 dark:text-amber-300/90">
                  Token <span className="font-semibold">{createdToken.name}</span> was created.
                  Store it in a password manager or secret vault before dismissing this notice.
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setCreatedToken(null)}
              aria-label="Dismiss newly created token"
              className="rounded-lg p-1 text-amber-700 transition hover:bg-amber-200/60 dark:text-amber-300 dark:hover:bg-amber-900/50"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
            <code className="flex-1 select-all overflow-x-auto rounded-lg border border-amber-300 bg-white px-3 py-2 font-mono text-xs text-slate-900 dark:border-amber-500/30 dark:bg-slate-950 dark:text-amber-100">
              {createdToken.token}
            </code>
            <button
              type="button"
              onClick={() => void handleCopyToken()}
              className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg bg-amber-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-amber-700 dark:bg-amber-500 dark:text-slate-950 dark:hover:bg-amber-400"
            >
              {copiedToken ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              {copiedToken ? "Copied!" : "Copy Token"}
            </button>
          </div>

          <p className="mt-2 text-[11px] text-amber-800/80 dark:text-amber-300/80">
            Send as{" "}
            <code className="font-mono">Authorization: Bearer &lt;token&gt;</code>. Only the
            prefix (<code className="font-mono">{createdToken.token_prefix}…</code>) is kept for
            identification.
          </p>
        </div>
      )}

      {/* Create New Token Form */}
      <form
        onSubmit={handleCreateToken}
        className="rounded-xl border border-slate-200 bg-slate-50/80 p-4 dark:border-slate-800 dark:bg-slate-950/50"
      >
        <div className="mb-3 flex items-center gap-2">
          <Plus className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
          <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
            Create New API Token
          </h3>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <div className="sm:col-span-2 lg:col-span-1">
            <label
              htmlFor="api-token-name"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Token Name
            </label>
            <input
              id="api-token-name"
              type="text"
              required
              maxLength={100}
              placeholder="e.g., OpenClaw Read-Only"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
            />
          </div>

          <div>
            <label
              htmlFor="api-token-expiration"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Expiration
            </label>
            <select
              id="api-token-expiration"
              value={expirationChoice}
              onChange={(e) => setExpirationChoice(e.target.value as ExpirationChoice)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
            >
              <option value="7">7 days</option>
              <option value="30">30 days</option>
              <option value="90">90 days (recommended)</option>
              <option value="180">180 days</option>
              <option value="365">365 days</option>
              <option value="custom">Custom (1–365 days)</option>
              <option value="never">Never expires</option>
            </select>
          </div>

          {expirationChoice === "custom" && (
            <div>
              <label
                htmlFor="api-token-custom-days"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Expires In (Days)
              </label>
              <input
                id="api-token-custom-days"
                type="number"
                min={1}
                max={365}
                required
                value={customDays}
                onChange={(e) => setCustomDays(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
              />
            </div>
          )}
        </div>

        {/* Scopes selector */}
        <div className="mt-4">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div>
              <span className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                Permission Scopes ({selectedScopes.length} selected)
              </span>
              <p className="text-[11px] text-slate-500 dark:text-slate-400">
                Write scopes do not imply read access — select each scope explicitly.
              </p>
            </div>
            <div className="flex flex-wrap gap-1.5">
              <button
                type="button"
                onClick={() => setSelectedScopes(READ_ONLY_SCOPES)}
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                Read-Only Preset
              </button>
              <button
                type="button"
                onClick={() => setSelectedScopes(ALL_SCOPES)}
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                Select All
              </button>
              <button
                type="button"
                onClick={() => setSelectedScopes([])}
                className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-[11px] font-semibold text-slate-600 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
              >
                Clear
              </button>
            </div>
          </div>

          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {SCOPE_GROUPS.map((group) => (
              <div
                key={group.group}
                className="rounded-xl border border-slate-200 bg-white p-3 dark:border-slate-800 dark:bg-slate-900/90"
              >
                <p className="mb-2 text-xs font-semibold text-slate-700 dark:text-slate-200">
                  {group.group}
                </p>
                <div className="space-y-2">
                  {group.options.map((opt) => {
                    const checked = selectedScopes.includes(opt.scope);
                    const isWrite = opt.scope.startsWith("write:");
                    return (
                      <label
                        key={opt.scope}
                        className={`flex cursor-pointer items-start gap-2.5 rounded-lg border px-2.5 py-2 transition ${
                          checked
                            ? "border-emerald-500/40 bg-emerald-50/70 dark:border-emerald-500/35 dark:bg-emerald-950/30"
                            : "border-slate-200/80 bg-slate-50/50 hover:border-slate-300 dark:border-slate-800 dark:bg-slate-950/40 dark:hover:border-slate-700"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleScope(opt.scope)}
                          className="mt-0.5 h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-600 dark:bg-slate-900"
                        />
                        <span className="min-w-0 flex-1">
                          <span className="flex flex-wrap items-center gap-1.5">
                            <span className="text-xs font-semibold text-slate-800 dark:text-slate-100">
                              {opt.label}
                            </span>
                            <code
                              className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                                isWrite
                                  ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                                  : "bg-sky-500/15 text-sky-700 dark:text-sky-300"
                              }`}
                            >
                              {opt.scope}
                            </code>
                          </span>
                          <span className="mt-0.5 block text-[11px] text-slate-500 dark:text-slate-400">
                            {opt.description}
                          </span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <p className="flex items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
            <Shield className="h-3.5 w-3.5 shrink-0 text-violet-500" />
            Tokens cannot manage users, API tokens, AI settings, or destructive account actions.
          </p>
          <button
            type="submit"
            disabled={creating || !name.trim() || selectedScopes.length === 0}
            className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
          >
            <Plus className="h-4 w-4" />
            {creating ? "Creating..." : "Create API Token"}
          </button>
        </div>
      </form>

      {/* Existing Tokens List */}
      <div className="mt-6">
        <h3 className="mb-3 text-sm font-semibold text-slate-900 dark:text-white">
          Issued Tokens
        </h3>

        {loading ? (
          <div className="rounded-xl border border-slate-200 bg-slate-50 p-6 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-950/40 dark:text-slate-400">
            Loading API tokens...
          </div>
        ) : tokens.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50/60 p-6 text-center text-sm text-slate-500 dark:border-slate-700 dark:bg-slate-950/30 dark:text-slate-400">
            No API tokens have been created yet.
          </div>
        ) : (
          <div className="space-y-3">
            {tokens.map((token) => {
              const isConfirming = confirmRevokeId === token.id;
              const isRevoking = revokingId === token.id;
              return (
                <div
                  key={token.id}
                  className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 transition dark:border-slate-800 dark:bg-slate-950/50"
                >
                  <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-start">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="text-sm font-semibold text-slate-900 dark:text-white">
                          {token.name}
                        </p>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${STATUS_BADGE_CLASSES[token.status]}`}
                        >
                          {STATUS_LABELS[token.status]}
                        </span>
                        <code className="rounded bg-slate-200/80 px-1.5 py-0.5 font-mono text-[11px] text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                          {token.token_prefix}…
                        </code>
                      </div>

                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {token.scopes.map((scope) => (
                          <span
                            key={scope}
                            className={`rounded-md px-1.5 py-0.5 font-mono text-[11px] font-medium ${
                              scope.startsWith("write:")
                                ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                                : "bg-sky-500/15 text-sky-700 dark:text-sky-300"
                            }`}
                          >
                            {scope}
                          </span>
                        ))}
                      </div>

                      <div className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500 dark:text-slate-400">
                        <span>Created {formatDateTime(token.created_at)}</span>
                        <span>
                          Expires:{" "}
                          <strong className="font-medium text-slate-700 dark:text-slate-300">
                            {token.expires_at ? formatDate(token.expires_at) : "Never"}
                          </strong>
                        </span>
                        <span title={token.last_used_at ? formatDateTime(token.last_used_at) : undefined}>
                          Last used:{" "}
                          <strong className="font-medium text-slate-700 dark:text-slate-300">
                            {token.last_used_at ? formatRelativeTime(token.last_used_at) : "Never"}
                          </strong>
                        </span>
                        {token.revoked_at && (
                          <span className="text-rose-600 dark:text-rose-400">
                            Revoked {formatDateTime(token.revoked_at)}
                          </span>
                        )}
                      </div>
                    </div>

                    {token.status === "active" && (
                      <div className="flex shrink-0 items-center gap-2">
                        {isConfirming ? (
                          <>
                            <button
                              type="button"
                              disabled={isRevoking}
                              onClick={() => void handleRevokeToken(token)}
                              className="inline-flex items-center gap-1 rounded-lg bg-rose-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-rose-700 disabled:opacity-60"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                              {isRevoking ? "Revoking..." : "Confirm Revoke"}
                            </button>
                            <button
                              type="button"
                              disabled={isRevoking}
                              onClick={() => setConfirmRevokeId(null)}
                              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                            >
                              Cancel
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setConfirmRevokeId(token.id)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 transition hover:bg-rose-50 dark:border-rose-500/40 dark:bg-slate-900 dark:text-rose-300 dark:hover:bg-rose-950/40"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                            Revoke
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </section>
  );
}
