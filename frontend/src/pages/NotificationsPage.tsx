import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Bell,
  Check,
  CheckCheck,
  Info,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type {
  InAppNotificationResponse,
  InAppNotificationSeverity,
  InAppNotificationType,
} from "../types/api";
import { formatDateTime, formatRelativeTime } from "../utils/format";

interface NotificationsPageProps {
  onUnreadCountChange?: (count: number) => void;
}

const TYPE_LABELS: Record<InAppNotificationType, string> = {
  upcoming: "Upcoming",
  low_balance: "Low Balance",
  missed: "Missed",
  weekly_summary: "Weekly Summary",
};

const TYPE_OPTIONS: Array<{ value: "all" | InAppNotificationType; label: string }> = [
  { value: "all", label: "All Types" },
  { value: "missed", label: "Missed" },
  { value: "low_balance", label: "Low Balance" },
  { value: "upcoming", label: "Upcoming" },
  { value: "weekly_summary", label: "Weekly Summary" },
];

const SEVERITY_OPTIONS: Array<{ value: "all" | InAppNotificationSeverity; label: string }> = [
  { value: "all", label: "All Severities" },
  { value: "danger", label: "Urgent" },
  { value: "warning", label: "Warning" },
  { value: "info", label: "Info" },
];

function getSeverityStyles(severity: InAppNotificationSeverity): {
  badge: string;
  accent: string;
  iconBg: string;
  label: string;
} {
  if (severity === "danger") {
    return {
      badge: "bg-rose-500/15 text-rose-700 dark:text-rose-300",
      accent: "border-l-rose-500",
      iconBg: "bg-rose-500/15 text-rose-600 dark:text-rose-400",
      label: "Urgent",
    };
  }
  if (severity === "warning") {
    return {
      badge: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
      accent: "border-l-amber-500",
      iconBg: "bg-amber-500/15 text-amber-600 dark:text-amber-400",
      label: "Warning",
    };
  }
  return {
    badge: "bg-sky-500/15 text-sky-700 dark:text-sky-300",
    accent: "border-l-sky-500",
    iconBg: "bg-sky-500/15 text-sky-600 dark:text-sky-400",
    label: "Info",
  };
}

function SeverityGlyph({ severity }: { severity: InAppNotificationSeverity }) {
  if (severity === "danger") return <AlertTriangle className="h-4 w-4" />;
  if (severity === "warning") return <AlertCircle className="h-4 w-4" />;
  return <Info className="h-4 w-4" />;
}

