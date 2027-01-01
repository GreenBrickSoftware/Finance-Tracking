import {
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import {
  AlertTriangle,
  Bell,
  CheckCircle2,
  Database,
  Download,
  FileJson,
  FileSpreadsheet,
  KeyRound,
  Shield,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  User,
  type LucideIcon,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { AiAssistantSettingsSection } from "../components/AiAssistantSettingsSection";
import { ApiTokensSection } from "../components/ApiTokensSection";
import { AuditLogSection } from "../components/AuditLogSection";
import { BackupRestoreSection } from "../components/BackupRestoreSection";
import { CashflowForecastDefaultsSection } from "../components/CashflowForecastDefaultsSection";
import { EmailNotificationsSection } from "../components/EmailNotificationsSection";
import { UsersAndAccessSection } from "../components/UsersAndAccessSection";
import type { UserResponse } from "../types/api";
import { formatDate } from "../utils/format";

interface SettingsPageProps {
  user: UserResponse;
  onAccountDeleted: () => void;
  onAssistantStatusChanged?: () => void;
}

type SettingsTabId =
  | "account"
  | "preferences"
  | "alerts"
  | "ai-assistant"
  | "access-audit"
  | "data";

interface SettingsTabConfig {
  id: SettingsTabId;
  label: string;
  icon: LucideIcon;
  ownerOnly?: boolean;
}

const SETTINGS_TABS: readonly SettingsTabConfig[] = [
  { id: "account", label: "Account", icon: User },
  { id: "preferences", label: "Preferences", icon: SlidersHorizontal },
  { id: "alerts", label: "Alerts", icon: Bell, ownerOnly: true },
  { id: "ai-assistant", label: "AI Assistant", icon: Sparkles, ownerOnly: true },
  { id: "access-audit", label: "Access & Audit", icon: Shield, ownerOnly: true },
  { id: "data", label: "Data", icon: Database },
];

export function SettingsPage({
  user,
  onAccountDeleted,
  onAssistantStatusChanged,
}: SettingsPageProps) {
  const isOwner = user.role === "owner";
  const roleLabel =
    user.role === "owner" ? "Owner" : user.role === "full" ? "Full" : "Read Only";

  const visibleTabs = useMemo(
    () => SETTINGS_TABS.filter((tab) => !tab.ownerOnly || isOwner),
    [isOwner]
  );
  const [activeTab, setActiveTab] = useState<SettingsTabId>("account");
  const resolvedActiveTab: SettingsTabId = visibleTabs.some((tab) => tab.id === activeTab)
    ? activeTab
    : "account";
  const tabRefs = useRef<Partial<Record<SettingsTabId, HTMLButtonElement | null>>>({});
  // Password change state
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [savingPassword, setSavingPassword] = useState(false);
  const [passwordSuccess, setPasswordSuccess] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);

  // Export & restore refresh state
  const [exporting, setExporting] = useState<"json" | "csv" | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [notificationsRefreshKey, setNotificationsRefreshKey] = useState(0);

  // Account deletion confirmation state
  const [showDeleteConfirm, setShowDeleteConfirm] = useState(false);
  const [deleteConfirmText, setDeleteConfirmText] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  async function handlePasswordSubmit(event: FormEvent) {
    event.preventDefault();
    setPasswordError(null);
    setPasswordSuccess(null);

    if (newPassword !== confirmPassword) {
      setPasswordError("New password and confirmation do not match.");
      return;
    }

    setSavingPassword(true);
    try {
      const res = await api.updatePassword({
        current_password: currentPassword,
        new_password: newPassword,
      });
      setPasswordSuccess(res.detail || "Password updated successfully.");
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
    } catch (err) {
      setPasswordError(err instanceof ApiError ? err.message : "Failed to update password.");
    } finally {
      setSavingPassword(false);
    }
  }

  async function handleExport(format: "json" | "csv") {
    setExportError(null);
    setExporting(format);
    try {
      await api.downloadExport(format);
    } catch (err) {
      setExportError(err instanceof ApiError ? err.message : "Failed to export account data.");
    } finally {
      setExporting(null);
    }
  }

  async function handleDeleteAccount(event: FormEvent) {
    event.preventDefault();
    if (deleteConfirmText.trim() !== user.username) {
      setDeleteError(`Please type "${user.username}" to confirm permanent deletion.`);
      return;
    }

    setDeleteError(null);
    setDeleting(true);
    try {
      await api.deleteAccount();
      onAccountDeleted();
    } catch (err) {
      setDeleteError(err instanceof ApiError ? err.message : "Failed to delete account.");
      setDeleting(false);
    }
  }

  function handleTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, currentIndex: number) {
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") {
      nextIndex = (currentIndex + 1) % visibleTabs.length;
    } else if (event.key === "ArrowLeft") {
      nextIndex = (currentIndex - 1 + visibleTabs.length) % visibleTabs.length;
    } else if (event.key === "Home") {
      nextIndex = 0;
    } else if (event.key === "End") {
      nextIndex = visibleTabs.length - 1;
    }

    if (nextIndex === null) {
      return;
    }

    event.preventDefault();
    const nextTab = visibleTabs[nextIndex];
    setActiveTab(nextTab.id);
    const nextButton = tabRefs.current[nextTab.id];
    nextButton?.focus();
    nextButton?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
          Account Settings
        </h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          {isOwner
            ? "Manage your account, forecast preferences, email alerts, AI assistant, workspace access, and data backups."
            : "Manage your profile, password, forecast preferences, and data exports."}
        </p>
      </div>

      {/* Accessible Top Tabs */}
      <div className="-mx-4 border-b border-slate-200 px-4 dark:border-slate-800 sm:mx-0 sm:px-0">
        <div
          role="tablist"
          aria-label="Settings sections"
          aria-orientation="horizontal"
          className="flex items-center gap-1 overflow-x-auto pb-px pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        >
          {visibleTabs.map((tab, index) => {
            const Icon = tab.icon;
            const isActive = tab.id === resolvedActiveTab;
            return (
              <button
                key={tab.id}
                id={`settings-tab-${tab.id}`}
                ref={(el) => {
                  tabRefs.current[tab.id] = el;
                }}
                type="button"
                role="tab"
                aria-selected={isActive}
                aria-controls={`settings-panel-${tab.id}`}
                tabIndex={isActive ? 0 : -1}
                onClick={() => setActiveTab(tab.id)}
                onKeyDown={(event) => handleTabKeyDown(event, index)}
                className={`group relative inline-flex shrink-0 items-center gap-2 whitespace-nowrap rounded-t-xl px-3.5 py-2.5 text-sm font-medium transition focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-emerald-500 ${
                  isActive
                    ? "bg-emerald-500/10 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
                    : "text-slate-600 hover:bg-slate-100/80 hover:text-slate-900 dark:text-slate-400 dark:hover:bg-slate-800/70 dark:hover:text-slate-100"
                }`}
              >
                <Icon
                  aria-hidden="true"
                  className={`h-4 w-4 shrink-0 transition-colors ${
                    isActive
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-slate-400 group-hover:text-slate-600 dark:text-slate-500 dark:group-hover:text-slate-300"
                  }`}
                />
                <span>{tab.label}</span>
                {isActive && (
                  <span
                    aria-hidden="true"
                    className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-emerald-600 dark:bg-emerald-400"
                  />
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Active Tab Panel */}
      <div
        id={`settings-panel-${resolvedActiveTab}`}
        role="tabpanel"
        aria-labelledby={`settings-tab-${resolvedActiveTab}`}
        tabIndex={0}
        className="space-y-6 focus:outline-none focus-visible:rounded-2xl focus-visible:ring-2 focus-visible:ring-emerald-500/40"
      >
        {resolvedActiveTab === "account" && (
          <>
            {/* Profile Overview */}
            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="mb-4 flex items-center gap-2.5">
                <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                  <ShieldCheck className="h-5 w-5" />
                </div>
                <div>
                  <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                    Profile
                  </h2>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Authenticated with HTTP-only session cookie
                  </p>
                </div>
              </div>

              <dl className="grid gap-4 sm:grid-cols-4">
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 dark:border-slate-800 dark:bg-slate-950/60">
                  <dt className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Username
                  </dt>
                  <dd className="mt-1 text-sm font-semibold text-slate-900 dark:text-white">
                    {user.username}
                  </dd>
                </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 dark:border-slate-800 dark:bg-slate-950/60">
                  <dt className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Email
                  </dt>
                  <dd className="mt-1 truncate text-sm font-semibold text-slate-900 dark:text-white">
                    {user.email}
                  </dd>
                </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 dark:border-slate-800 dark:bg-slate-950/60">
                  <dt className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Role
                  </dt>
                  <dd className="mt-1 text-sm font-semibold text-slate-900 dark:text-white">
                    {roleLabel}
                  </dd>
                </div>
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 dark:border-slate-800 dark:bg-slate-950/60">
                  <dt className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Member Since
                  </dt>
                  <dd className="mt-1 text-sm font-semibold text-slate-900 dark:text-white">
                    {formatDate(user.created_at)}
                  </dd>
                </div>
              </dl>
            </section>

            {/* Change Password */}
            <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="mb-4 flex items-center gap-2.5">
                <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-sky-500/15 text-sky-600 dark:text-sky-400">
                  <KeyRound className="h-5 w-5" />
                </div>
                <div>
                  <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                    Change Password
                  </h2>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Requires your current password and rotates your session token
                  </p>
                </div>
              </div>

              {passwordError && (
                <div
                  role="alert"
                  aria-live="assertive"
                  className="mb-4 max-w-xl rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
                >
                  {passwordError}
                </div>
              )}
              {passwordSuccess && (
                <div
                  role="status"
                  aria-live="polite"
                  className="mb-4 flex max-w-xl items-center gap-2 rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200"
                >
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                  <span>{passwordSuccess}</span>
                </div>
              )}

              <form onSubmit={handlePasswordSubmit} className="max-w-xl space-y-4">
                <div>
                  <label
                    htmlFor="settings-current-password"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Current Password
                  </label>
                  <input
                    id="settings-current-password"
                    type="password"
                    required
                    autoComplete="current-password"
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label
                    htmlFor="settings-new-password"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    New Password (min 8 characters)
                  </label>
                  <input
                    id="settings-new-password"
                    type="password"
                    required
                    minLength={8}
                    autoComplete="new-password"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label
                    htmlFor="settings-confirm-password"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Confirm New Password
                  </label>
                  <input
                    id="settings-confirm-password"
                    type="password"
                    required
                    minLength={8}
                    autoComplete="new-password"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <button
                  type="submit"
                  disabled={savingPassword}
                  className="rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                >
                  {savingPassword ? "Updating..." : "Update Password"}
                </button>
              </form>
            </section>

            {/* Danger Zone: Cascading Account Deletion */}
            <section className="rounded-2xl border border-rose-300 bg-rose-50/70 p-6 dark:border-rose-500/30 dark:bg-rose-950/25">
              <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-start">
                <div className="flex items-start gap-3">
                  <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-rose-500/15 text-rose-600 dark:text-rose-400">
                    <AlertTriangle className="h-5 w-5" />
                  </div>
                  <div>
                    <h2 className="text-base font-semibold text-rose-900 dark:text-rose-200">
                      Danger Zone — Delete Account
                    </h2>
                    <p className="mt-1 text-sm text-rose-700 dark:text-rose-300/90">
                      {isOwner
                        ? "Permanently deletes your owner profile, member accounts, invitations, and cascade-deletes all debt accounts, payment history, asset accounts, scheduled cashflows, cashflow ledger entries, and email notification settings. This action cannot be undone."
                        : "Permanently deletes your member login and removes your access to this workspace. The workspace's shared financial records will not be affected. This action cannot be undone."}
                    </p>
                  </div>
                </div>

                {!showDeleteConfirm && (
                  <button
                    type="button"
                    onClick={() => {
                      setShowDeleteConfirm(true);
                      setDeleteError(null);
                    }}
                    className="inline-flex shrink-0 items-center gap-2 rounded-xl border border-rose-400 bg-rose-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-rose-700 dark:border-rose-500/40 dark:bg-rose-600 dark:hover:bg-rose-500"
                  >
                    <Trash2 className="h-4 w-4" />
                    Delete Account
                  </button>
                )}
              </div>

              {showDeleteConfirm && (
                <form
                  onSubmit={handleDeleteAccount}
                  className="mt-5 rounded-xl border border-rose-300 bg-white p-4 dark:border-rose-500/30 dark:bg-slate-950/80"
                >
                  {deleteError && (
                    <div
                      role="alert"
                      aria-live="assertive"
                      className="mb-3 rounded-lg border border-rose-500/40 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
                    >
                      {deleteError}
                    </div>
                  )}
                  <label
                    htmlFor="confirm-delete-username"
                    className="block text-sm font-medium text-slate-800 dark:text-slate-200"
                  >
                    Type{" "}
                    <span className="font-mono font-semibold text-rose-600 dark:text-rose-400">
                      {user.username}
                    </span>{" "}
                    to confirm permanent cascading deletion:
                  </label>
                  <div className="mt-3 flex flex-col gap-3 sm:flex-row">
                    <input
                      id="confirm-delete-username"
                      type="text"
                      required
                      placeholder={user.username}
                      value={deleteConfirmText}
                      onChange={(e) => setDeleteConfirmText(e.target.value)}
                      className="flex-1 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-rose-500 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                    />
                    <div className="flex gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setShowDeleteConfirm(false);
                          setDeleteConfirmText("");
                          setDeleteError(null);
                        }}
                        className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                      >
                        Cancel
                      </button>
                      <button
                        type="submit"
                        disabled={deleting || deleteConfirmText.trim() !== user.username}
                        className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-rose-700 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        <Trash2 className="h-4 w-4" />
                        {deleting ? "Deleting..." : "Confirm Permanent Delete"}
                      </button>
                    </div>
                  </div>
                </form>
              )}
            </section>
          </>
        )}

        {resolvedActiveTab === "preferences" && (
          /* Cashflow Projection Default Accounts (Visible to all; Owner & Full can edit) */
          <CashflowForecastDefaultsSection key={notificationsRefreshKey} user={user} />
        )}

        {isOwner && resolvedActiveTab === "alerts" && (
          /* Email Notifications & SMTP Relay (Owner Only) */
          <EmailNotificationsSection key={notificationsRefreshKey} user={user} />
        )}

        {isOwner && resolvedActiveTab === "ai-assistant" && (
          /* In-App AI Assistant (Owner Only) */
          <AiAssistantSettingsSection onStatusChanged={onAssistantStatusChanged} />
        )}

        {isOwner && resolvedActiveTab === "access-audit" && (
          <>
            {/* Workspace Users & Invitations (Owner Only) */}
            <UsersAndAccessSection currentUser={user} />

            {/* Fine-Grained API Tokens (Owner Only) */}
            <ApiTokensSection />

            {/* Household Audit Trail (Owner Only) */}
            <AuditLogSection />
          </>
        )}

        {resolvedActiveTab === "data" && (
          /* Data Export & Backup Restore */
          <section className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
            <div>
              <div className="mb-4 flex items-center gap-2.5">
                <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                  <Download className="h-5 w-5" />
                </div>
                <div>
                  <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                    {isOwner ? "Data Portability & Backup" : "Data Export"}
                  </h2>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    {isOwner
                      ? "Download or restore debts, payments, assets, payoff plan, schedules, ledger, and email settings"
                      : "Download debts, payments, assets, payoff plan, schedules, and ledger records"}
                  </p>
                </div>
              </div>

              {exportError && (
                <div
                  role="alert"
                  aria-live="assertive"
                  className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
                >
                  {exportError}
                </div>
              )}

              <div className="space-y-3">
                <div className="flex items-center justify-between gap-4 rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
                  <div className="flex items-center gap-3">
                    <FileJson className="h-5 w-5 shrink-0 text-emerald-600 dark:text-emerald-400" />
                    <div>
                      <p className="text-sm font-semibold text-slate-900 dark:text-white">
                        Full JSON Export
                      </p>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        Structured backup of all financial records
                      </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={exporting !== null}
                    onClick={() => void handleExport("json")}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 transition hover:bg-slate-100 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
                  >
                    <Download className="h-3.5 w-3.5" />
                    {exporting === "json" ? "Exporting..." : "JSON"}
                  </button>
                </div>

                <div className="flex items-center justify-between gap-4 rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
                  <div className="flex items-center gap-3">
                    <FileSpreadsheet className="h-5 w-5 shrink-0 text-sky-600 dark:text-sky-400" />
                    <div>
                      <p className="text-sm font-semibold text-slate-900 dark:text-white">
                        Spreadsheet CSV Export
                      </p>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        Compatible with Excel, Numbers, and LibreOffice
                      </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={exporting !== null}
                    onClick={() => void handleExport("csv")}
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 transition hover:bg-slate-100 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
                  >
                    <Download className="h-3.5 w-3.5" />
                    {exporting === "csv" ? "Exporting..." : "CSV"}
                  </button>
                </div>

                {isOwner && (
                  <BackupRestoreSection
                    user={user}
                    onRestored={() => setNotificationsRefreshKey((prev) => prev + 1)}
                  />
                )}
              </div>
            </div>

            <p className="mt-4 text-xs text-slate-500 dark:text-slate-400">
              {isOwner ? (
                <>
                  Exports and restores apply strictly to records owned by{" "}
                  <span className="font-medium">{user.username}</span>.
                </>
              ) : (
                <>
                  Exports include workspace financial records accessible to{" "}
                  <span className="font-medium">{user.username}</span>.
                </>
              )}
            </p>
          </section>
        )}
      </div>
    </div>
  );
}
