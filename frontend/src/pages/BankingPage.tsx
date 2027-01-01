import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  BookOpen,
  Check,
  Edit3,
  Home,
  Landmark,
  LineChart,
  PiggyBank,
  Plus,
  Scale,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { CashflowScheduler } from "../components/CashflowScheduler";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { useCanWrite } from "../contexts/AuthRoleContext";
import { useModalBehavior } from "../hooks/useModalBehavior";
import type {
  AssetAccountCreate,
  AssetAccountResponse,
  AssetAccountType,
  AssetSubtype,
  CashflowLedgerResponse,
  DebtAccountResponse,
  ScheduledCashflowResponse,
} from "../types/api";
import {
  ACCOUNT_LAST4_REGEX,
  ASSET_SUBTYPE_LABELS,
  ASSET_TYPE_LABELS,
  INVESTMENT_SUBTYPES,
  PROPERTY_SUBTYPES,
  computeAssetTotals,
  formatAccountLabel,
  formatAccountLast4,
  formatCurrency,
  formatDate,
} from "../utils/format";
import {
  MAX_MONETARY_AMOUNT,
  MAX_NOTE_LENGTH,
  MAX_TITLE_LENGTH,
  roundMoney,
} from "../utils/validation";

interface AssetFormState {
  name: string;
  account_type: AssetAccountType;
  subtype: AssetSubtype | "";
  account_last4: string;
  notes: string;
  balance: string;
}

const EMPTY_ASSET_FORM: AssetFormState = {
  name: "",
  account_type: "checking",
  subtype: "",
  account_last4: "",
  notes: "",
  balance: "0.00",
};

const SECTION_META: Array<{
  type: AssetAccountType;
  title: string;
  description: string;
  icon: typeof Landmark;
  accent: string;
}> = [
  {
    type: "checking",
    title: "Checking Accounts",
    description: "Primary operating cash for paychecks and recurring bills",
    icon: Landmark,
    accent: "bg-sky-500/15 text-sky-600 dark:text-sky-400",
  },
  {
    type: "savings",
    title: "Savings Accounts",
    description: "Emergency funds and high-yield cash reserves",
    icon: PiggyBank,
    accent: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400",
  },
  {
    type: "investment",
    title: "Investment Accounts",
    description: "401(k), Traditional IRA, Roth IRA, and Brokerage holdings",
    icon: LineChart,
    accent: "bg-indigo-500/15 text-indigo-600 dark:text-indigo-400",
  },
  {
    type: "annuity",
    title: "Annuity Accounts",
    description: "Fixed, variable, and indexed annuity contracts tracked in Net Worth",
    icon: ShieldCheck,
    accent: "bg-purple-500/15 text-purple-600 dark:text-purple-400",
  },
  {
    type: "property",
    title: "Property & Real Estate",
    description: "Primary home, rental properties, and real estate values tracked in Net Worth",
    icon: Home,
    accent: "bg-amber-500/15 text-amber-600 dark:text-amber-400",
  },
];

interface BankingPageProps {
  onOpenRegister?: (accountId: number, options?: { openAddForm?: boolean }) => void;
}