export function NotificationsPage({ onUnreadCountChange }: NotificationsPageProps) {
  const [items, setItems] = useState<InAppNotificationResponse[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [markingAll, setMarkingAll] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Filters
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [typeFilter, setTypeFilter] = useState<"all" | InAppNotificationType>("all");
  const [severityFilter, setSeverityFilter] = useState<"all" | InAppNotificationSeverity>("all");

  const syncCounts = useCallback(
    (nextUnread: number, nextTotal?: number) => {
      setUnreadCount(nextUnread);
      if (nextTotal !== undefined) {
        setTotal(nextTotal);
      }
      onUnreadCountChange?.(nextUnread);
    },
    [onUnreadCountChange]
  );

  const loadNotifications = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listInAppNotifications({ unread_only: unreadOnly, limit: 100 });
      setItems(res.items);
      syncCounts(res.unread_count, res.total);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load notifications.");
    } finally {
      setLoading(false);
    }
  }, [unreadOnly, syncCounts]);

  useEffect(() => {
    void loadNotifications();
  }, [loadNotifications]);

  async function handleRefreshAlerts() {
    setRefreshing(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.refreshInAppNotifications();
      const filtered = unreadOnly ? res.items.filter((item) => !item.is_read) : res.items;
      setItems(filtered);
      syncCounts(res.unread_count, res.total);
      setNotice("Household alerts evaluated and up to date.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to refresh alerts.");
    } finally {
      setRefreshing(false);
    }
  }

  async function handleMarkRead(item: InAppNotificationResponse) {
    if (item.is_read) return;
    setBusyId(item.id);
    setError(null);
    try {
      const updated = await api.markInAppNotificationRead(item.id);
      setItems((prev) =>
        unreadOnly
          ? prev.filter((row) => row.id !== updated.id)
          : prev.map((row) => (row.id === updated.id ? updated : row))
      );
      syncCounts(Math.max(0, unreadCount - 1));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to mark notification as read.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleMarkAllRead() {
    setMarkingAll(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.markAllInAppNotificationsRead();
      const nowIso = new Date().toISOString();
      setItems((prev) =>
        unreadOnly
          ? []
          : prev.map((row) => (row.is_read ? row : { ...row, is_read: true, read_at: nowIso }))
      );
      syncCounts(0);
      setNotice(res.detail || "All notifications marked as read.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to mark all notifications read.");
    } finally {
      setMarkingAll(false);
    }
  }

  async function handleDismiss(item: InAppNotificationResponse) {
    setBusyId(item.id);
    setError(null);
    try {
      await api.dismissInAppNotification(item.id);
      setItems((prev) => prev.filter((row) => row.id !== item.id));
      const nextUnread = item.is_read ? unreadCount : Math.max(0, unreadCount - 1);
      syncCounts(nextUnread, Math.max(0, total - 1));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to dismiss notification.");
    } finally {
      setBusyId(null);
    }
  }

  const visibleItems = useMemo(() => {
    return items.filter((item) => {
      if (typeFilter !== "all" && item.notification_type !== typeFilter) return false;
      if (severityFilter !== "all" && item.severity !== severityFilter) return false;
      return true;
    });
  }, [items, typeFilter, severityFilter]);

  const hasSubFilters = typeFilter !== "all" || severityFilter !== "all";

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
              Notifications
            </h1>
            {unreadCount > 0 && (
              <span className="rounded-full bg-rose-500/15 px-2.5 py-0.5 text-xs font-semibold text-rose-700 dark:text-rose-300">
                {unreadCount} unread
              </span>
            )}
          </div>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            In-app alerts for upcoming bills, low-balance forecasts, missed payments, and weekly
            summaries.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={refreshing || loading}
            onClick={() => void handleRefreshAlerts()}
            className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? "animate-spin" : ""}`} />
            {refreshing ? "Refreshing..." : "Refresh Alerts"}
          </button>

          <button
            type="button"
            disabled={unreadCount === 0 || markingAll}
            onClick={() => void handleMarkAllRead()}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm font-semibold text-slate-800 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
          >
            <CheckCheck className="h-4 w-4" />
            {markingAll ? "Marking..." : "Mark All Read"}
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
          <button
            type="button"
            onClick={() => void loadNotifications()}
            className="shrink-0 rounded-lg border border-rose-300 bg-white px-2.5 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50 dark:border-rose-500/40 dark:bg-rose-950 dark:text-rose-200"
          >
            Retry
          </button>
        </div>
      )}

      {notice && (
        <div className="flex items-center justify-between gap-2 rounded-xl border border-emerald-500/40 bg-emerald-50 px-4 py-2.5 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
          <span>{notice}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="text-xs font-semibold underline-offset-2 hover:underline"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Filter Controls */}
      <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div
            role="group"
            aria-label="Read status filter"
            className="inline-flex rounded-xl bg-slate-100 p-1 dark:bg-slate-950"
          >
            <button
              type="button"
              onClick={() => setUnreadOnly(false)}
              className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                !unreadOnly
                  ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                  : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
              }`}
            >
              All ({total})
            </button>
            <button
              type="button"
              onClick={() => setUnreadOnly(true)}
              className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                unreadOnly
                  ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                  : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
              }`}
            >
              Unread ({unreadCount})
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Filter by notification type"
              value={typeFilter}
              onChange={(e) => setTypeFilter(e.target.value as "all" | InAppNotificationType)}
              className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200"
            >
              {TYPE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by severity"
              value={severityFilter}
              onChange={(e) =>
                setSeverityFilter(e.target.value as "all" | InAppNotificationSeverity)
              }
              className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200"
            >
              {SEVERITY_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>

            {hasSubFilters && (
              <button
                type="button"
                onClick={() => {
                  setTypeFilter("all");
                  setSeverityFilter("all");
                }}
                className="rounded-xl border border-slate-300 bg-slate-50 px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                Reset
              </button>
            )}
          </div>
        </div>
      </section>

      {/* Notification Feed */}
      {loading ? (
        <div className="flex items-center justify-center gap-2 rounded-2xl border border-slate-200 bg-white py-14 text-sm text-slate-500 shadow-sm dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
          <RefreshCw className="h-4 w-4 animate-spin" />
          <span>Loading notifications...</span>
        </div>
      ) : visibleItems.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white px-6 py-14 text-center dark:border-slate-800 dark:bg-slate-900">
          <div className="mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
            <Bell className="h-6 w-6" />
          </div>
          <h2 className="text-base font-semibold text-slate-900 dark:text-white">
            {unreadOnly
              ? "No unread notifications"
              : hasSubFilters
                ? "No notifications match these filters"
                : "You\u2019re all caught up!"}
          </h2>
          <p className="mt-1 max-w-md text-xs text-slate-500 dark:text-slate-400">
            {hasSubFilters
              ? "Try clearing your type or severity filters to view other notifications."
              : "Click Refresh Alerts to evaluate upcoming bills, low-balance projections, and overdue items."}
          </p>
          <div className="mt-4 flex flex-wrap justify-center gap-2">
            {hasSubFilters && (
              <button
                type="button"
                onClick={() => {
                  setTypeFilter("all");
                  setSeverityFilter("all");
                }}
                className="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                Clear Filters
              </button>
            )}
            <button
              type="button"
              disabled={refreshing}
              onClick={() => void handleRefreshAlerts()}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
              Refresh Alerts
            </button>
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          {visibleItems.map((item) => {
            const styles = getSeverityStyles(item.severity);
            return (
              <article
                key={item.id}
                className={`rounded-2xl border border-l-4 p-4 shadow-sm transition sm:p-5 ${styles.accent} ${
                  item.is_read
                    ? "border-slate-200 bg-white/80 dark:border-slate-800 dark:bg-slate-900/70"
                    : "border-emerald-200 bg-white dark:border-slate-700 dark:bg-slate-900"
                }`}
              >
                <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                  <div className="flex items-start gap-3">
                    <div
                      className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${styles.iconBg}`}
                    >
                      <SeverityGlyph severity={item.severity} />
                    </div>
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        {!item.is_read && (
                          <span className="h-2 w-2 rounded-full bg-emerald-500" aria-label="Unread" />
                        )}
                        <h2
                          className={`text-sm font-semibold ${
                            item.is_read
                              ? "text-slate-700 dark:text-slate-300"
                              : "text-slate-900 dark:text-white"
                          }`}
                        >
                          {item.title}
                        </h2>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${styles.badge}`}
                        >
                          {styles.label}
                        </span>
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                          {TYPE_LABELS[item.notification_type] ?? item.notification_type}
                        </span>
                      </div>

                      <p className="mt-1.5 whitespace-pre-line text-sm text-slate-600 dark:text-slate-300">
                        {item.body}
                      </p>

                      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-400 dark:text-slate-500">
                        <span title={formatDateTime(item.created_at)}>
                          {formatRelativeTime(item.created_at)} ({formatDateTime(item.created_at)})
                        </span>
                        {item.is_read && item.read_at && (
                          <span>• Read {formatDateTime(item.read_at)}</span>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-2 sm:pl-4">
                    {!item.is_read && (
                      <button
                        type="button"
                        disabled={busyId === item.id}
                        onClick={() => void handleMarkRead(item)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-300 bg-emerald-50 px-2.5 py-1.5 text-xs font-semibold text-emerald-700 transition hover:bg-emerald-100 disabled:opacity-50 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300 dark:hover:bg-emerald-500/20"
                      >
                        <Check className="h-3.5 w-3.5" />
                        Mark read
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={busyId === item.id}
                      onClick={() => void handleDismiss(item)}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-600 transition hover:border-rose-300 hover:bg-rose-50 hover:text-rose-700 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:border-rose-500/40 dark:hover:bg-rose-950/40 dark:hover:text-rose-300"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Dismiss
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}
