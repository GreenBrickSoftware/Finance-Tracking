import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Bell,
  CalendarClock,
  CalendarDays,
  CheckCircle2,
  Eye,
  Lock,
  Mail,
  RefreshCw,
  RotateCcw,
  Send,
  Wallet,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type {
  EmailNotificationLogResponse,
  EmailNotificationRunResponse,
  EmailNotificationSettingsResponse,
  NotificationType,
  SmtpSecurity,
  UserResponse,
} from "../types/api";
import { formatCurrency, formatDate } from "../utils/format";
import { MAX_MONETARY_AMOUNT, roundMoney } from "../utils/validation";

interface EmailNotificationsSectionProps {
  user: UserResponse;
}

const UPCOMING_DAY_OPTIONS = [1, 3, 7] as const;
const LOW_BALANCE_DAY_OPTIONS = [7, 14, 21, 30] as const;
const WEEKLY_SUMMARY_DAY_OPTIONS: Array<{ value: number; label: string }> = [
  { value: 0, label: "Monday" },
  { value: 1, label: "Tuesday" },
  { value: 2, label: "Wednesday" },
  { value: 3, label: "Thursday" },
  { value: 4, label: "Friday" },
  { value: 5, label: "Saturday" },
  { value: 6, label: "Sunday" },
];

const HAS_CRLF_OR_CONTROL = /[\r\n\0]/;
const RFC1123_HOSTNAME_REGEX =
  /^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)*$/;
const IPV4_REGEX = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/;
const IPV6_REGEX = /^\[?[0-9a-fA-F:]+\]?$/;
const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

function isValidSmtpHost(host: string): boolean {
  if (!host || host.length > 255 || /[\s\r\n\0]/.test(host)) {
    return false;
  }
  const ipv4Match = IPV4_REGEX.exec(host);
  if (ipv4Match) {
    return ipv4Match.slice(1).every((part) => {
      const octet = Number.parseInt(part, 10);
      return octet >= 0 && octet <= 255;
    });
  }
  if (host.includes(":") && IPV6_REGEX.test(host)) {
    return true;
  }
  return RFC1123_HOSTNAME_REGEX.test(host);
}

function isValidEmailAddress(email: string): boolean {
  if (!email || email.length > 255 || /[\s\r\n\0]/.test(email)) {
    return false;
  }
  const atIdx = email.indexOf("@");
  if (atIdx <= 0 || atIdx !== email.lastIndexOf("@")) {
    return false;
  }
  const domain = email.slice(atIdx + 1);
  if (domain.includes("..") || domain.startsWith(".") || domain.endsWith(".")) {
    return false;
  }
  return EMAIL_REGEX.test(email);
}

