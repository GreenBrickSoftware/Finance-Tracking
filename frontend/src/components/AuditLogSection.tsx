import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type { AuditLogResponse } from "../types/api";
import { formatDateTime } from "../utils/format";

const PAGE_SIZE = 25;

const ENTITY_TYPE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "", label: "All Entities" },
  { value: "debt", label: "Debt Accounts" },
  { value: "payment", label: "Debt Payments" },
  { value: "debt_charge", label: "Scheduled Debt Charges" },
  { value: "asset", label: "Asset Accounts" },
  { value: "cashflow", label: "Scheduled Cashflows" },
  { value: "ledger", label: "Cashflow Ledger" },
  { value: "payoff_plan", label: "Payoff Plan" },
  { value: "member", label: "Household Members" },
  { value: "invite", label: "Invitations" },
  { value: "notification_settings", label: "Notification Settings" },
  { value: "api_token", label: "API Tokens" },
  { value: "assistant_settings", label: "AI Assistant Settings" },
  { value: "backup", label: "Backups" },
  { value: "user", label: "Auth & Account" },
];

const ACTION_PREFIX_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "", label: "All Actions" },
  { value: "debt.", label: "Debt (debt.*)" },
  { value: "payment.", label: "Payments (payment.*)" },
  { value: "charge.", label: "Debt Charges (charge.*)" },
  { value: "asset.", label: "Assets (asset.*)" },
  { value: "transaction.", label: "Transactions (transaction.*)" },
  { value: "cashflow.", label: "Cashflows (cashflow.*)" },
  { value: "ledger.", label: "Ledger (ledger.*)" },
  { value: "payoff_plan.", label: "Payoff Plan (payoff_plan.*)" },
  { value: "member.", label: "Members (member.*)" },
  { value: "invite.", label: "Invites (invite.*)" },
  { value: "notifications.", label: "Notifications (notifications.*)" },
  { value: "token.", label: "API Tokens (token.*)" },
  { value: "assistant.", label: "AI Assistant (assistant.*)" },
  { value: "backup.", label: "Backups (backup.*)" },
  { value: "auth.", label: "Authentication (auth.*)" },
];

const ENTITY_LABELS: Record<string, string> = {
  debt: "Debt",
  payment: "Payment",
  debt_charge: "Debt Charge",
  asset: "Asset",
  cashflow: "Cashflow",
  ledger: "Ledger",
  payoff_plan: "Payoff Plan",
  member: "Member",
  invite: "Invite",
  notification_settings: "Notifications",
  api_token: "API Token",
  assistant_settings: "AI Assistant",
  backup: "Backup",
  user: "User",
};

function getActionBadgeClasses(action: string): string {
  const lower = action.toLowerCase();
  if (
    lower.endsWith(".deleted") ||
    lower.endsWith(".removed") ||
    lower.endsWith(".revoked") ||
    lower.endsWith(".reversed")
  ) {
    return "bg-rose-500/15 text-rose-700 dark:text-rose-300";
  }
  if (
    lower.endsWith(".created") ||
    lower.endsWith(".accepted") ||
    lower.endsWith(".saved") ||
    lower.endsWith(".register")
  ) {
    return "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300";
  }
  if (
    lower.endsWith(".updated") ||
    lower.endsWith(".reconciled") ||
    lower.endsWith(".executed") ||
    lower.endsWith(".restored")
  ) {
    return "bg-sky-500/15 text-sky-700 dark:text-sky-300";
  }
  if (lower.startsWith("auth.") || lower.startsWith("backup.")) {
    return "bg-violet-500/15 text-violet-700 dark:text-violet-300";
  }
  return "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-200";
}

