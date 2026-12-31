import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  AlertCircle,
  CalendarRange,
  CheckCircle2,
  Lock,
  RefreshCw,
  Save,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type { AssetAccountResponse, AssetAccountType, UserResponse } from "../types/api";
import {
  ASSET_SUBTYPE_LABELS,
  ASSET_TYPE_LABELS,
  formatAccountLabel,
  formatCurrency,
} from "../utils/format";

interface CashflowForecastDefaultsSectionProps {
  user: UserResponse;
}

const ASSET_GROUP_ORDER: AssetAccountType[] = [
  "checking",
  "savings",
  "investment",
  "annuity",
  "property",
];

function areIdListsEqual(a: number[] | null, b: number[] | null): boolean {
  if (a === null && b === null) return true;
  if (a === null || b === null) return false;
  if (a.length !== b.length) return false;
  const setA = new Set(a);
  if (setA.size !== b.length) return false;
  return b.every((id) => setA.has(id));
}

export function CashflowForecastDefaultsSection({
  user,
}: CashflowForecastDefaultsSectionProps) {
  const canEdit = user.role === "owner" || user.role === "full";

  const [assets, setAssets] = useState<AssetAccountResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [savedAssetIds, setSavedAssetIds] = useState<number[] | null>(null);
  const [mode, setMode] = useState<"default" | "custom">("default");
  const [selectedIds, setSelectedIds] = useState<number[]>([]);

  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [defaultsRes, assetList] = await Promise.all([
        api.getCashflowForecastDefaults(),
        api.listAssets(),
      ]);
      setAssets(assetList);
      setSavedAssetIds(defaultsRes.asset_ids);

      const liquidIds = assetList
        .filter((acc) => acc.account_type === "checking" || acc.account_type === "savings")
        .map((acc) => acc.id);

      if (defaultsRes.asset_ids === null) {
        setMode("default");
        setSelectedIds(liquidIds);
      } else {
        const assetIdSet = new Set(assetList.map((acc) => acc.id));
        const validIds = Array.from(
          new Set(defaultsRes.asset_ids.filter((id) => assetIdSet.has(id)))
        );
        setMode("custom");
        setSelectedIds(validIds);
      }
    } catch (err) {
      setLoadError(
        err instanceof ApiError
          ? err.message
          : "Failed to load Cashflow Projection default accounts."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const liquidAccounts = useMemo(
    () => assets.filter((acc) => acc.account_type === "checking" || acc.account_type === "savings"),
    [assets]
  );

  const groupedAssets = useMemo(() => {
    return ASSET_GROUP_ORDER.map((type) => ({
      type,
      label: ASSET_TYPE_LABELS[type],
      accounts: assets.filter((acc) => acc.account_type === type),
    })).filter((group) => group.accounts.length > 0);
  }, [assets]);

  const selectedIdSet = useMemo(() => new Set(selectedIds), [selectedIds]);

  const selectedBalance = useMemo(
    () =>
      assets
        .filter((acc) => selectedIdSet.has(acc.id))
        .reduce((sum, acc) => sum + acc.balance, 0),
    [assets, selectedIdSet]
  );

  const savedValidCount = useMemo(() => {
    if (savedAssetIds === null) return liquidAccounts.length;
    const assetIdSet = new Set(assets.map((acc) => acc.id));
    return new Set(savedAssetIds.filter((id) => assetIdSet.has(id))).size;
  }, [savedAssetIds, assets, liquidAccounts.length]);

  const draftPayloadIds = mode === "default" ? null : selectedIds;
  const hasChanges = !loading && !areIdListsEqual(savedAssetIds, draftPayloadIds);

  function handleModeChange(nextMode: "default" | "custom") {
    if (!canEdit || saving) return;
    setMode(nextMode);
    setSaveError(null);
    setSaveSuccess(null);
    if (nextMode === "custom" && selectedIds.length === 0 && liquidAccounts.length > 0) {
      setSelectedIds(liquidAccounts.map((acc) => acc.id));
    }
  }

  function handleToggleAccount(accountId: number) {
    if (!canEdit || saving) return;
    setSaveError(null);
    setSaveSuccess(null);
    setSelectedIds((prev) =>
      prev.includes(accountId)
        ? prev.filter((id) => id !== accountId)
        : [...prev, accountId]
    );
  }

  function handleSelectPreset(ids: number[]) {
    if (!canEdit || saving) return;
    setSaveError(null);
    setSaveSuccess(null);
    setSelectedIds(ids);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!canEdit) return;

    setSaveError(null);
    setSaveSuccess(null);

    if (mode === "custom" && selectedIds.length === 0) {
      setSaveError("Select at least one asset account before saving a custom default.");
      return;
    }

    setSaving(true);
    try {
      const updated = await api.saveCashflowForecastDefaults({
        asset_ids: mode === "default" ? null : selectedIds,
      });
      setSavedAssetIds(updated.asset_ids);
      if (updated.asset_ids === null) {
        setMode("default");
        setSaveSuccess(
          "Saved! Dashboard Cashflow Projection now defaults to all checking & savings accounts."
        );
      } else {
        const assetIdSet = new Set(assets.map((acc) => acc.id));
        const validIds = Array.from(
          new Set(updated.asset_ids.filter((id) => assetIdSet.has(id)))
        );
        setMode("custom");
        setSelectedIds(validIds);
        const count = validIds.length;
        setSaveSuccess(
          `Saved! Dashboard Cashflow Projection now defaults to ${count} ${
            count === 1 ? "selected account" : "selected accounts"
          }.`
        );
      }
    } catch (err) {
      setSaveError(
        err instanceof ApiError
          ? err.message
          : "Failed to save Cashflow Projection defaults."
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <section
      id="cashflow-forecast-defaults"
      className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-2.5">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
            <CalendarRange className="h-5 w-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                Cashflow Projection Default Accounts
              </h2>
              {!loading && !loadError && (
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                    savedAssetIds === null
                      ? "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300"
                      : "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                  }`}
                >
                  {savedAssetIds === null
                    ? "All Checking & Savings"
                    : `Custom (${savedValidCount} ${
                        savedValidCount === 1 ? "account" : "accounts"
                      })`}
                </span>
              )}
              {hasChanges && canEdit && (
                <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-semibold text-amber-700 dark:text-amber-300">
                  Unsaved changes
                </span>
              )}
            </div>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Choose which workspace asset accounts are included by default in the Dashboard
              Cashflow Projection chart when no single account filter is selected.
            </p>
          </div>
        </div>
      </div>

      {!canEdit && (
        <div className="mb-4 flex items-start gap-2.5 rounded-xl border border-amber-500/30 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
          <Lock className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
          <span>
            Your account has <strong>Read Only</strong> access. You can view the workspace&apos;s
            Cashflow Projection default accounts, but only <strong>Owner</strong> or{" "}
            <strong>Full</strong> members can modify them.
          </span>
        </div>
      )}

      {loadError && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          <div className="flex items-start gap-2">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{loadError}</span>
          </div>
          <button
            type="button"
            onClick={() => void loadData()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-white px-2.5 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50 dark:border-rose-500/40 dark:bg-slate-900 dark:text-rose-200"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Retry
          </button>
        </div>
      )}

      {saveError && (
        <div className="mb-4 flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{saveError}</span>
        </div>
      )}

      {saveSuccess && (
        <div className="mb-4 flex items-start gap-2 rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{saveSuccess}</span>
        </div>
      )}

      {loading ? (
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-6 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-950/40 dark:text-slate-400">
          Loading Cashflow Projection default accounts...
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-5">
          {/* Mode Selector */}
          <div className="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Cashflow projection default mode">
            <label
              className={`flex items-start gap-3 rounded-xl border p-4 transition ${
                mode === "default"
                  ? "border-emerald-500 bg-emerald-50/60 dark:border-emerald-500/70 dark:bg-emerald-950/25"
                  : "border-slate-200 bg-slate-50 hover:border-slate-300 dark:border-slate-800 dark:bg-slate-950/50 dark:hover:border-slate-700"
              } ${canEdit ? "cursor-pointer" : "cursor-default opacity-90"}`}
            >
              <input
                type="radio"
                name="cashflow-default-mode"
                value="default"
                checked={mode === "default"}
                disabled={!canEdit || saving}
                onChange={() => handleModeChange("default")}
                className="mt-0.5 h-4 w-4 border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-600 dark:bg-slate-900"
              />
              <div>
                <span className="block text-sm font-semibold text-slate-900 dark:text-white">
                  Default (All Checking &amp; Savings)
                </span>
                <span className="mt-0.5 block text-xs text-slate-500 dark:text-slate-400">
                  Automatically includes every checking and savings account in the workspace (
                  {liquidAccounts.length}{" "}
                  {liquidAccounts.length === 1 ? "account" : "accounts"} currently).
                </span>
              </div>
            </label>

            <label
              className={`flex items-start gap-3 rounded-xl border p-4 transition ${
                mode === "custom"
                  ? "border-emerald-500 bg-emerald-50/60 dark:border-emerald-500/70 dark:bg-emerald-950/25"
                  : "border-slate-200 bg-slate-50 hover:border-slate-300 dark:border-slate-800 dark:bg-slate-950/50 dark:hover:border-slate-700"
              } ${canEdit ? "cursor-pointer" : "cursor-default opacity-90"}`}
            >
              <input
                type="radio"
                name="cashflow-default-mode"
                value="custom"
                checked={mode === "custom"}
                disabled={!canEdit || saving}
                onChange={() => handleModeChange("custom")}
                className="mt-0.5 h-4 w-4 border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-600 dark:bg-slate-900"
              />
              <div>
                <span className="block text-sm font-semibold text-slate-900 dark:text-white">
                  Custom Account Selection
                </span>
                <span className="mt-0.5 block text-xs text-slate-500 dark:text-slate-400">
                  Pick specific asset accounts to include in the default Dashboard Cashflow
                  Projection view.
                </span>
              </div>
            </label>
          </div>

          {/* Custom Account Checkbox List */}
          {mode === "custom" && (
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 dark:border-slate-800 dark:bg-slate-950/40">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
                    Select Accounts ({selectedIds.length} of {assets.length} selected)
                  </p>
                  {selectedIds.length > 0 && (
                    <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                      Combined starting balance:{" "}
                      <span className="font-semibold tabular-nums text-slate-900 dark:text-white">
                        {formatCurrency(selectedBalance)}
                      </span>
                    </p>
                  )}
                </div>

                {canEdit && assets.length > 0 && (
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    {liquidAccounts.length > 0 && (
                      <button
                        type="button"
                        disabled={saving}
                        onClick={() =>
                          handleSelectPreset(liquidAccounts.map((acc) => acc.id))
                        }
                        className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-700 transition hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
                      >
                        Checking &amp; Savings
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={saving}
                      onClick={() => handleSelectPreset(assets.map((acc) => acc.id))}
                      className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-700 transition hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
                    >
                      Select All
                    </button>
                    <button
                      type="button"
                      disabled={saving || selectedIds.length === 0}
                      onClick={() => handleSelectPreset([])}
                      className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-700 transition hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
                    >
                      Clear
                    </button>
                  </div>
                )}
              </div>

              {groupedAssets.length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-300 bg-white p-5 text-center text-xs text-slate-500 dark:border-slate-700 dark:bg-slate-900/60 dark:text-slate-400">
                  No asset accounts found yet. Add checking, savings, or other asset accounts on the
                  Banking &amp; Assets page first.
                </div>
              ) : (
                <div className="space-y-4">
                  {groupedAssets.map((group) => (
                    <div key={group.type}>
                      <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                        {group.label} ({group.accounts.length})
                      </h3>
                      <div className="grid gap-2 sm:grid-cols-2">
                        {group.accounts.map((acc) => {
                          const checked = selectedIdSet.has(acc.id);
                          const subtypeLabel = acc.subtype
                            ? ASSET_SUBTYPE_LABELS[acc.subtype]
                            : null;
                          return (
                            <label
                              key={acc.id}
                              className={`flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5 transition ${
                                checked
                                  ? "border-emerald-500/60 bg-white shadow-2xs dark:border-emerald-500/50 dark:bg-slate-900"
                                  : "border-slate-200 bg-white/70 hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900/50 dark:hover:border-slate-700"
                              } ${canEdit ? "cursor-pointer" : "cursor-default"}`}
                            >
                              <div className="flex min-w-0 items-center gap-2.5">
                                <input
                                  type="checkbox"
                                  checked={checked}
                                  disabled={!canEdit || saving}
                                  onChange={() => handleToggleAccount(acc.id)}
                                  className="h-4 w-4 shrink-0 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-600 dark:bg-slate-950"
                                />
                                <div className="min-w-0">
                                  <p className="truncate text-sm font-medium text-slate-900 dark:text-white">
                                    {formatAccountLabel(acc)}
                                  </p>
                                  <p className="text-[11px] text-slate-500 dark:text-slate-400">
                                    {ASSET_TYPE_LABELS[acc.account_type]}
                                    {subtypeLabel ? ` · ${subtypeLabel}` : ""}
                                  </p>
                                </div>
                              </div>
                              <span className="shrink-0 text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
                                {formatCurrency(acc.balance)}
                              </span>
                            </label>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {selectedIds.length === 0 && (
                <p className="mt-3 text-xs font-medium text-amber-700 dark:text-amber-300">
                  Select at least one asset account to save a custom default.
                </p>
              )}
            </div>
          )}

          {canEdit && (
            <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Applies workspace-wide to the Dashboard Cashflow Projection default view.
              </p>
              <button
                type="submit"
                disabled={saving || (mode === "custom" && selectedIds.length === 0)}
                className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                <Save className="h-4 w-4" />
                {saving ? "Saving..." : "Save Default Accounts"}
              </button>
            </div>
          )}
        </form>
      )}
    </section>
  );
}
