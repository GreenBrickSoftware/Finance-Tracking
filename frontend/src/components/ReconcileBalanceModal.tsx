import { useState, type FormEvent } from "react";
import { Scale, X } from "lucide-react";
import { ApiError, api } from "../api/client";
import type { DebtAccountResponse, DebtEntryType, DebtPaymentResponse } from "../types/api";
import { formatAccountLabel, formatCurrency, toIsoDate } from "../utils/format";

interface ReconcileBalanceModalProps {
  debt: DebtAccountResponse;
  onClose: () => void;
  onSuccess: (entry: DebtPaymentResponse) => void;
}

export function ReconcileBalanceModal({
  debt,
  onClose,
  onSuccess,
}: ReconcileBalanceModalProps) {
  const [statementBalance, setStatementBalance] = useState<string>(debt.balance.toFixed(2));
  const [positiveType, setPositiveType] = useState<"interest_charge" | "fee" | "adjustment">(
    "interest_charge"
  );
  const [negativeType, setNegativeType] = useState<"adjustment" | "payment">("adjustment");
  const [entryDate, setEntryDate] = useState<string>(toIsoDate());
  const [note, setNote] = useState<string>("Statement balance reconciliation");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const parsedStatement = Number.parseFloat(statementBalance);
  const isValidStatement = Number.isFinite(parsedStatement) && parsedStatement >= 0;
  const delta = isValidStatement
    ? Math.round((parsedStatement - debt.balance) * 100) / 100
    : 0;

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);

    if (!isValidStatement) {
      setErrorMsg("Enter a valid non-negative statement balance.");
      return;
    }
    if (delta === 0) {
      setErrorMsg("Statement balance already matches your tracked balance ($0.00 difference).");
      return;
    }

    let entryType: DebtEntryType;
    let payloadAmount: number;
    if (delta > 0) {
      entryType = positiveType;
      payloadAmount = Number(delta.toFixed(2));
    } else if (negativeType === "payment") {
      entryType = "payment";
      payloadAmount = Number(Math.abs(delta).toFixed(2));
    } else {
      entryType = "adjustment";
      payloadAmount = Number(delta.toFixed(2));
    }

    setSubmitting(true);
    try {
      const entry = await api.createDebtPayment(debt.id, {
        entry_type: entryType,
        amount: payloadAmount,
        payment_date: entryDate,
        note: note.trim() ? note.trim() : null,
      });
      onSuccess(entry);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to reconcile balance.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="reconcile-balance-title"
    >
      <div className="max-h-[90vh] w-full max-w-md overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-5 flex items-start justify-between gap-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-sky-500/15 text-sky-600 dark:text-sky-400">
              <Scale className="h-5 w-5" />
            </div>
            <div>
              <h2
                id="reconcile-balance-title"
                className="text-lg font-semibold text-slate-900 dark:text-white"
              >
                Reconcile Statement Balance
              </h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                {formatAccountLabel(debt)}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close modal"
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mb-4 grid grid-cols-2 gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-950/60">
          <div>
            <p className="text-slate-500 dark:text-slate-400">Tracked Balance</p>
            <p className="mt-0.5 text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
              {formatCurrency(debt.balance)}
            </p>
          </div>
          <div>
            <p className="text-slate-500 dark:text-slate-400">Difference (Statement − Tracked)</p>
            <p
              className={`mt-0.5 text-sm font-semibold tabular-nums ${
                delta > 0
                  ? "text-rose-600 dark:text-rose-400"
                  : delta < 0
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-slate-600 dark:text-slate-300"
              }`}
            >
              {delta > 0 ? "+" : delta < 0 ? "−" : ""}
              {formatCurrency(Math.abs(delta))}
            </p>
          </div>
        </div>

        {errorMsg && (
          <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
            {errorMsg}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="reconcile-statement-balance"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Actual Statement Balance ($)
            </label>
            <input
              id="reconcile-statement-balance"
              type="number"
              step="0.01"
              min="0"
              required
              value={statementBalance}
              onChange={(e) => setStatementBalance(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
          </div>

          {isValidStatement && delta > 0 && (
            <div className="space-y-2 rounded-xl border border-amber-500/30 bg-amber-50/70 p-3 dark:bg-amber-950/30">
              <p className="text-xs font-medium text-amber-900 dark:text-amber-200">
                Statement is <span className="font-bold">{formatCurrency(delta)}</span> higher. Log
                this difference as:
              </p>
              <div className="grid grid-cols-3 gap-2">
                {(
                  [
                    { value: "interest_charge", label: "Interest Charge" },
                    { value: "fee", label: "Fee" },
                    { value: "adjustment", label: "Adjustment" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setPositiveType(opt.value)}
                    className={`rounded-lg border px-2 py-1.5 text-xs font-semibold transition ${
                      positiveType === opt.value
                        ? "border-amber-600 bg-amber-600 text-white dark:border-amber-400 dark:bg-amber-500 dark:text-slate-950"
                        : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          )}

          {isValidStatement && delta < 0 && (
            <div className="space-y-2 rounded-xl border border-emerald-500/30 bg-emerald-50/70 p-3 dark:bg-emerald-950/30">
              <p className="text-xs font-medium text-emerald-900 dark:text-emerald-200">
                Statement is <span className="font-bold">{formatCurrency(Math.abs(delta))}</span>{" "}
                lower. Log this difference as:
              </p>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setNegativeType("adjustment")}
                  className={`rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
                    negativeType === "adjustment"
                      ? "border-sky-600 bg-sky-600 text-white dark:border-sky-400 dark:bg-sky-500 dark:text-slate-950"
                      : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
                  }`}
                >
                  Balance Adjustment
                </button>
                <button
                  type="button"
                  onClick={() => setNegativeType("payment")}
                  className={`rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
                    negativeType === "payment"
                      ? "border-emerald-600 bg-emerald-600 text-white dark:border-emerald-400 dark:bg-emerald-500 dark:text-slate-950"
                      : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
                  }`}
                >
                  Payment
                </button>
              </div>
            </div>
          )}

          <div>
            <label
              htmlFor="reconcile-date"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Statement Date
            </label>
            <input
              id="reconcile-date"
              type="date"
              required
              value={entryDate}
              onChange={(e) => setEntryDate(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
          </div>

          <div>
            <label
              htmlFor="reconcile-note"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Note (Optional)
            </label>
            <input
              id="reconcile-note"
              type="text"
              maxLength={1000}
              placeholder="Statement balance reconciliation"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting || !isValidStatement || delta === 0}
              className="rounded-xl bg-sky-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-sky-500 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-sky-500 dark:text-slate-950 dark:hover:bg-sky-400"
            >
              {submitting ? "Reconciling..." : "Reconcile Balance"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
