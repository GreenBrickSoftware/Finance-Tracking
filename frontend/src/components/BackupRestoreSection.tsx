import { useEffect, useRef, useState, type ChangeEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  FileUp,
  Loader2,
  RotateCcw,
  Upload,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type { BackupRestoreCounts, BackupRestoreResponse, UserResponse } from "../types/api";

interface BackupRestoreSectionProps {
  user: UserResponse;
  onRestored: () => void;
}

const COUNT_ROWS: Array<{
  key: keyof BackupRestoreCounts;
  label: string;
  isBooleanLike?: boolean;
}> = [
  { key: "asset_accounts", label: "Asset Accounts" },
  { key: "debt_accounts", label: "Debt Accounts" },
  { key: "debt_payments", label: "Debt Payments" },
  { key: "scheduled_debt_charges", label: "Est. Debt Charges" },
  { key: "payoff_plans", label: "Payoff Plans" },
  { key: "scheduled_cashflows", label: "Scheduled Cashflows" },
  { key: "cashflow_ledger", label: "Ledger Entries" },
  { key: "email_notification_settings", label: "Email Settings", isBooleanLike: true },
];

function formatDateTime(iso: string | null | undefined): string | null {
  if (!iso) return null;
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

function formatRestoredSummary(counts: BackupRestoreCounts): string {
  const chargeCount = counts.scheduled_debt_charges ?? 0;
  const parts: string[] = [
    `${counts.asset_accounts} asset ${counts.asset_accounts === 1 ? "account" : "accounts"}`,
    `${counts.debt_accounts} debt ${counts.debt_accounts === 1 ? "account" : "accounts"}`,
    `${counts.debt_payments} ${counts.debt_payments === 1 ? "payment" : "payments"}`,
    ...(chargeCount > 0
      ? [`${chargeCount} estimated debt ${chargeCount === 1 ? "charge" : "charges"}`]
      : []),
    `${counts.payoff_plans} payoff ${counts.payoff_plans === 1 ? "plan" : "plans"}`,
    `${counts.scheduled_cashflows} scheduled ${counts.scheduled_cashflows === 1 ? "cashflow" : "cashflows"}`,
    `${counts.cashflow_ledger} ledger ${counts.cashflow_ledger === 1 ? "entry" : "entries"}`,
  ];
  if (counts.email_notification_settings > 0) {
    parts.push("email notification settings");
  }
  return parts.join(", ");
}

function totalRecords(counts: BackupRestoreCounts): number {
  return (
    counts.asset_accounts +
    counts.debt_accounts +
    counts.debt_payments +
    (counts.scheduled_debt_charges ?? 0) +
    counts.payoff_plans +
    counts.scheduled_cashflows +
    counts.cashflow_ledger +
    counts.email_notification_settings
  );
}

export function BackupRestoreSection({ user, onRestored }: BackupRestoreSectionProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [selectedFileName, setSelectedFileName] = useState<string | null>(null);
  const [parsedBackup, setParsedBackup] = useState<Record<string, unknown> | null>(null);
  const [parseError, setParseError] = useState<string | null>(null);

  const [previewLoading, setPreviewLoading] = useState(false);
  const [preview, setPreview] = useState<BackupRestoreResponse | null>(null);

  const [showConfirmModal, setShowConfirmModal] = useState(false);
  const [confirmChecked, setConfirmChecked] = useState(false);
  const [restoring, setRestoring] = useState(false);
  const [restoreError, setRestoreError] = useState<string | null>(null);
  const [restoreResult, setRestoreResult] = useState<BackupRestoreResponse | null>(null);

  useEffect(() => {
    if (!showConfirmModal) return;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !restoring) {
        setShowConfirmModal(false);
        setConfirmChecked(false);
        setRestoreError(null);
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [showConfirmModal, restoring]);

  function resetSelection() {
    setSelectedFileName(null);
    setParsedBackup(null);
    setParseError(null);
    setPreview(null);
    setRestoreError(null);
    setConfirmChecked(false);
    setShowConfirmModal(false);
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  }

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    // Reset input value immediately so selecting the same filename again triggers onChange.
    event.target.value = "";
    if (!file) return;

    setSelectedFileName(file.name);
    setParseError(null);
    setPreview(null);
    setRestoreError(null);
    setRestoreResult(null);
    setParsedBackup(null);
    setConfirmChecked(false);

    let rawText: string;
    try {
      rawText = await file.text();
    } catch {
      setParseError("Could not read the selected file.");
      return;
    }

    let parsed: unknown;
    try {
      parsed = JSON.parse(rawText);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Malformed JSON syntax";
      setParseError(`Invalid JSON file: ${msg}`);
      return;
    }

    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setParseError("Invalid backup file: top-level JSON value must be an object.");
      return;
    }

    const backupObject = parsed as Record<string, unknown>;
    setParsedBackup(backupObject);
    setPreviewLoading(true);
    try {
      const dryRunResult = await api.restoreBackup({
        backup: backupObject,
        dry_run: true,
        confirm: false,
      });
      setPreview(dryRunResult);
    } catch (err) {
      setParseError(
        err instanceof ApiError
          ? err.message
          : "Failed to validate backup file against the server."
      );
    } finally {
      setPreviewLoading(false);
    }
  }

  async function handleConfirmRestore() {
    if (!parsedBackup || !confirmChecked) return;
    setRestoring(true);
    setRestoreError(null);
    try {
      const result = await api.restoreBackup({
        backup: parsedBackup,
        dry_run: false,
        confirm: true,
      });
      setRestoreResult(result);
      setShowConfirmModal(false);
      setConfirmChecked(false);
      setSelectedFileName(null);
      setParsedBackup(null);
      setPreview(null);
      onRestored();
    } catch (err) {
      setRestoreError(
        err instanceof ApiError ? err.message : "Failed to restore backup. No data was changed."
      );
    } finally {
      setRestoring(false);
    }
  }

  const exportedTimestamp = formatDateTime(preview?.source_exported_at);

  return (
    <div className="space-y-3">
      {/* Restore trigger row */}
      <div className="flex items-center justify-between gap-4 rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
        <div className="flex items-center gap-3">
          <RotateCcw className="h-5 w-5 shrink-0 text-amber-600 dark:text-amber-400" />
          <div>
            <p className="text-sm font-semibold text-slate-900 dark:text-white">
              Restore from JSON Backup
            </p>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Upload a previously exported <code className="font-mono">.json</code> backup to
              preview and restore
            </p>
          </div>
        </div>
        <div className="shrink-0">
          <input
            ref={fileInputRef}
            id="backup-restore-file-input"
            type="file"
            accept=".json,application/json"
            onChange={(e) => void handleFileChange(e)}
            className="sr-only"
          />
          <button
            type="button"
            disabled={previewLoading || restoring}
            onClick={() => fileInputRef.current?.click()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 transition hover:bg-slate-100 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100 dark:hover:bg-slate-700"
          >
            <Upload className="h-3.5 w-3.5" />
            {previewLoading ? "Checking..." : selectedFileName ? "Change File" : "Choose JSON"}
          </button>
        </div>
      </div>

      {/* Parse / network error */}
      {parseError && (
        <div className="flex items-start justify-between gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          <div className="flex items-start gap-2">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{parseError}</span>
          </div>
          <button
            type="button"
            onClick={resetSelection}
            aria-label="Dismiss error"
            className="rounded p-0.5 text-rose-500 hover:bg-rose-500/10"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Restore success banner */}
      {restoreResult && (
        <div className="space-y-2 rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-3 text-sm text-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200">
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-start gap-2">
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
              <div>
                <p className="font-semibold">Backup restored successfully</p>
                <p className="mt-0.5 text-xs text-emerald-700 dark:text-emerald-300">
                  Restored {formatRestoredSummary(restoreResult.counts)}.
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => setRestoreResult(null)}
              aria-label="Dismiss success message"
              className="rounded p-0.5 text-emerald-600 hover:bg-emerald-500/10 dark:text-emerald-400"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          {restoreResult.warnings.length > 0 && (
            <ul className="list-disc space-y-1 pl-6 text-xs text-amber-800 dark:text-amber-300">
              {restoreResult.warnings.map((warning, idx) => (
                <li key={idx}>{warning}</li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* Dry-run loading indicator */}
      {previewLoading && (
        <div className="flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-3 text-xs font-medium text-slate-600 dark:border-slate-800 dark:bg-slate-950/60 dark:text-slate-300">
          <Loader2 className="h-4 w-4 animate-spin text-emerald-600 dark:text-emerald-400" />
          <span>Validating {selectedFileName} and generating dry-run preview...</span>
        </div>
      )}

      {/* Dry-run preview panel */}
      {preview && !previewLoading && (
        <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="flex items-center gap-2">
              <FileUp className="h-4 w-4 text-slate-500 dark:text-slate-400" />
              <div>
                <p className="text-xs font-semibold text-slate-900 dark:text-white">
                  {selectedFileName}
                </p>
                <p className="text-[11px] text-slate-500 dark:text-slate-400">
                  {exportedTimestamp ? `Exported ${exportedTimestamp}` : "Export timestamp omitted"}
                  {preview.source_username ? ` · Source: ${preview.source_username}` : ""}
                  {preview.schema_version != null
                    ? ` · Format v${preview.schema_version}`
                    : " · Legacy format"}
                </p>
              </div>
            </div>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                preview.valid
                  ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                  : "bg-rose-500/15 text-rose-700 dark:text-rose-300"
              }`}
            >
              {preview.valid ? "Dry-Run Valid" : "Validation Failed"}
            </span>
          </div>

          {/* Record counts grid */}
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
            {COUNT_ROWS.map((row) => {
              const value = preview.counts[row.key] ?? 0;
              return (
                <div
                  key={row.key}
                  className="rounded-lg border border-slate-200 bg-white px-2.5 py-2 dark:border-slate-800 dark:bg-slate-900"
                >
                  <p className="text-[11px] text-slate-500 dark:text-slate-400">{row.label}</p>
                  <p className="mt-0.5 text-sm font-semibold text-slate-900 dark:text-white">
                    {row.isBooleanLike ? (value > 0 ? "Included" : "Not included") : value}
                  </p>
                </div>
              );
            })}
          </div>

          {/* Validation errors */}
          {preview.errors.length > 0 && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-50 p-3 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
              <p className="flex items-center gap-1.5 font-semibold">
                <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                Cannot restore until errors are fixed:
              </p>
              <ul className="mt-1.5 list-disc space-y-1 pl-5">
                {preview.errors.map((errMsg, idx) => (
                  <li key={idx}>{errMsg}</li>
                ))}
              </ul>
            </div>
          )}

          {/* Warnings */}
          {preview.warnings.length > 0 && (
            <div className="rounded-lg border border-amber-500/40 bg-amber-50 p-3 text-xs text-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
              <p className="flex items-center gap-1.5 font-semibold">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                Preview notices:
              </p>
              <ul className="mt-1.5 list-disc space-y-1 pl-5">
                {preview.warnings.map((warnMsg, idx) => (
                  <li key={idx}>{warnMsg}</li>
                ))}
              </ul>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={resetSelection}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              Cancel
            </button>
            <button
              type="button"
              disabled={!preview.valid}
              onClick={() => {
                setRestoreError(null);
                setConfirmChecked(false);
                setShowConfirmModal(true);
              }}
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-amber-500 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-amber-500 dark:text-slate-950 dark:hover:bg-amber-400"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Review &amp; Restore Backup
            </button>
          </div>
        </div>
      )}

      {/* Explicit Confirmation Modal */}
      {showConfirmModal && preview && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-xs"
          onClick={() => {
            if (!restoring) {
              setShowConfirmModal(false);
              setConfirmChecked(false);
              setRestoreError(null);
            }
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="restore-confirm-modal-title"
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2.5">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-500/15 text-amber-600 dark:text-amber-400">
                  <AlertTriangle className="h-5 w-5" />
                </div>
                <div>
                  <h2
                    id="restore-confirm-modal-title"
                    className="text-base font-semibold text-slate-900 dark:text-white"
                  >
                    Confirm Full Backup Restore
                  </h2>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Replaces existing financial data for{" "}
                    <span className="font-medium text-slate-700 dark:text-slate-200">
                      {user.username}
                    </span>
                  </p>
                </div>
              </div>
              <button
                type="button"
                disabled={restoring}
                onClick={() => {
                  setShowConfirmModal(false);
                  setConfirmChecked(false);
                  setRestoreError(null);
                }}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50 dark:hover:bg-slate-800 dark:hover:text-slate-200"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-4 rounded-xl border border-rose-500/35 bg-rose-50 px-3.5 py-3 text-xs text-rose-800 dark:bg-rose-950/50 dark:text-rose-200">
              <p className="font-semibold">This action replaces all current financial records.</p>
              <p className="mt-1">
                All existing asset accounts, debt accounts, debt payments, payoff plans, scheduled
                cashflows, and ledger entries on your account ({totalRecords(preview.existing_counts)}{" "}
                total records) will be replaced atomically with the backup data (
                {totalRecords(preview.counts)} total records). Your login credentials will not be
                changed.
              </p>
            </div>

            {/* Current vs Backup comparison table */}
            <div className="mt-4 overflow-hidden rounded-xl border border-slate-200 dark:border-slate-800">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:bg-slate-950/70 dark:text-slate-400">
                  <tr>
                    <th className="px-3 py-2">Data Type</th>
                    <th className="px-3 py-2 text-right">Current</th>
                    <th className="px-3 py-2 text-right">From Backup</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {COUNT_ROWS.map((row) => {
                    const currentVal = preview.existing_counts[row.key] ?? 0;
                    const nextVal = preview.counts[row.key] ?? 0;
                    return (
                      <tr key={row.key} className="text-slate-700 dark:text-slate-200">
                        <td className="px-3 py-2 font-medium">{row.label}</td>
                        <td className="px-3 py-2 text-right tabular-nums text-slate-500 dark:text-slate-400">
                          {row.isBooleanLike ? (currentVal > 0 ? "Configured" : "None") : currentVal}
                        </td>
                        <td className="px-3 py-2 text-right font-semibold tabular-nums text-slate-900 dark:text-white">
                          {row.isBooleanLike ? (nextVal > 0 ? "Included" : "Not included") : nextVal}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {preview.warnings.length > 0 && (
              <div className="mt-3 rounded-xl border border-amber-500/40 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
                <ul className="list-disc space-y-1 pl-4">
                  {preview.warnings.map((warnMsg, idx) => (
                    <li key={idx}>{warnMsg}</li>
                  ))}
                </ul>
              </div>
            )}

            {restoreError && (
              <div className="mt-3 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
                {restoreError}
              </div>
            )}

            <label className="mt-4 flex cursor-pointer items-start gap-2.5 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700 dark:border-slate-800 dark:bg-slate-950/60 dark:text-slate-200">
              <input
                type="checkbox"
                checked={confirmChecked}
                disabled={restoring}
                onChange={(e) => setConfirmChecked(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-slate-300 text-amber-600 focus:ring-amber-500 dark:border-slate-700 dark:bg-slate-900"
              />
              <span>
                I understand that restoring <span className="font-mono font-semibold">{selectedFileName}</span>{" "}
                will permanently replace all existing financial data on my account.
              </span>
            </label>

            <div className="mt-5 flex items-center justify-end gap-2">
              <button
                type="button"
                disabled={restoring}
                onClick={() => {
                  setShowConfirmModal(false);
                  setConfirmChecked(false);
                  setRestoreError(null);
                }}
                className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={!confirmChecked || restoring}
                onClick={() => void handleConfirmRestore()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-rose-700 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {restoring ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Restoring...
                  </>
                ) : (
                  <>
                    <RotateCcw className="h-3.5 w-3.5" />
                    Confirm &amp; Restore Backup
                  </>
                )}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