export function AuditLogSection() {
  const [items, setItems] = useState<AuditLogResponse[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [searchInput, setSearchInput] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [entityType, setEntityType] = useState("");
  const [actionFilter, setActionFilter] = useState("");

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedSearch(searchInput.trim());
      setOffset(0);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const fetchLogs = useCallback(
    async (isManualRefresh = false) => {
      if (isManualRefresh) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setError(null);
      try {
        const data = await api.listAuditLogs({
          limit: PAGE_SIZE,
          offset,
          action: actionFilter || undefined,
          entity_type: entityType || undefined,
          search: debouncedSearch || undefined,
        });
        setItems(data.items);
        setTotal(data.total);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Failed to load household audit trail.");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [offset, actionFilter, entityType, debouncedSearch]
  );

  useEffect(() => {
    void fetchLogs(false);
  }, [fetchLogs]);

  const hasActiveFilters = Boolean(debouncedSearch || entityType || actionFilter);
  const startIndex = total === 0 ? 0 : offset + 1;
  const endIndex = Math.min(offset + items.length, total);
  const hasPrev = offset > 0;
  const hasNext = offset + PAGE_SIZE < total;

  function handleClearFilters() {
    setSearchInput("");
    setDebouncedSearch("");
    setEntityType("");
    setActionFilter("");
    setOffset(0);
  }

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-violet-500/15 text-violet-600 dark:text-violet-400">
            <ClipboardList className="h-5 w-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                Household Audit Trail
              </h2>
              <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                {total.toLocaleString()} {total === 1 ? "entry" : "entries"}
              </span>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Owner-only chronological log of workspace changes, logins, and member activity
            </p>
          </div>
        </div>

        <button
          type="button"
          disabled={refreshing || loading}
          onClick={() => void fetchLogs(true)}
          className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {/* Filters Bar */}
      <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-12">
        <div className="relative sm:col-span-2 lg:col-span-5">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input
            type="text"
            aria-label="Search audit log"
            placeholder="Search summary, actor, or action..."
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            className="w-full rounded-xl border border-slate-300 bg-white py-2 pl-9 pr-8 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          />
          {searchInput && (
            <button
              type="button"
              aria-label="Clear search"
              onClick={() => {
                setSearchInput("");
                setDebouncedSearch("");
                setOffset(0);
              }}
              className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <div className="lg:col-span-3">
          <select
            aria-label="Filter by entity type"
            value={entityType}
            onChange={(e) => {
              setEntityType(e.target.value);
              setOffset(0);
            }}
            className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            {ENTITY_TYPE_OPTIONS.map((opt) => (
              <option key={opt.value || "all-entities"} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div className="lg:col-span-3">
          <select
            aria-label="Filter by action"
            value={actionFilter}
            onChange={(e) => {
              setActionFilter(e.target.value);
              setOffset(0);
            }}
            className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
          >
            {ACTION_PREFIX_OPTIONS.map((opt) => (
              <option key={opt.value || "all-actions"} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        <div className="flex items-center lg:col-span-1">
          {hasActiveFilters && (
            <button
              type="button"
              onClick={handleClearFilters}
              className="w-full rounded-xl border border-slate-300 bg-slate-50 px-2.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              Clear
            </button>
          )}
        </div>
      </div>

      {error && (
        <div className="mb-4 flex items-center justify-between gap-3 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void fetchLogs(true)}
            className="shrink-0 rounded-lg border border-rose-300 bg-white px-2.5 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50 dark:border-rose-500/40 dark:bg-rose-950 dark:text-rose-200"
          >
            Retry
          </button>
        </div>
      )}

      {loading ? (
        <div className="flex items-center justify-center gap-2 py-10 text-sm text-slate-500 dark:text-slate-400">
          <RefreshCw className="h-4 w-4 animate-spin" />
          <span>Loading audit trail...</span>
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-200 px-4 py-8 text-center dark:border-slate-800">
          <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
            {hasActiveFilters ? "No audit entries match your current filters." : "No audit entries recorded yet."}
          </p>
          {hasActiveFilters && (
            <button
              type="button"
              onClick={handleClearFilters}
              className="mt-2 text-xs font-semibold text-emerald-600 hover:underline dark:text-emerald-400"
            >
              Reset filters
            </button>
          )}
        </div>
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs dark:divide-slate-800">
              <thead>
                <tr className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  <th className="py-2.5 pr-4">Timestamp</th>
                  <th className="py-2.5 pr-4">Actor</th>
                  <th className="py-2.5 pr-4">Action</th>
                  <th className="py-2.5 pr-4">Entity</th>
                  <th className="py-2.5">Summary</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                {items.map((entry) => (
                  <tr key={entry.id} className="align-top hover:bg-slate-50/70 dark:hover:bg-slate-800/30">
                    <td className="whitespace-nowrap py-2.5 pr-4 tabular-nums text-slate-600 dark:text-slate-300">
                      {formatDateTime(entry.created_at)}
                    </td>
                    <td className="whitespace-nowrap py-2.5 pr-4">
                      <span className="inline-flex items-center rounded-md bg-slate-100 px-2 py-0.5 font-medium text-slate-800 dark:bg-slate-800 dark:text-slate-200">
                        {entry.actor_username}
                      </span>
                    </td>
                    <td className="whitespace-nowrap py-2.5 pr-4">
                      <span
                        className={`inline-flex rounded-full px-2 py-0.5 font-mono text-[11px] font-semibold ${getActionBadgeClasses(
                          entry.action
                        )}`}
                      >
                        {entry.action}
                      </span>
                    </td>
                    <td className="whitespace-nowrap py-2.5 pr-4 text-slate-600 dark:text-slate-300">
                      <span>{ENTITY_LABELS[entry.entity_type] ?? entry.entity_type}</span>
                      {entry.entity_id != null && (
                        <span className="ml-1 font-mono text-[11px] text-slate-400 dark:text-slate-500">
                          #{entry.entity_id}
                        </span>
                      )}
                    </td>
                    <td className="py-2.5 text-slate-800 dark:text-slate-200">{entry.summary}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* Pagination */}
          <div className="mt-4 flex flex-col items-center justify-between gap-3 border-t border-slate-200 pt-4 text-xs text-slate-500 dark:border-slate-800 dark:text-slate-400 sm:flex-row">
            <p className="tabular-nums">
              Showing <span className="font-semibold text-slate-700 dark:text-slate-200">{startIndex}</span>–
              <span className="font-semibold text-slate-700 dark:text-slate-200">{endIndex}</span> of{" "}
              <span className="font-semibold text-slate-700 dark:text-slate-200">{total}</span>
            </p>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={!hasPrev || loading}
                onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-semibold text-slate-700 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                Previous
              </button>
              <button
                type="button"
                disabled={!hasNext || loading}
                onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-semibold text-slate-700 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                Next
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </>
      )}
    </section>
  );
}