const NOTIFICATION_TYPE_LABELS: Record<NotificationType, string> = {
  test: "Test",
  digest: "Digest",
  upcoming: "Upcoming",
  low_balance: "Low Balance",
  missed: "Missed",
  weekly_summary: "Weekly Summary",
};

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function EmailNotificationsSection({ user }: EmailNotificationsSectionProps) {
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  // SMTP Relay form state
  const [enabled, setEnabled] = useState(false);
  const [smtpHost, setSmtpHost] = useState("");
  const [smtpPort, setSmtpPort] = useState("587");
  const [smtpSecurity, setSmtpSecurity] = useState<SmtpSecurity>("starttls");
  const [smtpUsername, setSmtpUsername] = useState("");
  const [smtpPassword, setSmtpPassword] = useState("");
  const [hasSmtpPassword, setHasSmtpPassword] = useState(false);
  const [savedConnection, setSavedConnection] = useState<{
    host: string;
    port: string;
    security: SmtpSecurity;
    username: string;
  } | null>(null);
  const [clearPassword, setClearPassword] = useState(false);
  const [fromEmail, setFromEmail] = useState("");
  const [fromName, setFromName] = useState("Debt & Cashflow Tracker");
  const [toEmail, setToEmail] = useState("");
  const [digestHourUtc, setDigestHourUtc] = useState(13);

  // Alert Rules state
  const [upcomingEnabled, setUpcomingEnabled] = useState(true);
  const [upcomingDays, setUpcomingDays] = useState<number[]>([1, 3, 7]);
  const [lowBalanceEnabled, setLowBalanceEnabled] = useState(true);
  const [lowBalanceDays, setLowBalanceDays] = useState<number[]>([7, 14, 21, 30]);
  const [lowBalanceThreshold, setLowBalanceThreshold] = useState("0.00");
  const [missedItemsEnabled, setMissedItemsEnabled] = useState(true);
  const [weeklySummaryEnabled, setWeeklySummaryEnabled] = useState(false);
  const [weeklySummaryDay, setWeeklySummaryDay] = useState(0);

  // Last-saved server snapshot (prevents Alert Rules saves from persisting dirty SMTP edits)
  const [savedSettings, setSavedSettings] = useState<EmailNotificationSettingsResponse | null>(null);

  // Metadata & logs
  const [configured, setConfigured] = useState(false);
  const [lastSentAt, setLastSentAt] = useState<string | null>(null);
  const [lastError, setLastError] = useState<string | null>(null);
  const [recentLogs, setRecentLogs] = useState<EmailNotificationLogResponse[]>([]);

  // Action states
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [runningMode, setRunningMode] = useState<"preview" | "send" | null>(null);

  // Feedback banners
  const [smtpSuccess, setSmtpSuccess] = useState<string | null>(null);
  const [smtpError, setSmtpError] = useState<string | null>(null);
  const [alertsSuccess, setAlertsSuccess] = useState<string | null>(null);
  const [alertsError, setAlertsError] = useState<string | null>(null);

  // Preview / Run result
  const [runResult, setRunResult] = useState<EmailNotificationRunResponse | null>(null);

  const hydrateFromResponse = useCallback((data: EmailNotificationSettingsResponse) => {
    setSavedSettings(data);
    setConfigured(data.configured);
    setEnabled(data.enabled);
    setSmtpHost(data.smtp_host);
    setSmtpPort(String(data.smtp_port));
    setSmtpSecurity(data.smtp_security);
    setSmtpUsername(data.smtp_username);
    setSavedConnection({
      host: data.smtp_host.trim().toLowerCase(),
      port: String(data.smtp_port),
      security: data.smtp_security,
      username: data.smtp_username.trim(),
    });
    setHasSmtpPassword(data.has_smtp_password);
    setSmtpPassword("");
    setClearPassword(false);
    setFromEmail(data.from_email);
    setFromName(data.from_name || "Debt & Cashflow Tracker");
    setToEmail(data.to_email);
    setDigestHourUtc(data.digest_hour_utc);
    setUpcomingEnabled(data.upcoming_enabled);
    setUpcomingDays(data.upcoming_days);
    setLowBalanceEnabled(data.low_balance_enabled);
    setLowBalanceDays(data.low_balance_days);
    setLowBalanceThreshold(data.low_balance_threshold.toFixed(2));
    setMissedItemsEnabled(data.missed_items_enabled);
    setWeeklySummaryEnabled(Boolean(data.weekly_summary_enabled));
    setWeeklySummaryDay(
      Number.isInteger(data.weekly_summary_day) &&
        data.weekly_summary_day >= 0 &&
        data.weekly_summary_day <= 6
        ? data.weekly_summary_day
        : 0
    );
    setLastSentAt(data.last_sent_at);
    setLastError(data.last_error);
    setRecentLogs(data.recent_logs);
  }, []);

  const fetchSettings = useCallback(async () => {
    setLoadError(null);
    try {
      const data = await api.getNotificationSettings();
      hydrateFromResponse(data);
    } catch (err) {
      setLoadError(
        err instanceof ApiError ? err.message : "Failed to load email notification settings."
      );
    } finally {
      setLoading(false);
    }
  }, [hydrateFromResponse]);

  useEffect(() => {
    void fetchSettings();
  }, [fetchSettings]);

  function toggleDay(day: number, current: number[], setter: (next: number[]) => void) {
    if (current.includes(day)) {
      setter(current.filter((d) => d !== day));
    } else {
      setter([...current, day].sort((a, b) => a - b));
    }
  }

  function parsePortOrError(): number | null {
    const parsed = Number.parseInt(smtpPort, 10);
    if (!Number.isInteger(parsed) || parsed < 1 || parsed > 65535) {
      setSmtpError("SMTP port must be a whole number between 1 and 65535.");
      return null;
    }
    return parsed;
  }

  function parseThresholdOrError(): number | null {
    const parsed = Number.parseFloat(lowBalanceThreshold);
    if (!Number.isFinite(parsed) || parsed < 0 || parsed > MAX_MONETARY_AMOUNT) {
      setAlertsError("Low balance threshold must be between $0.00 and $999,999,999.99.");
      return null;
    }
    return roundMoney(parsed);
  }

  function validateSmtpFields(options: {
    requireHostAndFrom: boolean;
    forTestEmail?: boolean;
  }): string | null {
    if (HAS_CRLF_OR_CONTROL.test(smtpHost)) {
      return "SMTP host cannot contain line breaks or control characters.";
    }
    if (HAS_CRLF_OR_CONTROL.test(smtpUsername)) {
      return "SMTP username cannot contain line breaks or control characters.";
    }
    if (HAS_CRLF_OR_CONTROL.test(fromEmail)) {
      return "From Email cannot contain line breaks or control characters.";
    }
    if (HAS_CRLF_OR_CONTROL.test(toEmail)) {
      return "Recipient (To Email) cannot contain line breaks or control characters.";
    }
    if (HAS_CRLF_OR_CONTROL.test(fromName)) {
      return "From Name cannot contain line breaks or control characters.";
    }

    const trimmedHost = smtpHost.trim();
    const trimmedUser = smtpUsername.trim();
    const trimmedFrom = fromEmail.trim();
    const trimmedTo = toEmail.trim();
    const trimmedFromName = fromName.trim();

    if (trimmedHost) {
      if (!isValidSmtpHost(trimmedHost)) {
        return "SMTP host must be a valid hostname or IP address without spaces.";
      }
    } else if (options.requireHostAndFrom) {
      if (!options.forTestEmail || !savedSettings?.smtp_host) {
        return options.forTestEmail
          ? "SMTP host is required to send a test email."
          : "SMTP host is required when email notifications are enabled.";
      }
    }

    if (trimmedUser.length > 255) {
      return "SMTP username must be 255 characters or fewer.";
    }
    if (smtpPassword.length > 512) {
      return "SMTP password must be 512 characters or fewer.";
    }

    if (trimmedFrom) {
      if (!isValidEmailAddress(trimmedFrom)) {
        return "From Email must be a valid email address.";
      }
    } else if (options.requireHostAndFrom) {
      if (!options.forTestEmail || !savedSettings?.from_email) {
        return options.forTestEmail
          ? "From Email is required to send a test email."
          : "From Email is required when email notifications are enabled.";
      }
    }

    if (trimmedTo && !isValidEmailAddress(trimmedTo)) {
      return "Recipient (To Email) must be a valid email address.";
    }

    if (trimmedFromName.length > 150) {
      return "From Name must be 150 characters or fewer.";
    }

    return null;
  }

  async function persistSettings(origin: "smtp" | "alerts"): Promise<boolean> {
    setSmtpError(null);
    setSmtpSuccess(null);
    setAlertsError(null);
    setAlertsSuccess(null);

    if (origin === "alerts") {
      if (!savedSettings) {
        setAlertsError("Notification settings have not finished loading. Please refresh and retry.");
        return false;
      }
      const parsedThreshold = parseThresholdOrError();
      if (parsedThreshold === null) return false;

      setSaving(true);
      try {
        // Persist only Alert Rules alongside the last-saved server SMTP values so unsaved edits
        // in the SMTP Relay card are never silently committed.
        const updated = await api.saveNotificationSettings({
          enabled: savedSettings.enabled,
          smtp_host: savedSettings.smtp_host,
          smtp_port: savedSettings.smtp_port,
          smtp_security: savedSettings.smtp_security,
          smtp_username: savedSettings.smtp_username,
          smtp_password: null,
          clear_smtp_password: false,
          from_email: savedSettings.from_email,
          from_name: savedSettings.from_name || "Debt & Cashflow Tracker",
          to_email: savedSettings.to_email,
          digest_hour_utc: savedSettings.digest_hour_utc,
          upcoming_enabled: upcomingEnabled,
          upcoming_days: upcomingDays,
          low_balance_enabled: lowBalanceEnabled,
          low_balance_days: lowBalanceDays,
          low_balance_threshold: parsedThreshold,
          missed_items_enabled: missedItemsEnabled,
          weekly_summary_enabled: weeklySummaryEnabled,
          weekly_summary_day: weeklySummaryDay,
        });
        setSavedSettings(updated);
        setConfigured(updated.configured);
        setUpcomingEnabled(updated.upcoming_enabled);
        setUpcomingDays(updated.upcoming_days);
        setLowBalanceEnabled(updated.low_balance_enabled);
        setLowBalanceDays(updated.low_balance_days);
        setLowBalanceThreshold(updated.low_balance_threshold.toFixed(2));
        setMissedItemsEnabled(updated.missed_items_enabled);
        setWeeklySummaryEnabled(Boolean(updated.weekly_summary_enabled));
        setWeeklySummaryDay(updated.weekly_summary_day);
        setLastSentAt(updated.last_sent_at);
        setLastError(updated.last_error);
        setRecentLogs(updated.recent_logs);
        setAlertsSuccess("Alert rules saved.");
        return true;
      } catch (err) {
        const message =
          err instanceof ApiError ? err.message : "Failed to save alert rules.";
        setAlertsError(message);
        return false;
      } finally {
        setSaving(false);
      }
    }

    const parsedPort = parsePortOrError();
    if (parsedPort === null) return false;
    const fieldError = validateSmtpFields({ requireHostAndFrom: enabled });
    if (fieldError) {
      setSmtpError(fieldError);
      return false;
    }
    const secError = validateSmtpSecurityAndPassword(parsedPort, true);
    if (secError) {
      setSmtpError(secError);
      return false;
    }

    let alertThreshold: number;
    if (savedSettings) {
      alertThreshold = savedSettings.low_balance_threshold;
    } else {
      const parsedThreshold = parseThresholdOrError();
      if (parsedThreshold === null) return false;
      alertThreshold = parsedThreshold;
    }

    setSaving(true);
    try {
      const updated = await api.saveNotificationSettings({
        enabled,
        smtp_host: smtpHost.trim(),
        smtp_port: parsedPort,
        smtp_security: smtpSecurity,
        smtp_username: smtpUsername.trim(),
        smtp_password: smtpPassword ? smtpPassword : null,
        clear_smtp_password: clearPassword,
        from_email: fromEmail.trim(),
        from_name: fromName.trim() || "Debt & Cashflow Tracker",
        to_email: toEmail.trim(),
        digest_hour_utc: digestHourUtc,
        upcoming_enabled: savedSettings ? savedSettings.upcoming_enabled : upcomingEnabled,
        upcoming_days: savedSettings ? savedSettings.upcoming_days : upcomingDays,
        low_balance_enabled: savedSettings ? savedSettings.low_balance_enabled : lowBalanceEnabled,
        low_balance_days: savedSettings ? savedSettings.low_balance_days : lowBalanceDays,
        low_balance_threshold: alertThreshold,
        missed_items_enabled: savedSettings
          ? savedSettings.missed_items_enabled
          : missedItemsEnabled,
        weekly_summary_enabled: savedSettings
          ? savedSettings.weekly_summary_enabled
          : weeklySummaryEnabled,
        weekly_summary_day: savedSettings
          ? savedSettings.weekly_summary_day
          : weeklySummaryDay,
      });
      setSavedSettings(updated);
      setConfigured(updated.configured);
      setEnabled(updated.enabled);
      setSmtpHost(updated.smtp_host);
      setSmtpPort(String(updated.smtp_port));
      setSmtpSecurity(updated.smtp_security);
      setSmtpUsername(updated.smtp_username);
      setSavedConnection({
        host: updated.smtp_host.trim().toLowerCase(),
        port: String(updated.smtp_port),
        security: updated.smtp_security,
        username: updated.smtp_username.trim(),
      });
      setHasSmtpPassword(updated.has_smtp_password);
      setSmtpPassword("");
      setClearPassword(false);
      setFromEmail(updated.from_email);
      setFromName(updated.from_name || "Debt & Cashflow Tracker");
      setToEmail(updated.to_email);
      setDigestHourUtc(updated.digest_hour_utc);
      setLastSentAt(updated.last_sent_at);
      setLastError(updated.last_error);
      setRecentLogs(updated.recent_logs);
      setSmtpSuccess("SMTP relay and email notification settings saved.");
      return true;
    } catch (err) {
      const message =
        err instanceof ApiError ? err.message : "Failed to save email notification settings.";
      setSmtpError(message);
      return false;
    } finally {
      setSaving(false);
    }
  }

  function validateSmtpSecurityAndPassword(parsedPort: number, requireClearAllowed: boolean): string | null {
    const normalizedHost = smtpHost.trim().toLowerCase();
    const isLocalHost =
      normalizedHost === "localhost" ||
      normalizedHost === "127.0.0.1" ||
      normalizedHost === "::1" ||
      normalizedHost.endsWith(".local");
    if (smtpSecurity === "none" && normalizedHost && !isLocalHost && (smtpUsername.trim() || smtpPassword || (hasSmtpPassword && !clearPassword))) {
      return "Unencrypted SMTP (None) cannot be used with credentials on a non-local host. Choose STARTTLS or SSL/TLS.";
    }
    const connectionChanged =
      savedConnection !== null &&
      (normalizedHost !== savedConnection.host ||
        String(parsedPort) !== savedConnection.port ||
        smtpSecurity !== savedConnection.security ||
        smtpUsername.trim() !== savedConnection.username);
    if (connectionChanged && hasSmtpPassword && !smtpPassword && !(requireClearAllowed && clearPassword)) {
      return "Re-enter (or clear) the SMTP password when changing host, port, security mode, or username.";
    }
    return null;
  }

  async function handleSaveSubmit(event: FormEvent) {
    event.preventDefault();
    await persistSettings("smtp");
  }

  async function handleSendTestEmail() {
    setSmtpError(null);
    setSmtpSuccess(null);

    const parsedPort = parsePortOrError();
    if (parsedPort === null) return;
    const fieldError = validateSmtpFields({ requireHostAndFrom: true, forTestEmail: true });
    if (fieldError) {
      setSmtpError(fieldError);
      return;
    }
    const secError = validateSmtpSecurityAndPassword(parsedPort, false);
    if (secError) {
      setSmtpError(secError);
      return;
    }

    setTesting(true);
    try {
      const res = await api.sendTestNotification({
        smtp_host: smtpHost.trim() || undefined,
        smtp_port: parsedPort,
        smtp_security: smtpSecurity,
        smtp_username: smtpUsername.trim(),
        smtp_password: smtpPassword || undefined,
        from_email: fromEmail.trim() || undefined,
        from_name: fromName.trim() || undefined,
        to_email: toEmail.trim() || undefined,
      });
      if (res.success) {
        setSmtpSuccess(res.detail);
      } else {
        setSmtpError(res.detail);
      }
      await fetchSettings();
    } catch (err) {
      setSmtpError(err instanceof ApiError ? err.message : "Failed to send test email.");
    } finally {
      setTesting(false);
    }
  }

  async function handleResetSmtp() {
    setSmtpError(null);
    setSmtpSuccess(null);
    setResetting(true);
    try {
      const res = await api.resetNotificationSettings();
      setSmtpSuccess(res.detail || "SMTP relay settings reset.");
      setRunResult(null);
      await fetchSettings();
    } catch (err) {
      setSmtpError(err instanceof ApiError ? err.message : "Failed to reset SMTP settings.");
    } finally {
      setResetting(false);
    }
  }

  async function handleRunAlerts(dryRun: boolean) {
    setAlertsError(null);
    setAlertsSuccess(null);
    setRunningMode(dryRun ? "preview" : "send");
    try {
      const res = await api.runNotificationsNow({ dry_run: dryRun });
      setRunResult(res);
      if (!dryRun) {
        if (res.sent) {
          setAlertsSuccess(res.detail);
        } else if (res.skipped_as_duplicate || res.total_alerts === 0) {
          setAlertsSuccess(res.detail);
        } else {
          setAlertsError(res.detail);
        }
        await fetchSettings();
      }
    } catch (err) {
      setAlertsError(
        err instanceof ApiError ? err.message : "Failed to evaluate email notifications."
      );
    } finally {
      setRunningMode(null);
    }
  }

  const inputClassName =
    "w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white";

  const labelClassName =
    "mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400";

  if (loading) {
    return (
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center gap-2.5 text-sm text-slate-500 dark:text-slate-400">
          <RefreshCw className="h-4 w-4 animate-spin" />
          <span>Loading email notification settings...</span>
        </div>
      </section>
    );
  }

  return (
    <div className="space-y-6">
      {loadError && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          {loadError}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        {/* SMTP Relay Configuration Card */}
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div className="mb-4 flex items-start justify-between gap-3">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                <Mail className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                  Email Notifications &amp; SMTP Relay
                </h2>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Per-account SMTP relay with encrypted credentials at rest
                </p>
              </div>
            </div>

            <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-semibold text-slate-700 dark:text-slate-200">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-700 dark:bg-slate-950"
              />
              <span>{enabled ? "Enabled" : "Disabled"}</span>
            </label>
          </div>

          {smtpError && (
            <div className="mb-4 flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{smtpError}</span>
            </div>
          )}
          {smtpSuccess && (
            <div className="mb-4 flex items-start gap-2 rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{smtpSuccess}</span>
            </div>
          )}

          <form onSubmit={handleSaveSubmit} className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-3">
              <div className="sm:col-span-2">
                <label htmlFor="smtp-host" className={labelClassName}>
                  SMTP Host
                </label>
                <input
                  id="smtp-host"
                  type="text"
                  maxLength={255}
                  placeholder="smtp.mailgun.org"
                  value={smtpHost}
                  onChange={(e) => setSmtpHost(e.target.value)}
                  className={inputClassName}
                />
              </div>
              <div>
                <label htmlFor="smtp-port" className={labelClassName}>
                  Port
                </label>
                <input
                  id="smtp-port"
                  type="number"
                  min={1}
                  max={65535}
                  value={smtpPort}
                  onChange={(e) => setSmtpPort(e.target.value)}
                  className={inputClassName}
                />
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="smtp-security" className={labelClassName}>
                  Security
                </label>
                <select
                  id="smtp-security"
                  value={smtpSecurity}
                  onChange={(e) => setSmtpSecurity(e.target.value as SmtpSecurity)}
                  className={inputClassName}
                >
                  <option value="starttls">STARTTLS (Port 587)</option>
                  <option value="ssl">SSL / TLS (Port 465)</option>
                  <option value="none">None (Local / Unencrypted)</option>
                </select>
              </div>
              <div>
                <label htmlFor="digest-hour-utc" className={labelClassName}>
                  Daily Check Hour (UTC)
                </label>
                <select
                  id="digest-hour-utc"
                  value={digestHourUtc}
                  onChange={(e) => setDigestHourUtc(Number(e.target.value))}
                  className={inputClassName}
                >
                  {Array.from({ length: 24 }, (_, hour) => (
                    <option key={hour} value={hour}>
                      {String(hour).padStart(2, "0")}:00 UTC
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="smtp-username" className={labelClassName}>
                  Username
                </label>
                <input
                  id="smtp-username"
                  type="text"
                  maxLength={255}
                  autoComplete="off"
                  placeholder="Optional for open relays"
                  value={smtpUsername}
                  onChange={(e) => setSmtpUsername(e.target.value)}
                  className={inputClassName}
                />
              </div>
              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label
                    htmlFor="smtp-password"
                    className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Password
                  </label>
                  {hasSmtpPassword && !clearPassword && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
                      <Lock className="h-3 w-3" />
                      Saved
                    </span>
                  )}
                </div>
                <input
                  id="smtp-password"
                  type="password"
                  maxLength={512}
                  autoComplete="new-password"
                  placeholder={
                    hasSmtpPassword && !clearPassword
                      ? "•••••••• (leave blank to keep)"
                      : "SMTP password / app password"
                  }
                  value={smtpPassword}
                  onChange={(e) => {
                    setSmtpPassword(e.target.value);
                    if (e.target.value) setClearPassword(false);
                  }}
                  className={inputClassName}
                />
                {hasSmtpPassword && (
                  <label className="mt-1.5 inline-flex cursor-pointer items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
                    <input
                      type="checkbox"
                      checked={clearPassword}
                      onChange={(e) => {
                        setClearPassword(e.target.checked);
                        if (e.target.checked) setSmtpPassword("");
                      }}
                      className="h-3.5 w-3.5 rounded border-slate-300 text-rose-600 dark:border-slate-700"
                    />
                    <span>Clear saved password on save</span>
                  </label>
                )}
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor="smtp-from-email" className={labelClassName}>
                  From Email
                </label>
                <input
                  id="smtp-from-email"
                  type="email"
                  maxLength={255}
                  placeholder="alerts@example.com"
                  value={fromEmail}
                  onChange={(e) => setFromEmail(e.target.value)}
                  className={inputClassName}
                />
              </div>
              <div>
                <label htmlFor="smtp-from-name" className={labelClassName}>
                  From Name
                </label>
                <input
                  id="smtp-from-name"
                  type="text"
                  maxLength={150}
                  placeholder="Debt & Cashflow Tracker"
                  value={fromName}
                  onChange={(e) => setFromName(e.target.value)}
                  className={inputClassName}
                />
              </div>
            </div>

            <div>
              <label htmlFor="smtp-to-email" className={labelClassName}>
                Recipient (To Email)
              </label>
              <input
                id="smtp-to-email"
                type="email"
                maxLength={255}
                placeholder={`Leave blank to send to ${user.email}`}
                value={toEmail}
                onChange={(e) => setToEmail(e.target.value)}
                className={inputClassName}
              />
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                Active recipient:{" "}
                <span className="font-medium text-slate-700 dark:text-slate-300">
                  {toEmail.trim() || user.email}
                </span>
              </p>
            </div>

            {(lastSentAt || lastError) && (
              <div className="rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs dark:border-slate-800 dark:bg-slate-950/60">
                {lastSentAt && (
                  <p className="text-slate-600 dark:text-slate-300">
                    Last delivered: <span className="font-medium">{formatDateTime(lastSentAt)}</span>
                  </p>
                )}
                {lastError && (
                  <p className="mt-1 text-rose-600 dark:text-rose-400">
                    Last error: {lastError}
                  </p>
                )}
              </div>
            )}

            <div className="flex flex-wrap items-center gap-2.5 pt-1">
              <button
                type="submit"
                disabled={saving}
                className="rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                {saving ? "Saving..." : "Save Settings"}
              </button>

              <button
                type="button"
                disabled={testing || saving}
                onClick={() => void handleSendTestEmail()}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm font-semibold text-slate-800 transition hover:bg-slate-100 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
              >
                <Send className="h-4 w-4" />
                {testing ? "Sending..." : "Send Test Email"}
              </button>

              {configured && (
                <button
                  type="button"
                  disabled={resetting || saving}
                  onClick={() => void handleResetSmtp()}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-rose-300 bg-white px-3.5 py-2.5 text-sm font-semibold text-rose-700 transition hover:bg-rose-50 disabled:opacity-60 dark:border-rose-500/40 dark:bg-slate-900 dark:text-rose-300 dark:hover:bg-rose-950/40"
                >
                  <RotateCcw className="h-4 w-4" />
                  {resetting ? "Resetting..." : "Reset SMTP"}
                </button>
              )}
            </div>
          </form>
        </section>

        {/* Alert Rules & Preview Card */}
        <section className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div className="space-y-5">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-500/15 text-amber-600 dark:text-amber-400">
                <Bell className="h-5 w-5" />
              </div>
              <div>
                <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                  Alert Rules &amp; Digest Preview
                </h2>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Configure horizons for upcoming bills, low-balance forecasts, and missed items
                </p>
              </div>
            </div>

            {alertsError && (
              <div className="flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{alertsError}</span>
              </div>
            )}
            {alertsSuccess && (
              <div className="flex items-start gap-2 rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{alertsSuccess}</span>
              </div>
            )}

            {/* Upcoming Items Rule */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <CalendarClock className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
                  <span className="text-sm font-semibold text-slate-900 dark:text-white">
                    Upcoming Items
                  </span>
                </div>
                <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
                  <input
                    type="checkbox"
                    checked={upcomingEnabled}
                    onChange={(e) => setUpcomingEnabled(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-700"
                  />
                  <span>Active</span>
                </label>
              </div>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                Scheduled cashflows and unlinked debt due dates within selected horizons:
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                {UPCOMING_DAY_OPTIONS.map((day) => {
                  const selected = upcomingDays.includes(day);
                  return (
                    <button
                      key={day}
                      type="button"
                      disabled={!upcomingEnabled}
                      onClick={() => toggleDay(day, upcomingDays, setUpcomingDays)}
                      className={`rounded-full px-3 py-1.5 text-xs font-semibold transition ${
                        selected
                          ? "bg-emerald-600 text-white dark:bg-emerald-500 dark:text-slate-950"
                          : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
                      } disabled:cursor-not-allowed disabled:opacity-50`}
                    >
                      {day} {day === 1 ? "day" : "days"}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Low Balance Forecast Rule */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Wallet className="h-4 w-4 text-amber-600 dark:text-amber-400" />
                  <span className="text-sm font-semibold text-slate-900 dark:text-white">
                    Low Balance Forecast
                  </span>
                </div>
                <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
                  <input
                    type="checkbox"
                    checked={lowBalanceEnabled}
                    onChange={(e) => setLowBalanceEnabled(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-700"
                  />
                  <span>Active</span>
                </label>
              </div>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                Alert when projected liquid checking &amp; savings drop below your threshold:
              </p>
              <div className="mt-3 flex flex-wrap gap-2">
                {LOW_BALANCE_DAY_OPTIONS.map((day) => {
                  const selected = lowBalanceDays.includes(day);
                  return (
                    <button
                      key={day}
                      type="button"
                      disabled={!lowBalanceEnabled}
                      onClick={() => toggleDay(day, lowBalanceDays, setLowBalanceDays)}
                      className={`rounded-full px-3 py-1.5 text-xs font-semibold transition ${
                        selected
                          ? "bg-amber-600 text-white dark:bg-amber-500 dark:text-slate-950"
                          : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
                      } disabled:cursor-not-allowed disabled:opacity-50`}
                    >
                      {day} days
                    </button>
                  );
                })}
              </div>
              <div className="mt-3">
                <label htmlFor="low-balance-threshold" className={labelClassName}>
                  Low Balance Threshold ($)
                </label>
                <input
                  id="low-balance-threshold"
                  type="number"
                  min={0}
                  max={MAX_MONETARY_AMOUNT}
                  step="0.01"
                  disabled={!lowBalanceEnabled}
                  value={lowBalanceThreshold}
                  onChange={(e) => setLowBalanceThreshold(e.target.value)}
                  className={`${inputClassName} max-w-[200px] disabled:opacity-50`}
                />
              </div>
            </div>

            {/* Missed / Overdue Recorded Items Rule */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 text-rose-600 dark:text-rose-400" />
                  <span className="text-sm font-semibold text-slate-900 dark:text-white">
                    Missed / Overdue Recorded Items
                  </span>
                </div>
                <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
                  <input
                    type="checkbox"
                    checked={missedItemsEnabled}
                    onChange={(e) => setMissedItemsEnabled(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-700"
                  />
                  <span>Active</span>
                </label>
              </div>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                Flags scheduled cashflows past their due date without a ledger entry and active debts
                missing a payment in the current cycle.
              </p>
            </div>

            {/* Weekly Summary Email Rule */}
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <CalendarDays className="h-4 w-4 text-sky-600 dark:text-sky-400" />
                  <span className="text-sm font-semibold text-slate-900 dark:text-white">
                    Weekly Summary Email
                  </span>
                </div>
                <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
                  <input
                    type="checkbox"
                    checked={weeklySummaryEnabled}
                    onChange={(e) => setWeeklySummaryEnabled(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-700"
                  />
                  <span>Active</span>
                </label>
              </div>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                Sends a weekly household recap of balances, upcoming obligations, and recent debt
                progress at your configured UTC check hour.
              </p>
              <div className="mt-3">
                <label htmlFor="weekly-summary-day" className={labelClassName}>
                  Delivery Day of Week
                </label>
                <select
                  id="weekly-summary-day"
                  disabled={!weeklySummaryEnabled}
                  value={weeklySummaryDay}
                  onChange={(e) => setWeeklySummaryDay(Number(e.target.value))}
                  className={`${inputClassName} max-w-[200px] disabled:opacity-50`}
                >
                  {WEEKLY_SUMMARY_DAY_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
          </div>

          <div className="mt-5 space-y-4">
            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="button"
                disabled={saving}
                onClick={() => void persistSettings("alerts")}
                className="rounded-xl bg-slate-900 px-3.5 py-2.5 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:opacity-60 dark:bg-slate-100 dark:text-slate-950 dark:hover:bg-white"
              >
                {saving ? "Saving..." : "Save Rules"}
              </button>

              <button
                type="button"
                disabled={runningMode !== null}
                onClick={() => void handleRunAlerts(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm font-semibold text-slate-800 transition hover:bg-slate-100 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
              >
                <Eye className="h-4 w-4" />
                {runningMode === "preview" ? "Checking..." : "Preview Alerts"}
              </button>

              <button
                type="button"
                disabled={runningMode !== null}
                onClick={() => void handleRunAlerts(false)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2.5 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                <Send className="h-4 w-4" />
                {runningMode === "send" ? "Sending..." : "Send Digest Now"}
              </button>
            </div>

            {/* Inline Alert Preview Panel */}
            {runResult && (
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-700 dark:bg-slate-950/70">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-xs font-semibold uppercase tracking-wide text-slate-700 dark:text-slate-200">
                    {runResult.dry_run ? "Alert Preview" : "Last Run Result"} ({runResult.total_alerts}{" "}
                    {runResult.total_alerts === 1 ? "alert" : "alerts"})
                  </p>
                  <span className="text-xs text-slate-500 dark:text-slate-400">
                    As of {formatDate(runResult.as_of_date)}
                  </span>
                </div>
                <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
                  {runResult.detail}
                </p>

                {runResult.missed_items.length > 0 && (
                  <div className="mt-3 space-y-1.5">
                    <p className="text-xs font-semibold text-rose-700 dark:text-rose-400">
                      Missed / Overdue ({runResult.missed_items.length})
                    </p>
                    <ul className="space-y-1">
                      {runResult.missed_items.map((item) => (
                        <li
                          key={item.dedupe_key}
                          className="flex items-center justify-between gap-2 rounded-lg bg-rose-50 px-2.5 py-1.5 text-xs text-rose-900 dark:bg-rose-950/40 dark:text-rose-200"
                        >
                          <span className="truncate font-medium">
                            {item.title} · {item.days_overdue}d overdue ({formatDate(item.due_date)})
                          </span>
                          <span className="shrink-0 font-semibold">
                            {formatCurrency(item.amount)}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {runResult.low_balance_alerts.length > 0 && (
                  <div className="mt-3 space-y-1.5">
                    <p className="text-xs font-semibold text-amber-700 dark:text-amber-400">
                      Low Balance Warnings ({runResult.low_balance_alerts.length})
                    </p>
                    <ul className="space-y-1">
                      {runResult.low_balance_alerts.map((alert) => (
                        <li
                          key={alert.dedupe_key}
                          className="flex items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-900 dark:bg-amber-950/40 dark:text-amber-200"
                        >
                          <span className="truncate font-medium">
                            {alert.horizon_days}d window · Breach {formatDate(alert.first_breach_date)}{" "}
                            (threshold {formatCurrency(alert.threshold)})
                          </span>
                          <span className="shrink-0 font-semibold">
                            Low {formatCurrency(alert.lowest_balance)}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {runResult.upcoming_items.length > 0 && (
                  <div className="mt-3 space-y-1.5">
                    <p className="text-xs font-semibold text-emerald-700 dark:text-emerald-400">
                      Upcoming Items ({runResult.upcoming_items.length})
                    </p>
                    <ul className="space-y-1">
                      {runResult.upcoming_items.map((item) => (
                        <li
                          key={item.dedupe_key}
                          className="flex items-center justify-between gap-2 rounded-lg bg-emerald-50 px-2.5 py-1.5 text-xs text-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-200"
                        >
                          <span className="truncate font-medium">
                            {item.title} · {formatDate(item.due_date)} (
                            {item.days_until === 0 ? "today" : `in ${item.days_until}d`})
                          </span>
                          <span className="shrink-0 font-semibold">
                            {formatCurrency(item.amount)}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
          </div>
        </section>
      </div>

      {/* Recent Delivery Log */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-4 flex items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900 dark:text-white">
              Recent Email Delivery Log
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Latest 20 SMTP test messages and scheduled or manual alert digests
            </p>
          </div>
          <button
            type="button"
            onClick={() => void fetchSettings()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Refresh
          </button>
        </div>

        {recentLogs.length === 0 ? (
          <p className="rounded-xl border border-dashed border-slate-200 px-4 py-6 text-center text-sm text-slate-500 dark:border-slate-800 dark:text-slate-400">
            No emails have been sent yet. Configure your SMTP relay and click{" "}
            <span className="font-medium">Send Test Email</span> to verify deliverability.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs dark:divide-slate-800">
              <thead>
                <tr className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  <th className="py-2.5 pr-4">Timestamp</th>
                  <th className="py-2.5 pr-4">Type</th>
                  <th className="py-2.5 pr-4">Subject &amp; Recipient</th>
                  <th className="py-2.5 pr-4">Status</th>
                  <th className="py-2.5">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800/70">
                {recentLogs.map((log) => (
                  <tr key={log.id} className="align-top">
                    <td className="whitespace-nowrap py-2.5 pr-4 text-slate-600 dark:text-slate-300">
                      {formatDateTime(log.sent_at)}
                    </td>
                    <td className="whitespace-nowrap py-2.5 pr-4">
                      <span className="inline-flex rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-700 dark:bg-slate-800 dark:text-slate-200">
                        {NOTIFICATION_TYPE_LABELS[log.notification_type] ?? log.notification_type}
                      </span>
                    </td>
                    <td className="py-2.5 pr-4">
                      <p className="font-medium text-slate-900 dark:text-white">{log.subject}</p>
                      <p className="text-[11px] text-slate-500 dark:text-slate-400">
                        To: {log.recipient}
                      </p>
                    </td>
                    <td className="whitespace-nowrap py-2.5 pr-4">
                      {log.status === "sent" ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2.5 py-0.5 font-semibold text-emerald-700 dark:text-emerald-300">
                          Sent
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded-full bg-rose-500/15 px-2.5 py-0.5 font-semibold text-rose-700 dark:text-rose-300">
                          Failed
                        </span>
                      )}
                    </td>
                    <td className="py-2.5 text-slate-600 dark:text-slate-300">
                      {log.error_message ? (
                        <span className="text-rose-600 dark:text-rose-400">
                          {log.error_message}
                        </span>
                      ) : (
                        <span className="text-slate-400 dark:text-slate-500">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
