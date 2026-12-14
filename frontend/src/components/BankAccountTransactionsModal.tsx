import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  ArrowDownLeft,
  ArrowLeftRight,
  ArrowRight,
  ArrowUpRight,
  Edit3,
  History,
  Plus,
  Repeat,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { EditLedgerEntryModal } from "./EditLedgerEntryModal";
import type {
  AssetAccountResponse,
  BankAccountTransactionResponse,
  BankTransactionType,
  CashflowLedgerResponse,
  DebtAccountResponse,
} from "../types/api";
import {
  ASSET_TYPE_LABELS,
  formatAccountLabel,
  formatCurrency,
  formatDate,
  toIsoDate,
} from "../utils/format";

interface BankAccountTransactionsModalProps {
  account: AssetAccountResponse;
  assets: AssetAccountResponse[];
  debts: DebtAccountResponse[];
  initialShowForm?: boolean;
  initialTransactionType?: BankTransactionType;
  onClose: () => void;
  onChanged: (statusMessage?: string) => Promise<void>;
}

type RecurrenceFilter = "all" | "one_time" | "recurring";

export function BankAccountTransactionsModal({
  account,
  assets,
  debts,
  initialShowForm = false,
  initialTransactionType = "debit",
  onClose,
  onChanged,
}: BankAccountTransactionsModalProps) {
  const todayIso = toIsoDate();

  const [transactions, setTransactions] = useState<BankAccountTransactionResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [bannerMsg, setBannerMsg] = useState<string | null>(null);

  // Filters
  const [typeFilter, setTypeFilter] = useState<"all" | BankTransactionType>("all");
  const [recurrenceFilter, setRecurrenceFilter] = useState<RecurrenceFilter>("all");

  // Add non-recurring transaction form state
  const [showAddForm, setShowAddForm] = useState(initialShowForm);
  const [txType, setTxType] = useState<BankTransactionType>(initialTransactionType);
  const [description, setDescription] = useState("");
  const [amount, setAmount] = useState("");
  const [postedDate, setPostedDate] = useState(todayIso);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Edit / Reverse / Delete state
  const [editingEntry, setEditingEntry] = useState<CashflowLedgerResponse | null>(null);
  const [reverseTarget, setReverseTarget] = useState<BankAccountTransactionResponse | null>(null);
  const [reverseDate, setReverseDate] = useState(todayIso);
  const [reversing, setReversing] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<BankAccountTransactionResponse | null>(null);
  const [deleting, setDeleting] = useState(false);

  const assetsById = useMemo(() => new Map(assets.map((a) => [a.id, a])), [assets]);
  const debtsById = useMemo(() => new Map(debts.map((d) => [d.id, d])), [debts]);

  const loadTransactions = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const list = await api.listAssetTransactions(account.id, { limit: 200 });
      setTransactions(list);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to load transaction history.");
    } finally {
      setLoading(false);
    }
  }, [account.id]);

  useEffect(() => {
    void loadTransactions();
  }, [loadTransactions]);

  const filteredTransactions = useMemo(() => {
    return transactions.filter((tx) => {
      if (typeFilter !== "all" && tx.transaction_type !== typeFilter) {
        return false;
      }
      if (recurrenceFilter === "recurring" && !tx.is_recurring) {
        return false;
      }
      if (recurrenceFilter === "one_time" && tx.is_recurring) {
        return false;
      }
      return true;
    });
  }, [transactions, typeFilter, recurrenceFilter]);

  const parsedAmount = Number.parseFloat(amount);
  const validAmount = Number.isFinite(parsedAmount) && parsedAmount > 0 ? parsedAmount : 0;
  const projectedBalance =
    txType === "credit" ? account.balance + validAmount : account.balance - validAmount;

  async function handleAddTransaction(event: FormEvent) {
    event.preventDefault();
    setFormError(null);
    setBannerMsg(null);

    const cleanedDescription = description.trim();
    if (!cleanedDescription) {
      setFormError("Description is required and cannot be blank.");
      return;
    }
    if (cleanedDescription.length > 150) {
      setFormError("Description must be 150 characters or fewer.");
      return;
    }
    if (!Number.isFinite(parsedAmount) || parsedAmount <= 0) {
      setFormError("Amount must be greater than $0.00.");
      return;
    }
    if (!postedDate) {
      setFormError("Please choose a transaction date.");
      return;
    }

    setSubmitting(true);
    try {
      const res = await api.createAssetTransaction(account.id, {
        transaction_type: txType,
        amount: Number(parsedAmount.toFixed(2)),
        description: cleanedDescription,
        posted_date: postedDate,
        is_recurring: false,
      });
      const prefix = res.transaction.transaction_type === "credit" ? "+" : "−";
      const summary = `Recorded ${res.transaction.transaction_type} "${res.transaction.description}" (${prefix}${formatCurrency(res.transaction.amount)}) on ${formatAccountLabel(account)}.`;
      setDescription("");
      setAmount("");
      setPostedDate(toIsoDate());
      setBannerMsg(summary);
      await Promise.all([loadTransactions(), onChanged(summary)]);
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Failed to record transaction.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleConfirmReverse() {
    if (!reverseTarget) return;
    setReversing(true);
    setErrorMsg(null);
    setBannerMsg(null);
    try {
      const result = await api.reverseLedgerEntry(reverseTarget.id, {
        posted_date: reverseDate,
      });
      const msg = `Reversed "${result.original_entry.title}" and restored affected balances.`;
      setReverseTarget(null);
      setBannerMsg(msg);
      await Promise.all([loadTransactions(), onChanged(msg)]);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to reverse transaction.");
    } finally {
      setReversing(false);
    }
  }

  async function handleConfirmDelete() {
    if (!deleteTarget) return;
    setDeleting(true);
    setErrorMsg(null);
    setBannerMsg(null);
    try {
      const target = deleteTarget;
      await api.deleteLedgerEntry(target.id);
      const msg =
        target.is_reversed || target.reversed_entry_id != null
          ? `Deleted transaction "${target.description}".`
          : `Deleted "${target.description}" and rolled back affected balances.`;
      setDeleteTarget(null);
      setBannerMsg(msg);
      await Promise.all([loadTransactions(), onChanged(msg)]);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to delete transaction.");
    } finally {
      setDeleting(false);
    }
  }

  function toLedgerEntry(tx: BankAccountTransactionResponse): CashflowLedgerResponse {
    return {
      id: tx.id,
      user_id: tx.user_id,
      asset_account_id: tx.asset_account_id,
      to_asset_account_id: tx.to_asset_account_id,
      linked_debt_id: tx.linked_debt_id,
      linked_payment_id: tx.linked_payment_id,
      scheduled_id: tx.scheduled_id,
      title: tx.title,
      flow_type: tx.flow_type,
      amount: tx.amount,
      posted_date: tx.posted_date,
      is_recurring: tx.is_recurring,
      is_reversed: tx.is_reversed,
      reversed_entry_id: tx.reversed_entry_id,
    };
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="account-transactions-modal-title"
    >
      <div className="flex max-h-[90vh] w-full max-w-3xl flex-col rounded-2xl border border-slate-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        {/* Header */}
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 px-6 py-4 dark:border-slate-800">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <History className="h-4 w-4 text-emerald-500" />
              <h2
                id="account-transactions-modal-title"
                className="truncate text-lg font-semibold text-slate-900 dark:text-white"
              >
                Transactions — {formatAccountLabel(account)}
              </h2>
              <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                {ASSET_TYPE_LABELS[account.account_type]}
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              Current balance{" "}
              <span
                className={`font-semibold tabular-nums ${
                  account.balance < 0
                    ? "text-rose-600 dark:text-rose-400"
                    : "text-slate-900 dark:text-white"
                }`}
              >
                {formatCurrency(account.balance)}
              </span>{" "}
              · View transaction history or record a one-time debit or credit
            </p>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setFormError(null);
                setShowAddForm((prev) => !prev);
              }}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
            >
              <Plus className="h-3.5 w-3.5" />
              {showAddForm ? "Hide Form" : "Add Debit / Credit"}
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close transaction history"
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="flex-1 space-y-5 overflow-y-auto p-6">
          {errorMsg && (
            <div className="rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
              {errorMsg}
            </div>
          )}
          {bannerMsg && (
            <div className="rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
              {bannerMsg}
            </div>
          )}

          {/* Add Non-Recurring Debit / Credit Form */}
          {showAddForm && (
            <form
              onSubmit={handleAddTransaction}
              className="space-y-4 rounded-2xl border border-slate-200 bg-slate-50/90 p-4 dark:border-slate-800 dark:bg-slate-950/60"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                    Record One-Time Transaction
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Non-recurring manual entry — immediately updates {formatAccountLabel(account)}
                  </p>
                </div>
                <span className="rounded-md bg-slate-200/80 px-2 py-0.5 text-[11px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                  One-Time
                </span>
              </div>

              {/* Debit / Credit Segmented Control */}
              <div
                role="radiogroup"
                aria-label="Transaction type"
                className="grid grid-cols-2 gap-2 rounded-xl bg-slate-200/70 p-1 dark:bg-slate-900"
              >
                <button
                  type="button"
                  role="radio"
                  aria-checked={txType === "debit"}
                  onClick={() => setTxType("debit")}
                  className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold transition ${
                    txType === "debit"
                      ? "bg-white text-rose-600 shadow-xs dark:bg-slate-800 dark:text-rose-400"
                      : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  <ArrowUpRight className="h-3.5 w-3.5" />
                  Debit (−)
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={txType === "credit"}
                  onClick={() => setTxType("credit")}
                  className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold transition ${
                    txType === "credit"
                      ? "bg-white text-emerald-600 shadow-xs dark:bg-slate-800 dark:text-emerald-400"
                      : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  <ArrowDownLeft className="h-3.5 w-3.5" />
                  Credit (+)
                </button>
              </div>

              {formError && (
                <div className="rounded-xl border border-rose-500/40 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
                  {formError}
                </div>
              )}

              <div className="grid gap-3 sm:grid-cols-12">
                <div className="sm:col-span-6">
                  <label
                    htmlFor="bank-tx-description"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Description
                  </label>
                  <input
                    id="bank-tx-description"
                    type="text"
                    required
                    maxLength={150}
                    placeholder={
                      txType === "credit"
                        ? "e.g., Tax refund, Rebate, Cash deposit"
                        : "e.g., Car repair, ATM withdrawal, Check #1042"
                    }
                    value={description}
                    onChange={(e) => setDescription(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                  />
                </div>

                <div className="sm:col-span-3">
                  <label
                    htmlFor="bank-tx-amount"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Amount ($)
                  </label>
                  <input
                    id="bank-tx-amount"
                    type="number"
                    step="0.01"
                    min="0.01"
                    required
                    placeholder="0.00"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                  />
                </div>

                <div className="sm:col-span-3">
                  <div className="mb-1 flex items-center justify-between">
                    <label
                      htmlFor="bank-tx-date"
                      className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                    >
                      Date
                    </label>
                    {postedDate !== todayIso && (
                      <button
                        type="button"
                        onClick={() => setPostedDate(todayIso)}
                        className="text-[11px] font-medium text-emerald-600 hover:underline dark:text-emerald-400"
                      >
                        Today
                      </button>
                    )}
                  </div>
                  <input
                    id="bank-tx-date"
                    type="date"
                    required
                    value={postedDate}
                    onChange={(e) => setPostedDate(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                  />
                </div>
              </div>

              {/* Live Balance Preview & Submit */}
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-3 dark:border-slate-800">
                <div className="flex items-center gap-1.5 text-xs">
                  <span className="text-slate-500 dark:text-slate-400">New balance:</span>
                  <span className="font-medium tabular-nums text-slate-500 dark:text-slate-400">
                    {formatCurrency(account.balance)}
                  </span>
                  <ArrowRight className="h-3 w-3 text-slate-400" />
                  <span
                    className={`font-semibold tabular-nums ${
                      projectedBalance < 0
                        ? "text-rose-600 dark:text-rose-400"
                        : txType === "credit"
                          ? "text-emerald-600 dark:text-emerald-400"
                          : "text-slate-900 dark:text-white"
                    }`}
                  >
                    {formatCurrency(projectedBalance)}
                  </span>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setShowAddForm(false)}
                    className="rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={submitting}
                    className={`inline-flex items-center gap-1.5 rounded-xl px-4 py-1.5 text-xs font-semibold text-white transition disabled:opacity-60 ${
                      txType === "credit"
                        ? "bg-emerald-600 hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                        : "bg-rose-600 hover:bg-rose-500"
                    }`}
                  >
                    {txType === "credit" ? (
                      <ArrowDownLeft className="h-3.5 w-3.5" />
                    ) : (
                      <ArrowUpRight className="h-3.5 w-3.5" />
                    )}
                    {submitting
                      ? "Saving..."
                      : txType === "credit"
                        ? "Add Credit"
                        : "Add Debit"}
                  </button>
                </div>
              </div>
            </form>
          )}

          {/* Filters Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-1.5">
              {(
                [
                  { id: "all", label: "All" },
                  { id: "credit", label: "Credits (+)" },
                  { id: "debit", label: "Debits (−)" },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setTypeFilter(tab.id)}
                  className={`rounded-full px-3 py-1 text-xs font-semibold transition ${
                    typeFilter === tab.id
                      ? "bg-slate-900 text-white dark:bg-white dark:text-slate-950"
                      : "border border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300 dark:hover:bg-slate-800"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="inline-flex rounded-lg bg-slate-100 p-0.5 dark:bg-slate-950">
                {(
                  [
                    { id: "all", label: "All" },
                    { id: "one_time", label: "One-Time" },
                    { id: "recurring", label: "Recurring" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setRecurrenceFilter(opt.id)}
                    className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                      recurrenceFilter === opt.id
                        ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                        : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <span className="text-xs text-slate-500 tabular-nums dark:text-slate-400">
                {filteredTransactions.length} item{filteredTransactions.length === 1 ? "" : "s"}
              </span>
            </div>
          </div>

          {/* Transaction List */}
          {loading ? (
            <div className="py-10 text-center text-sm text-slate-500 dark:text-slate-400">
              Loading transaction history...
            </div>
          ) : transactions.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center dark:border-slate-700">
              <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
                No transactions yet for {formatAccountLabel(account)}
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                Record a non-recurring debit or credit above, or post a scheduled cashflow to build
                this account&apos;s transaction history.
              </p>
              {!showAddForm && (
                <button
                  type="button"
                  onClick={() => setShowAddForm(true)}
                  className="mt-4 inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Record First Transaction
                </button>
              )}
            </div>
          ) : filteredTransactions.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center dark:border-slate-700">
              <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
                No transactions match the selected filters
              </p>
              <button
                type="button"
                onClick={() => {
                  setTypeFilter("all");
                  setRecurrenceFilter("all");
                }}
                className="mt-2 text-xs font-semibold text-emerald-600 hover:underline dark:text-emerald-400"
              >
                Clear filters
              </button>
            </div>
          ) : (
            <ul className="divide-y divide-slate-200 dark:divide-slate-800">
              {filteredTransactions.map((tx) => {
                const isCredit = tx.transaction_type === "credit";
                const isTransfer = tx.flow_type === "transfer";
                const isReversalEntry = tx.reversed_entry_id != null;
                const isEditOrReverseDisabled = tx.is_reversed || isReversalEntry;

                const counterpartLabel = (() => {
                  if (!isTransfer) return null;
                  if (tx.asset_account_id === account.id) {
                    if (tx.to_asset_account_id != null) {
                      const dst = assetsById.get(tx.to_asset_account_id);
                      return `To ${dst ? formatAccountLabel(dst) : `Account #${tx.to_asset_account_id}`}`;
                    }
                    if (tx.linked_debt_id != null) {
                      const debt = debtsById.get(tx.linked_debt_id);
                      return `To ${debt ? formatAccountLabel(debt) : `Debt #${tx.linked_debt_id}`}`;
                    }
                  } else {
                    const src = assetsById.get(tx.asset_account_id);
                    return `From ${src ? formatAccountLabel(src) : `Account #${tx.asset_account_id}`}`;
                  }
                  return null;
                })();

                return (
                  <li
                    key={tx.id}
                    className={`flex flex-col justify-between gap-3 py-3.5 first:pt-0 last:pb-0 sm:flex-row sm:items-center ${
                      tx.is_reversed ? "opacity-65" : ""
                    }`}
                  >
                    <div className="flex min-w-0 items-start gap-3">
                      <div
                        className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${
                          isTransfer
                            ? "bg-sky-500/15 text-sky-600 dark:text-sky-400"
                            : isCredit
                              ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                              : "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                        }`}
                      >
                        {isTransfer ? (
                          <ArrowLeftRight className="h-4 w-4" />
                        ) : isCredit ? (
                          <ArrowDownLeft className="h-4 w-4" />
                        ) : (
                          <ArrowUpRight className="h-4 w-4" />
                        )}
                      </div>

                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span
                            className={`truncate text-sm font-semibold text-slate-900 dark:text-white ${
                              tx.is_reversed ? "line-through" : ""
                            }`}
                          >
                            {tx.description}
                          </span>
                          <span
                            className={`rounded-md px-1.5 py-0.5 text-[10px] font-semibold ${
                              isCredit
                                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                : "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                            }`}
                          >
                            {isCredit ? "Credit" : "Debit"}
                          </span>
                          {tx.is_recurring ? (
                            <span className="inline-flex items-center gap-1 rounded-md bg-indigo-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700 dark:text-indigo-300">
                              <Repeat className="h-2.5 w-2.5" />
                              Recurring
                            </span>
                          ) : !isReversalEntry ? (
                            <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                              One-Time
                            </span>
                          ) : null}
                          {tx.is_reversed && (
                            <span className="rounded-md bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-300">
                              Reversed
                            </span>
                          )}
                          {isReversalEntry && (
                            <span className="rounded-md bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                              Reversal
                            </span>
                          )}
                        </div>

                        <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
                          <span>{formatDate(tx.posted_date)}</span>
                          {counterpartLabel && (
                            <span className="rounded-md bg-sky-500/10 px-1.5 py-0.5 text-[11px] font-medium text-sky-700 dark:text-sky-300">
                              Transfer · {counterpartLabel}
                            </span>
                          )}
                        </div>
                      </div>
                    </div>

                    <div className="flex items-center justify-between gap-3 sm:justify-end">
                      <span
                        className={`text-sm font-bold tabular-nums whitespace-nowrap ${
                          tx.is_reversed
                            ? "text-slate-400 line-through dark:text-slate-500"
                            : isCredit
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-rose-600 dark:text-rose-400"
                        }`}
                      >
                        {isCredit ? "+" : "−"}
                        {formatCurrency(tx.amount)}
                      </span>

                      <div className="inline-flex items-center gap-1">
                        <button
                          type="button"
                          disabled={isEditOrReverseDisabled}
                          onClick={() => setEditingEntry(toLedgerEntry(tx))}
                          aria-label={`Edit ${tx.description}`}
                          title={
                            tx.is_reversed
                              ? "Cannot edit a reversed entry"
                              : isReversalEntry
                                ? "Cannot edit a reversal entry"
                                : "Edit transaction"
                          }
                          className="rounded-lg border border-slate-200 p-1.5 text-slate-600 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={isEditOrReverseDisabled}
                          onClick={() => {
                            setReverseTarget(tx);
                            setReverseDate(toIsoDate());
                          }}
                          aria-label={`Reverse ${tx.description}`}
                          title={
                            tx.is_reversed
                              ? "Already reversed"
                              : isReversalEntry
                                ? "Cannot reverse a reversal entry"
                                : "Reverse transaction"
                          }
                          className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-1.5 text-amber-700 transition hover:bg-amber-500/20 disabled:cursor-not-allowed disabled:opacity-40 dark:text-amber-300"
                        >
                          <RotateCcw className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setDeleteTarget(tx)}
                          aria-label={`Delete ${tx.description}`}
                          title="Delete transaction"
                          className="rounded-lg border border-rose-200 p-1.5 text-rose-600 transition hover:bg-rose-50 dark:border-rose-500/30 dark:text-rose-400 dark:hover:bg-rose-950/60"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>

      {/* Edit Transaction Modal */}
      {editingEntry && (
        <EditLedgerEntryModal
          entry={editingEntry}
          assets={assets}
          debts={debts}
          onClose={() => setEditingEntry(null)}
          onSuccess={(updated) => {
            setEditingEntry(null);
            const msg = `Updated transaction "${updated.title}" (${formatCurrency(updated.amount)}) and reconciled balances.`;
            setBannerMsg(msg);
            void Promise.all([loadTransactions(), onChanged(msg)]);
          }}
        />
      )}

      {/* Reverse Confirmation Modal */}
      {reverseTarget && (
        <div
          className="fixed inset-0 z-60 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="reverse-account-tx-title"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-4 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-500/15 text-amber-600 dark:text-amber-400">
                  <RotateCcw className="h-4 w-4" />
                </div>
                <h3
                  id="reverse-account-tx-title"
                  className="text-lg font-semibold text-slate-900 dark:text-white"
                >
                  Reverse Transaction
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setReverseTarget(null)}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mb-4 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm dark:border-slate-800 dark:bg-slate-950/60">
              <p className="font-semibold text-slate-900 dark:text-white">
                {reverseTarget.description}
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                {reverseTarget.transaction_type === "credit" ? "Credit" : "Debit"} •{" "}
                {formatCurrency(reverseTarget.amount)} • {formatDate(reverseTarget.posted_date)}
              </p>
            </div>

            <p className="mb-4 text-xs text-slate-600 dark:text-slate-300">
              Reversing marks this entry as <strong>Reversed</strong>, inserts a compensating
              reversal row, and restores affected balances.
            </p>

            <div className="mb-5">
              <label
                htmlFor="reverse-account-tx-date"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Reversal Date
              </label>
              <input
                id="reverse-account-tx-date"
                type="date"
                value={reverseDate}
                onChange={(e) => setReverseDate(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setReverseTarget(null)}
                className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={reversing}
                onClick={() => void handleConfirmReverse()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-amber-600 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-500 disabled:opacity-60 dark:bg-amber-500 dark:text-slate-950 dark:hover:bg-amber-400"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                {reversing ? "Reversing..." : "Confirm Reversal"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Delete Confirmation Modal */}
      {deleteTarget && (
        <div
          className="fixed inset-0 z-60 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-account-tx-title"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-4 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-rose-500/15 text-rose-600 dark:text-rose-400">
                  <Trash2 className="h-4 w-4" />
                </div>
                <h3
                  id="delete-account-tx-title"
                  className="text-lg font-semibold text-slate-900 dark:text-white"
                >
                  Delete Transaction
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mb-4 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm dark:border-slate-800 dark:bg-slate-950/60">
              <p className="font-semibold text-slate-900 dark:text-white">
                {deleteTarget.description}
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                {deleteTarget.transaction_type === "credit" ? "Credit" : "Debit"} •{" "}
                {formatCurrency(deleteTarget.amount)} • {formatDate(deleteTarget.posted_date)}
              </p>
            </div>

            <p className="mb-5 text-xs text-slate-600 dark:text-slate-300">
              {deleteTarget.is_reversed || deleteTarget.reversed_entry_id != null
                ? "This entry's balance impact was already reversed. Deleting it removes the record without altering current balances."
                : "Deleting this transaction permanently removes it from history and atomically reverses its impact on account balances."}
            </p>

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={() => void handleConfirmDelete()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-500 disabled:opacity-60"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {deleting ? "Deleting..." : "Delete Transaction"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
