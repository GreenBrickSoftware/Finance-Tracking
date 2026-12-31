import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Bell,
  Check,
  CheckCheck,
  Info,
  RefreshCw,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type {
  InAppNotificationResponse,
  InAppNotificationSeverity,
  InAppNotificationType,
} from "../types/api";
import { formatRelativeTime } from "../utils/format";

interface NotificationBellProps {
  unreadCount?: number;
  onUnreadCountChange?: (count: number) => void;
  onOpenNotifications: () => void;
  popoverAlign?: "left" | "right";
}

const TYPE_LABELS: Record<InAppNotificationType, string> = {
  upcoming: "Upcoming",
  low_balance: "Low Balance",
  missed: "Missed",
  weekly_summary: "Weekly Summary",
};

function SeverityIcon({ severity }: { severity: InAppNotificationSeverity }) {
  if (severity === "danger") {
    return <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-500 dark:text-rose-400" />;
  }
  if (severity === "warning") {
    return <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-500 dark:text-amber-400" />;
  }
  return <Info className="mt-0.5 h-4 w-4 shrink-0 text-sky-500 dark:text-sky-400" />;
}

export function NotificationBell({
  unreadCount: controlledUnreadCount,
  onUnreadCountChange,
  onOpenNotifications,
  popoverAlign = "right",
}: NotificationBellProps) {
  const [internalUnreadCount, setInternalUnreadCount] = useState(0);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [items, setItems] = useState<InAppNotificationResponse[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [markingAll, setMarkingAll] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  const isControlled = controlledUnreadCount !== undefined;
  const unreadCount = isControlled ? controlledUnreadCount : internalUnreadCount;

  const updateUnreadCount = useCallback(
    (count: number) => {
      if (!isControlled) {
        setInternalUnreadCount(count);
      }
      onUnreadCountChange?.(count);
    },
    [isControlled, onUnreadCountChange]
  );

  // Lightweight fetch on mount when uncontrolled (zero polling).
  useEffect(() => {
    if (isControlled) return;
    let active = true;
    void api
      .listInAppNotifications({ limit: 1 })
      .then((res) => {
        if (active) {
          updateUnreadCount(res.unread_count);
        }
      })
      .catch(() => {
        // Silent fail for badge count.
      });
    return () => {
      active = false;
    };
  }, [isControlled, updateUnreadCount]);

  // Close on outside click or Escape key.
  useEffect(() => {
    if (!open) return;
    function handleClickOutside(event: MouseEvent) {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  const refreshNotifications = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.refreshInAppNotifications();
      setItems(res.items.slice(0, 6));
      updateUnreadCount(res.unread_count);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Unable to load notifications.");
    } finally {
      setLoading(false);
    }
  }, [updateUnreadCount]);

  function handleToggle() {
    const nextOpen = !open;
    setOpen(nextOpen);
    if (nextOpen) {
      void refreshNotifications();
    }
  }

  async function handleMarkRead(notification: InAppNotificationResponse) {
    if (notification.is_read) return;
    setBusyId(notification.id);
    try {
      const updated = await api.markInAppNotificationRead(notification.id);
      setItems((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      updateUnreadCount(Math.max(0, unreadCount - 1));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to mark notification as read.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleDismiss(notification: InAppNotificationResponse) {
    setBusyId(notification.id);
    try {
      await api.dismissInAppNotification(notification.id);
      setItems((prev) => prev.filter((item) => item.id !== notification.id));
      if (!notification.is_read) {
        updateUnreadCount(Math.max(0, unreadCount - 1));
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to dismiss notification.");
    } finally {
      setBusyId(null);
    }
  }

  async function handleMarkAllRead() {
    setMarkingAll(true);
    try {
      await api.markAllInAppNotificationsRead();
      const nowIso = new Date().toISOString();
      setItems((prev) =>
        prev.map((item) => (item.is_read ? item : { ...item, is_read: true, read_at: nowIso }))
      );
      updateUnreadCount(0);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to mark all read.");
    } finally {
      setMarkingAll(false);
    }
  }

  const badgeText = unreadCount > 99 ? "99+" : String(unreadCount);

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={handleToggle}
        aria-label={unreadCount > 0 ? `Notifications (${unreadCount} unread)` : "Notifications"}
        aria-expanded={open}
        aria-haspopup="dialog"
        title="Notifications"
        className="relative inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
      >
        <Bell className="h-4 w-4" />
        {unreadCount > 0 && (
          <span className="absolute -right-1 -top-1 flex min-h-[18px] min-w-[18px] items-center justify-center rounded-full bg-rose-600 px-1 text-[10px] font-bold leading-none text-white ring-2 ring-white dark:ring-slate-900">
            {badgeText}
          </span>
        )}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="In-app notifications"
          className={`absolute top-full z-50 mt-2 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl dark:border-slate-800 dark:bg-slate-900 ${
            popoverAlign === "left"
              ? "left-0 w-80 sm:w-96"
              : "right-0 w-[calc(100vw-2rem)] max-w-sm"
          }`}
        >
          <div className="flex items-center justify-between gap-2 border-b border-slate-200 px-4 py-3 dark:border-slate-800">
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                Notifications
              </h3>
              {unreadCount > 0 && (
                <span className="rounded-full bg-rose-500/15 px-2 py-0.5 text-[11px] font-semibold text-rose-700 dark:text-rose-300">
                  {unreadCount} unread
                </span>
              )}
            </div>
            <div className="flex items-center gap-1">
              {unreadCount > 0 && (
                <button
                  type="button"
                  disabled={markingAll || loading}
                  onClick={() => void handleMarkAllRead()}
                  title="Mark all as read"
                  className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[11px] font-semibold text-emerald-700 transition hover:bg-emerald-50 disabled:opacity-50 dark:text-emerald-300 dark:hover:bg-emerald-500/10"
                >
                  <CheckCheck className="h-3.5 w-3.5" />
                  <span>Read all</span>
                </button>
              )}
              <button
                type="button"
                disabled={loading}
                onClick={() => void refreshNotifications()}
                aria-label="Refresh notifications"
                title="Refresh notifications"
                className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-slate-500 transition hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              </button>
            </div>
          </div>

          {error && (
            <div className="border-b border-rose-500/30 bg-rose-50 px-4 py-2 text-xs text-rose-700 dark:bg-rose-950/50 dark:text-rose-200">
              {error}
            </div>
          )}

          <div className="max-h-96 divide-y divide-slate-100 overflow-y-auto dark:divide-slate-800/80">
            {loading && items.length === 0 ? (
              <div className="flex items-center justify-center gap-2 py-8 text-xs text-slate-500 dark:text-slate-400">
                <RefreshCw className="h-4 w-4 animate-spin" />
                <span>Checking household alerts...</span>
              </div>
            ) : items.length === 0 ? (
              <div className="px-4 py-8 text-center">
                <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
                  All caught up!
                </p>
                <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                  No active notifications right now.
                </p>
              </div>
            ) : (
              items.map((item) => (
                <div
                  key={item.id}
                  className={`flex items-start gap-2.5 px-4 py-3 transition ${
                    item.is_read
                      ? "bg-white dark:bg-slate-900"
                      : "bg-emerald-50/40 dark:bg-emerald-500/5"
                  }`}
                >
                  <SeverityIcon severity={item.severity} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      {!item.is_read && (
                        <span
                          className="h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-500"
                          aria-label="Unread"
                        />
                      )}
                      <p className="truncate text-xs font-semibold text-slate-900 dark:text-white">
                        {item.title}
                      </p>
                    </div>
                    <p className="mt-0.5 line-clamp-2 text-xs text-slate-600 dark:text-slate-300">
                      {item.body}
                    </p>
                    <div className="mt-1.5 flex items-center gap-2 text-[11px] text-slate-400 dark:text-slate-500">
                      <span>{TYPE_LABELS[item.notification_type] ?? item.notification_type}</span>
                      <span>•</span>
                      <span>{formatRelativeTime(item.created_at)}</span>
                    </div>
                  </div>
                  <div className="flex shrink-0 flex-col gap-1">
                    {!item.is_read && (
                      <button
                        type="button"
                        disabled={busyId === item.id}
                        onClick={() => void handleMarkRead(item)}
                        title="Mark as read"
                        aria-label="Mark as read"
                        className="inline-flex h-6 w-6 items-center justify-center rounded-md text-slate-400 transition hover:bg-emerald-500/15 hover:text-emerald-600 disabled:opacity-50 dark:hover:text-emerald-300"
                      >
                        <Check className="h-3.5 w-3.5" />
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={busyId === item.id}
                      onClick={() => void handleDismiss(item)}
                      title="Dismiss"
                      aria-label="Dismiss notification"
                      className="inline-flex h-6 w-6 items-center justify-center rounded-md text-slate-400 transition hover:bg-rose-500/15 hover:text-rose-600 disabled:opacity-50 dark:hover:text-rose-300"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>

          <div className="border-t border-slate-200 bg-slate-50 px-4 py-2.5 dark:border-slate-800 dark:bg-slate-950/60">
            <button
              type="button"
              onClick={() => {
                setOpen(false);
                onOpenNotifications();
              }}
              className="w-full rounded-lg py-1 text-center text-xs font-semibold text-emerald-700 transition hover:bg-emerald-500/10 dark:text-emerald-300"
            >
              View all notifications
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
