import { useState, type FormEvent } from "react";
import { Calculator, TrendingUp, X } from "lucide-react";
import { ApiError, api } from "../api/client";
import { useModalBehavior } from "../hooks/useModalBehavior";
import type { DebtAccountResponse, DebtEntryType, DebtPaymentResponse } from "../types/api";
import {
  estimateMonthlyInterest,
  formatAccountLabel,
  formatCurrency,
  formatPercent,
  toIsoDate,
} from "../utils/format";

type ChargeEntryType = Exclude<DebtEntryType, "payment">;

interface LogChargeModalProps {
  debt: DebtAccountResponse;
  initialEntryType?: ChargeEntryType;
  onClose: () => void;
  onSuccess: (entry: DebtPaymentResponse) => void;
}

const CHARGE_OPTIONS: Array<{ value: ChargeEntryType; label: string; placeholder: string }> = [
  {
    value: "charge",
    label: "New Spend",
    placeholder: "e.g., Monthly card purchases or new charge",
  },
  {
    value: "interest_charge",
    label: "Interest Charge",
    placeholder: "e.g., Monthly statement interest",
  },
  {
    value: "fee",
    label: "Fee",
    placeholder: "e.g., Late fee or annual membership fee",
  },
  {
    value: "adjustment",
    label: "Adjustment",
    placeholder: "e.g., Balance adjustment or statement credit",
  },
];

export function LogChargeModal({
  debt,
  initialEntryType = "interest_charge",
  onClose,
  onSuccess,
}: LogChargeModalProps) {
  const estimatedMonthly = estimateMonthlyInterest(debt.balance, debt.apr);
  const [entryType, setEntryType] = useState<ChargeEntryType>(initialEntryType);
  const [amount, setAmount] = useState<string>(
    initialEntryType === "interest_charge" && estimatedMonthly > 0
      ? estimatedMonthly.toFixed(2)
      : ""
  );
  const [entryDate, setEntryDate] = useState<string>(toIsoDate());
  const [note, setNote] = useState<string>("");
  const [submitting, setSubmitting] = useState(false);

  useModalBehavior(true, onClose, submitting);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const parsedAmount = Number.parseFloat(amount);
  const isAdjustment = entryType === "adjustment";
  const validDelta =
    Number.isFinite(parsedAmount) && (isAdjustment ? parsedAmount !== 0 : parsedAmount > 0)
      ? parsedAmount
      : 0;
  const projectedBalance = Math.max(0, debt.balance + validDelta);
  const activeOption = CHARGE_OPTIONS.find((opt) => opt.value === entryType) ?? CHARGE_OPTIONS[0];

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);

    if (!Number.isFinite(parsedAmount)) {
      setErrorMsg("Enter a valid dollar amount.");
      return;
    }
    if (isAdjustment) {
      if (parsedAmount === 0) {
        setErrorMsg("Adjustment amount must be non-zero (positive to increase, negative to decrease).");
        return;
      }
    } else if (parsedAmount <= 0) {
      setErrorMsg(`${activeOption.label} amount must be greater than $0.00.`);
      return;
    }

    setSubmitting(true);
    try {
      const entry = await api.createDebtPayment(debt.id, {
        entry_type: entryType,
        amount: Number(parsedAmount.toFixed(2)),
        payment_date: entryDate,
        note: note.trim() ? note.trim() : null,
      });
      onSuccess(entry);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to log charge.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="log-charge-title"
    >
      <div className="max-h-[90vh] w-full max-w-md overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-5 flex items-start justify-between gap-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-500/15 text-amber-600 dark:text-amber-400">
              <TrendingUp className="h-5 w-5" />
            </div>
            <div>
              <h2
                id="log-charge-title"
                className="text-lg font-semibold text-slate-900 dark:text-white"
              >
                Log Interest / Charge
              </h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                {formatAccountLabel(debt)} · {formatPercent(debt.apr, 2)} APR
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
            <p className="text-slate-500 dark:text-slate-400">Current Balance</p>
            <p className="mt-0.5 text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
              {formatCurrency(debt.balance)}
            </p>
          </div>
          <div>
            <p className="text-slate-500 dark:text-slate-400">Balance After Entry</p>
            <p
              className={`mt-0.5 text-sm font-semibold tabular-nums ${
                validDelta > 0
                  ? "text-rose-600 dark:text-rose-400"
                  : validDelta < 0
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-slate-900 dark:text-white"
              }`}
            >
              {formatCurrency(projectedBalance)}
            </p>
            {validDelta !== 0 && (
              <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                {validDelta > 0 ? "+" : "−"}
                {formatCurrency(Math.abs(validDelta))}
                {!debt.is_active && projectedBalance > 0 ? " · reactivates account" : ""}
              </p>
            )}
          </div>
        </div>

        {errorMsg && (
          <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
            {errorMsg}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <span className="mb-1.5 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Entry Type
            </span>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {CHARGE_OPTIONS.map((opt) => {
                const selected = entryType === opt.value;
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setEntryType(opt.value)}
                    className={`rounded-xl border px-2.5 py-2 text-xs font-semibold transition ${
                      selected
                        ? "border-amber-500 bg-amber-500/15 text-amber-800 dark:border-amber-400 dark:text-amber-200"
                        : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-300 dark:hover:bg-slate-800"
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div>
            <div className="mb-1 flex items-center justify-between gap-2">
              <label
                htmlFor="charge-amount"
                className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Amount ($)
              </label>
              {entryType === "interest_charge" && estimatedMonthly > 0 && (
                <button
                  type="button"
                  onClick={() => setAmount(estimatedMonthly.toFixed(2))}
                  className="inline-flex items-center gap-1 text-xs font-medium text-amber-700 hover:underline dark:text-amber-300"
                >
                  <Calculator className="h-3 w-3" />
                  Estimate from APR ({formatCurrency(estimatedMonthly)})
                </button>
              )}
            </div>
            <input
              id="charge-amount"
              type="number"
              step="0.01"
              min={isAdjustment ? undefined : "0.01"}
              required
              placeholder={isAdjustment ? "e.g., 25.00 or -15.00" : "0.00"}
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-amber-500 focus:ring-2 focus:ring-amber-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
            {isAdjustment && (
              <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                Use a positive amount to increase the balance, or a negative amount (e.g., -25.00)
                for a credit or refund. Adjustments are not counted as payoff payments.
              </p>
            )}
          </div>

          <div>
            <label
              htmlFor="charge-date"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Date
            </label>
            <input
              id="charge-date"
              type="date"
              required
              value={entryDate}
              onChange={(e) => setEntryDate(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-amber-500 focus:ring-2 focus:ring-amber-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
          </div>

          <div>
            <label
              htmlFor="charge-note"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Note (Optional)
            </label>
            <textarea
              id="charge-note"
              rows={2}
              maxLength={1000}
              placeholder={activeOption.placeholder}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-amber-500 focus:ring-2 focus:ring-amber-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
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
              disabled={submitting}
              className="rounded-xl bg-amber-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-amber-500 disabled:opacity-60 dark:bg-amber-500 dark:text-slate-950 dark:hover:bg-amber-400"
            >
              {submitting ? "Saving..." : `Log ${activeOption.label}`}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