export function BankingPage({ onOpenRegister }: BankingPageProps) {
  const [assets, setAssets] = useState<AssetAccountResponse[]>([]);
  const [debts, setDebts] = useState<DebtAccountResponse[]>([]);
  const [cashflows, setCashflows] = useState<ScheduledCashflowResponse[]>([]);
  const [ledger, setLedger] = useState<CashflowLedgerResponse[]>([]);

  const [includeInactiveCashflows, setIncludeInactiveCashflows] = useState(false);
  const [ledgerAccountFilter, setLedgerAccountFilter] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Inline balance reconciliation state
  const [inlineEditId, setInlineEditId] = useState<number | null>(null);
  const [inlineBalance, setInlineBalance] = useState<string>("");
  const [savingInlineId, setSavingInlineId] = useState<number | null>(null);

  // Add / Edit Asset modal state
  const [assetModalOpen, setAssetModalOpen] = useState(false);
  const [editingAsset, setEditingAsset] = useState<AssetAccountResponse | null>(null);
  const [assetForm, setAssetForm] = useState<AssetFormState>(EMPTY_ASSET_FORM);
  const canWrite = useCanWrite();
  const [assetModalError, setAssetModalError] = useState<string | null>(null);
  const [savingAsset, setSavingAsset] = useState(false);
  const [pendingDeleteAsset, setPendingDeleteAsset] = useState<AssetAccountResponse | null>(null);
  const [deletingAsset, setDeletingAsset] = useState(false);

  useModalBehavior(assetModalOpen, () => setAssetModalOpen(false), savingAsset);

  function openAccountRegister(account: AssetAccountResponse, openAddForm = false) {
    if (!Number.isInteger(account.id) || account.id <= 0) {
      return;
    }
    if (onOpenRegister) {
      onOpenRegister(account.id, { openAddForm });
    } else if (typeof window !== "undefined") {
      const encodedId = encodeURIComponent(String(account.id));
      window.location.hash = openAddForm
        ? `#/banking/${encodedId}/transactions?add=1`
        : `#/banking/${encodedId}/transactions`;
    }
  }

  const loadAll = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [assetList, debtList, cashflowList, ledgerList] = await Promise.all([
        api.listAssets(),
        api.listDebts(true),
        api.listCashflows(includeInactiveCashflows),
        api.listCashflowLedger({
          asset_account_id: ledgerAccountFilter ?? undefined,
          limit: 50,
        }),
      ]);
      setAssets(assetList);
      setDebts(debtList);
      setCashflows(cashflowList);
      setLedger(ledgerList);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to load banking & cashflow data.");
    } finally {
      setLoading(false);
    }
  }, [includeInactiveCashflows, ledgerAccountFilter]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const totals = useMemo(() => computeAssetTotals(assets), [assets]);

  function startInlineEdit(account: AssetAccountResponse) {
    if (!canWrite) return;
    setInlineEditId(account.id);
    setInlineBalance(account.balance.toFixed(2));
  }

  async function saveInlineBalance(account: AssetAccountResponse) {
    const parsed = Number.parseFloat(inlineBalance);
    if (!Number.isFinite(parsed) || Math.abs(parsed) > MAX_MONETARY_AMOUNT) {
      setErrorMsg("Please enter a valid numeric balance within ±$999,999,999.99.");
      return;
    }
    const rounded = roundMoney(parsed);
    if (Math.abs(rounded) > MAX_MONETARY_AMOUNT) {
      setErrorMsg("Please enter a valid numeric balance within ±$999,999,999.99.");
      return;
    }
    if (account.account_type === "property" && rounded < 0) {
      setErrorMsg("Property value must be $0.00 or greater.");
      return;
    }
    setSavingInlineId(account.id);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const updated = await api.updateAsset(account.id, {
        balance: rounded,
      });
      setAssets((prev) => prev.map((a) => (a.id === updated.id ? updated : a)));
      setInlineEditId(null);
      setStatusMsg(
        updated.account_type === "property"
          ? `Updated ${formatAccountLabel(updated)} value to ${formatCurrency(updated.balance)}.`
          : `Reconciled ${formatAccountLabel(updated)} balance to ${formatCurrency(updated.balance)}.`
      );
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError
          ? err.message
          : account.account_type === "property"
            ? "Failed to update value."
            : "Failed to reconcile balance."
      );
    } finally {
      setSavingInlineId(null);
    }
  }

  function openCreateAssetModal(defaultType: AssetAccountType = "checking") {
    setEditingAsset(null);
    setAssetModalError(null);
    setAssetForm({
      name: "",
      account_type: defaultType,
      subtype:
        defaultType === "investment"
          ? "brokerage"
          : defaultType === "property"
            ? "primary_home"
            : "",
      account_last4: "",
      notes: "",
      balance: "0.00",
    });
    setAssetModalOpen(true);
  }

  function openEditAssetModal(account: AssetAccountResponse) {
    setEditingAsset(account);
    setAssetModalError(null);
    setAssetForm({
      name: account.name,
      account_type: account.account_type,
      subtype: account.subtype ?? "",
      account_last4: account.account_last4 ?? "",
      notes: account.notes ?? "",
      balance: account.balance.toFixed(2),
    });
    setAssetModalOpen(true);
  }

  async function handleSaveAsset(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    setAssetModalError(null);
    setStatusMsg(null);

    const cleanedName = assetForm.name.trim();
    if (!cleanedName) {
      setAssetModalError("Account name is required.");
      return;
    }
    if (cleanedName.length > MAX_TITLE_LENGTH) {
      setAssetModalError(`Account name must be ${MAX_TITLE_LENGTH} characters or fewer.`);
      return;
    }

    const balance = Number.parseFloat(assetForm.balance);
    if (!Number.isFinite(balance) || Math.abs(balance) > MAX_MONETARY_AMOUNT) {
      setAssetModalError("Please enter a valid numeric value within ±$999,999,999.99.");
      return;
    }
    const roundedBalance = roundMoney(balance);
    if (Math.abs(roundedBalance) > MAX_MONETARY_AMOUNT) {
      setAssetModalError("Please enter a valid numeric value within ±$999,999,999.99.");
      return;
    }
    if (assetForm.account_type === "property" && roundedBalance < 0) {
      setAssetModalError("Estimated property value must be $0.00 or greater.");
      return;
    }

    const cleanedLast4 = assetForm.account_last4.trim();
    const cleanedNotes = assetForm.notes.trim();
    if (cleanedNotes.length > MAX_NOTE_LENGTH) {
      setAssetModalError(`Notes must be ${MAX_NOTE_LENGTH} characters or fewer.`);
      return;
    }
    if (cleanedLast4 && !ACCOUNT_LAST4_REGEX.test(cleanedLast4)) {
      setAssetModalError("Last 4 digits must be exactly 4 numeric digits (0-9).");
      return;
    }

    const subtypeValue: AssetSubtype | null =
      (assetForm.account_type === "investment" || assetForm.account_type === "property") &&
      assetForm.subtype
        ? (assetForm.subtype as AssetSubtype)
        : null;

    const payload: AssetAccountCreate = {
      name: cleanedName,
      account_type: assetForm.account_type,
      subtype: subtypeValue,
      account_last4: cleanedLast4 || null,
      notes: cleanedNotes || null,
      balance: roundedBalance,
    };

    setSavingAsset(true);
    try {
      const saved = editingAsset
        ? await api.updateAsset(editingAsset.id, payload)
        : await api.createAsset(payload);
      const label = formatAccountLabel(saved);
      setAssets((prev) => {
        const exists = prev.some((a) => a.id === saved.id);
        return exists ? prev.map((a) => (a.id === saved.id ? saved : a)) : [...prev, saved];
      });
      setStatusMsg(editingAsset ? `Updated "${label}".` : `Added "${label}".`);
      setEditingAsset(null);
      setAssetModalOpen(false);
      await loadAll();
    } catch (err) {
      setAssetModalError(err instanceof ApiError ? err.message : "Failed to save asset account.");
    } finally {
      setSavingAsset(false);
    }
  }

  async function confirmDeleteAsset() {
    if (!pendingDeleteAsset || !canWrite) return;
    const account = pendingDeleteAsset;
    const label = formatAccountLabel(account);
    setDeletingAsset(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await api.deleteAsset(account.id);
      setPendingDeleteAsset(null);
      setStatusMsg(`Deleted "${label}".`);
      await loadAll();
    } catch (err) {
      setPendingDeleteAsset(null);
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to delete asset account.");
    } finally {
      setDeletingAsset(false);
    }
  }

  return (
    <div className="space-y-6">
      {/* Page Header */}
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Banking &amp; Cashflow
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Manually track checking, savings, investment, and property values alongside scheduled
            transfers, deposits, and expenses.
          </p>
        </div>

        {canWrite && (
          <button
            type="button"
            onClick={() => openCreateAssetModal("checking")}
            className="inline-flex items-center gap-1.5 self-start rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
          >
            <Plus className="h-4 w-4" />
            Add Account
          </button>
        )}
      </div>

      {errorMsg && (
        <div
          role="alert"
          aria-live="assertive"
          className="rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
        >
          {errorMsg}
        </div>
      )}
      {statusMsg && (
        <div
          role="status"
          aria-live="polite"
          className="rounded-xl border border-emerald-500/40 bg-emerald-50 px-4 py-3 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200"
        >
          {statusMsg}
        </div>
      )}

      {/* Asset Totals Strip */}
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Total Assets
          </p>
          <p className="mt-1.5 text-xl font-bold text-slate-900 tabular-nums dark:text-white">
            {formatCurrency(totals.totalAssets)}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            {assets.length} total account{assets.length === 1 ? "" : "s"}
          </p>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Checking
          </p>
          <p className="mt-1.5 text-xl font-bold text-sky-600 tabular-nums dark:text-sky-400">
            {formatCurrency(totals.checking)}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">Operating cash</p>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Savings
          </p>
          <p className="mt-1.5 text-xl font-bold text-emerald-600 tabular-nums dark:text-emerald-400">
            {formatCurrency(totals.savings)}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">Liquid reserves</p>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Investments
          </p>
          <p className="mt-1.5 text-xl font-bold text-indigo-600 tabular-nums dark:text-indigo-400">
            {formatCurrency(totals.investments)}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Retirement &amp; brokerage
          </p>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Property Value
          </p>
          <p className="mt-1.5 text-xl font-bold text-amber-600 tabular-nums dark:text-amber-400">
            {formatCurrency(totals.property)}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Home &amp; real estate
          </p>
        </div>
      </section>

      {/* Account Groups: Checking, Savings, Investment */}
      {loading && assets.length === 0 ? (
        <div className="rounded-2xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
          Loading accounts...
        </div>
      ) : (
        <div className="space-y-6">
          {SECTION_META.map((section) => {
            const Icon = section.icon;
            const group = assets.filter((a) => a.account_type === section.type);
            const groupTotal = group.reduce((s, a) => s + a.balance, 0);

            return (
              <section key={section.type} className="space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2.5">
                    <div
                      className={`flex h-8 w-8 items-center justify-center rounded-lg ${section.accent}`}
                    >
                      <Icon className="h-4 w-4" />
                    </div>
                    <div>
                      <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                        {section.title}
                      </h2>
                      <p className="text-xs text-slate-500 dark:text-slate-400">
                        {section.description}
                      </p>
                    </div>
                  </div>

                  <div className="flex items-center gap-3">
                    <span className="text-sm font-bold tabular-nums text-slate-900 dark:text-white">
                      {formatCurrency(groupTotal)}
                    </span>
                    {canWrite && (
                      <button
                        type="button"
                        onClick={() => openCreateAssetModal(section.type)}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
                      >
                        <Plus className="h-3.5 w-3.5" />
                        Add {ASSET_TYPE_LABELS[section.type]}
                      </button>
                    )}
                  </div>
                </div>

                {group.length === 0 ? (
                  <div className="rounded-2xl border border-dashed border-slate-300 bg-white/60 px-5 py-6 text-center text-xs text-slate-500 dark:border-slate-800 dark:bg-slate-900/50 dark:text-slate-400">
                    No {ASSET_TYPE_LABELS[section.type].toLowerCase()} accounts added yet.
                  </div>
                ) : (
                  <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                    {group.map((acc) => {
                      const isEditingBalance = inlineEditId === acc.id;
                      const isSavingBalance = savingInlineId === acc.id;

                      return (
                        <article
                          key={acc.id}
                          className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900"
                        >
                          <div className="flex items-start justify-between gap-3">
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                                  {ASSET_TYPE_LABELS[acc.account_type]}
                                </span>
                                {acc.subtype && (
                                  <span
                                    className={`rounded-md px-2 py-0.5 text-[11px] font-semibold ${
                                      acc.account_type === "property"
                                        ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                                        : "bg-indigo-500/15 text-indigo-700 dark:text-indigo-300"
                                    }`}
                                  >
                                    {ASSET_SUBTYPE_LABELS[acc.subtype]}
                                  </span>
                                )}
                              </div>
                              <div className="mt-1.5 flex items-baseline gap-2">
                                <h3 className="truncate text-base font-semibold text-slate-900 dark:text-white">
                                  {acc.name}
                                </h3>
                                {formatAccountLast4(acc.account_last4) && (
                                  <span className="shrink-0 font-mono text-xs font-medium text-slate-500 dark:text-slate-400">
                                    {formatAccountLast4(acc.account_last4)}
                                  </span>
                                )}
                              </div>
                            </div>

                            {canWrite && (
                              <div className="flex shrink-0 items-center gap-1">
                                <button
                                  type="button"
                                  onClick={() => openEditAssetModal(acc)}
                                  aria-label={`Edit ${formatAccountLabel(acc)}`}
                                  title="Edit account details"
                                  className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
                                >
                                  <Edit3 className="h-3.5 w-3.5" />
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setPendingDeleteAsset(acc)}
                                  aria-label={`Delete ${formatAccountLabel(acc)}`}
                                  title="Delete account"
                                  className="rounded-lg p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600 dark:hover:bg-rose-950/60 dark:hover:text-rose-400"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            )}
                          </div>

                          {/* Quick Inline Balance Editor */}
                          <div className="mt-4">
                            {isEditingBalance ? (
                              <form
                                onSubmit={(e) => {
                                  e.preventDefault();
                                  void saveInlineBalance(acc);
                                }}
                                className="flex items-center gap-2"
                              >
                                <div className="relative flex-1">
                                  <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-sm text-slate-400">
                                    $
                                  </span>
                                    <input
                                      type="number"
                                      step="0.01"
                                      min={acc.account_type === "property" ? "0" : -MAX_MONETARY_AMOUNT}
                                      max={MAX_MONETARY_AMOUNT}
                                      required
                                      autoFocus
                                      aria-label={
                                        acc.account_type === "property"
                                          ? `Value for ${formatAccountLabel(acc)}`
                                          : `Reconcile balance for ${formatAccountLabel(acc)}`
                                      }
                                      value={inlineBalance}
                                      onChange={(e) => setInlineBalance(e.target.value)}
                                      onKeyDown={(e) => {
                                        if (e.key === "Escape") {
                                          setInlineEditId(null);
                                        }
                                      }}
                                      className="w-full rounded-xl border border-sky-500 bg-white py-1.5 pl-7 pr-3 text-base font-bold text-slate-900 outline-none ring-2 ring-sky-500/20 dark:bg-slate-950 dark:text-white"
                                    />
                                  </div>
                                  <button
                                    type="submit"
                                    disabled={isSavingBalance}
                                    aria-label={
                                      acc.account_type === "property"
                                        ? "Save value"
                                        : "Save reconciled balance"
                                    }
                                    className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-sky-600 text-white hover:bg-sky-500 disabled:opacity-50"
                                  >
                                    <Check className="h-4 w-4" />
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => setInlineEditId(null)}
                                    aria-label="Cancel balance reconciliation"
                                    className="inline-flex h-9 w-9 items-center justify-center rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                                  >
                                    <X className="h-4 w-4" />
                                  </button>
                                </form>
                              ) : canWrite ? (
                                <div className="flex items-center justify-between gap-2">
                                  <button
                                    type="button"
                                    onClick={() => startInlineEdit(acc)}
                                    title={
                                      acc.account_type === "property"
                                        ? "Click to update property value inline"
                                        : "Click to reconcile balance inline"
                                    }
                                    className="group inline-flex items-baseline gap-2 rounded-lg text-left transition hover:text-sky-600 dark:hover:text-sky-400"
                                  >
                                    <span
                                      className={`text-2xl font-bold tracking-tight tabular-nums ${
                                        acc.balance < 0
                                          ? "text-rose-600 dark:text-rose-400"
                                          : "text-slate-900 group-hover:text-sky-600 dark:text-white dark:group-hover:text-sky-400"
                                      }`}
                                    >
                                      {formatCurrency(acc.balance)}
                                    </span>
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => startInlineEdit(acc)}
                                    title={
                                      acc.account_type === "property"
                                        ? "Update property value"
                                        : "Reconcile against statement balance"
                                    }
                                    className="inline-flex items-center gap-1 rounded-lg border border-sky-500/40 bg-sky-50 px-2.5 py-1 text-xs font-semibold text-sky-800 transition hover:bg-sky-100 dark:border-sky-500/30 dark:bg-sky-950/40 dark:text-sky-200 dark:hover:bg-sky-950/70"
                                  >
                                    <Scale className="h-3.5 w-3.5" />
                                    {acc.account_type === "property" ? "Update Value" : "Reconcile"}
                                  </button>
                                </div>
                              ) : (
                                <div className="flex items-center justify-between gap-2">
                                  <span
                                    className={`text-2xl font-bold tracking-tight tabular-nums ${
                                      acc.balance < 0
                                        ? "text-rose-600 dark:text-rose-400"
                                        : "text-slate-900 dark:text-white"
                                    }`}
                                  >
                                    {formatCurrency(acc.balance)}
                                  </span>
                                </div>
                              )}
                          </div>

                          {acc.notes && (
                            <p
                              title={acc.notes}
                              className="mt-3 line-clamp-2 whitespace-pre-wrap break-words rounded-lg bg-slate-50 px-2.5 py-1.5 text-xs text-slate-600 dark:bg-slate-800/60 dark:text-slate-300"
                            >
                              {acc.notes}
                            </p>
                          )}

                          <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3 dark:border-slate-800/80">
                            <p className="text-[11px] text-slate-500 dark:text-slate-400">
                              Updated {formatDate(acc.updated_at)}
                            </p>
                            <div className="flex items-center gap-1.5">
                              <button
                                type="button"
                                onClick={() => openAccountRegister(acc, false)}
                                title="View account register"
                                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                              >
                                <BookOpen className="h-3.5 w-3.5" />
                                Register
                              </button>
                              {canWrite && (
                                <button
                                  type="button"
                                  onClick={() => openAccountRegister(acc, true)}
                                  className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-xs font-semibold text-emerald-700 transition hover:bg-emerald-500/20 dark:text-emerald-300"
                                >
                                  <Plus className="h-3.5 w-3.5" />
                                  Debit / Credit
                                </button>
                              )}
                            </div>
                          </div>
                        </article>
                      );
                    })}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      )}

      {/* Cashflow Scheduler & Ledger Section */}
      <CashflowScheduler
        assets={assets}
        debts={debts}
        cashflows={cashflows}
        ledger={ledger}
        includeInactive={includeInactiveCashflows}
        onToggleIncludeInactive={setIncludeInactiveCashflows}
        ledgerAccountFilter={ledgerAccountFilter}
        onLedgerAccountFilterChange={setLedgerAccountFilter}
        onChanged={async (msg) => {
          if (msg) setStatusMsg(msg);
          await loadAll();
        }}
      />

      {/* Add / Edit Asset Account Modal */}
      {assetModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="asset-modal-title"
        >
          <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-5 flex items-center justify-between">
              <h2
                id="asset-modal-title"
                className="text-lg font-semibold text-slate-900 dark:text-white"
              >
                {editingAsset ? "Edit Asset Account" : "Add Asset Account"}
              </h2>
              <button
                type="button"
                onClick={() => setAssetModalOpen(false)}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {assetModalError && (
              <div
                role="alert"
                aria-live="assertive"
                className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
              >
                {assetModalError}
              </div>
            )}

            <form onSubmit={handleSaveAsset} className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-3">
                <div className="sm:col-span-2">
                  <label
                    htmlFor="asset-name"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Account Name
                  </label>
                  <input
                    id="asset-name"
                    type="text"
                    required
                    maxLength={150}
                    placeholder={
                      assetForm.account_type === "property"
                        ? "e.g., Primary Residence, Rental Duplex"
                        : "e.g., Main Checking, Ally HYSA, Fidelity Roth IRA"
                    }
                    value={assetForm.name}
                    onChange={(e) => setAssetForm({ ...assetForm, name: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label
                    htmlFor="asset-last4"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Last 4 Digits
                  </label>
                  <input
                    id="asset-last4"
                    type="text"
                    inputMode="numeric"
                    maxLength={4}
                    pattern="[0-9]{4}"
                    title="Enter exactly 4 numeric digits (0-9)"
                    placeholder="1234"
                    value={assetForm.account_last4}
                    onChange={(e) =>
                      setAssetForm({
                        ...assetForm,
                        account_last4: e.target.value.replace(/\D/g, "").slice(0, 4),
                      })
                    }
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 font-mono text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  Account Type
                </label>
                <select
                  value={assetForm.account_type}
                  onChange={(e) => {
                    const nextType = e.target.value as AssetAccountType;
                    setAssetForm({
                      ...assetForm,
                      account_type: nextType,
                      subtype:
                        nextType === "investment"
                          ? INVESTMENT_SUBTYPES.includes(assetForm.subtype as AssetSubtype)
                            ? assetForm.subtype
                            : "brokerage"
                          : nextType === "property"
                            ? PROPERTY_SUBTYPES.includes(assetForm.subtype as AssetSubtype)
                              ? assetForm.subtype
                              : "primary_home"
                            : "",
                    });
                  }}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                >
                  <option value="checking">Checking</option>
                  <option value="savings">Savings</option>
                  <option value="investment">Investment</option>
                  <option value="annuity">Annuity</option>
                  <option value="property">Property / Real Estate</option>
                </select>
              </div>

              {assetForm.account_type === "investment" && (
                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Investment Subtype
                  </label>
                  <select
                    value={assetForm.subtype}
                    onChange={(e) =>
                      setAssetForm({
                        ...assetForm,
                        subtype: e.target.value as AssetSubtype | "",
                      })
                    }
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  >
                    <option value="">Unspecified Investment</option>
                    {INVESTMENT_SUBTYPES.map((sub) => (
                      <option key={sub} value={sub}>
                        {ASSET_SUBTYPE_LABELS[sub]}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              {assetForm.account_type === "property" && (
                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Property Type
                  </label>
                  <select
                    value={assetForm.subtype}
                    onChange={(e) =>
                      setAssetForm({
                        ...assetForm,
                        subtype: e.target.value as AssetSubtype | "",
                      })
                    }
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  >
                    <option value="">Unspecified Property</option>
                    {PROPERTY_SUBTYPES.map((sub) => (
                      <option key={sub} value={sub}>
                        {ASSET_SUBTYPE_LABELS[sub]}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              <div>
                <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  {assetForm.account_type === "property"
                    ? "Estimated Property Value ($)"
                    : "Current Balance ($)"}
                </label>
                <input
                  type="number"
                  step="0.01"
                  min={assetForm.account_type === "property" ? "0" : -MAX_MONETARY_AMOUNT}
                  max={MAX_MONETARY_AMOUNT}
                  required
                  value={assetForm.balance}
                  onChange={(e) => setAssetForm({ ...assetForm, balance: e.target.value })}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label
                    htmlFor="asset-notes"
                    className="block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Notes (Optional)
                  </label>
                  {assetForm.notes.length > 0 && (
                    <span className="text-[11px] text-slate-400 tabular-nums">
                      {assetForm.notes.length}/1000
                    </span>
                  )}
                </div>
                <textarea
                  id="asset-notes"
                  rows={2}
                  maxLength={1000}
                  placeholder={
                    assetForm.account_type === "property"
                      ? "e.g., Zillow estimate, property tax escrow details"
                      : "e.g., Joint household account, 4.25% APY"
                  }
                  value={assetForm.notes}
                  onChange={(e) => setAssetForm({ ...assetForm, notes: e.target.value })}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setAssetModalOpen(false)}
                  className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingAsset}
                  className="rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                >
                  {savingAsset ? "Saving..." : editingAsset ? "Save Changes" : "Create Account"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={pendingDeleteAsset !== null}
        title="Delete Account"
        description={
          pendingDeleteAsset
            ? `Delete "${formatAccountLabel(pendingDeleteAsset)}"? Any scheduled cashflows and ledger entries tied to this account will also be deleted.`
            : ""
        }
        confirmLabel="Delete Account"
        busyLabel="Deleting..."
        tone="danger"
        busy={deletingAsset}
        onConfirm={confirmDeleteAsset}
        onCancel={() => setPendingDeleteAsset(null)}
      />
    </div>
  );
}
