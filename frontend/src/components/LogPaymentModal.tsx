import { useState, type FormEvent } from "react";
import { DollarSign, X } from "lucide-react";
import { ApiError, api } from "../api/client";
import type { DebtAccountResponse, DebtPaymentResponse } from "../types/api";
import { formatAccountLabel, formatCurrency, toIsoDate } from "../utils/format";

interface LogPaymentModalProps {
  debt: DebtAccountResponse;
  onClose: () => void;
  onSuccess: (payment: DebtPaymentResponse) => void;
}

export function LogPaymentModal({ debt, onClose, onSuccess }: LogPaymentModalProps) {
  const defaultAmount = debt.min_payment > 0 ? Math.min(debt.min_payment, debt.balance) : debt.balance;
  const [amount, setAmount] = useState<string>(defaultAmount > 0 ? defaultAmount.toFixed(2) : "");
  const [paymentDate, setPaymentDate] = useState<string>(toIsoDate());
  const [note, setNote] = useState<string>("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const parsedAmount = Number.parseFloat(amount);
  const projectedBalance =
    Number.isFinite(parsedAmount) && parsedAmount > 0
      ? Math.max(0, debt.balance - parsedAmount)
      : debt.balance;

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);

    if (!Number.isFinite(parsedAmount) || parsedAmount <= 0) {
      setErrorMsg("Payment amount must be greater than $0.00.");
      return;
    }

    setSubmitting(true);
    try {
      const payment = await api.createDebtPayment(debt.id, {
        amount: Number(parsedAmount.toFixed(2)),
        payment_date: paymentDate,
        note: note.trim() ? note.trim() : null,
      });
      onSuccess(payment);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to log payment.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="log-payment-title"
    >
      <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-5 flex items-start justify-between gap-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
              <DollarSign className="h-5 w-5" />
            </div>
            <div>
              <h2
                id="log-payment-title"
                className="text-lg font-semibold text-slate-900 dark:text-white"
              >
                Log Debt Payment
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
            <p className="text-slate-500 dark:text-slate-400">Current Balance</p>
            <p className="mt-0.5 text-sm font-semibold text-slate-900 dark:text-white">
              {formatCurrency(debt.balance)}
            </p>
          </div>
          <div>
            <p className="text-slate-500 dark:text-slate-400">Balance After Payment</p>
            <p className="mt-0.5 text-sm font-semibold text-emerald-600 dark:text-emerald-400">
              {formatCurrency(projectedBalance)}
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
            <div className="mb-1 flex items-center justify-between">
              <label
                htmlFor="payment-amount"
                className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Amount ($)
              </label>
              <div className="flex gap-2">
                {debt.min_payment > 0 && (
                  <button
                    type="button"
                    onClick={() => setAmount(debt.min_payment.toFixed(2))}
                    className="text-xs font-medium text-emerald-600 hover:underline dark:text-emerald-400"
                  >
                    Min ({formatCurrency(debt.min_payment)})
                  </button>
                )}
                {debt.balance > 0 && (
                  <button
                    type="button"
                    onClick={() => setAmount(debt.balance.toFixed(2))}
                    className="text-xs font-medium text-sky-600 hover:underline dark:text-sky-400"
                  >
                    Pay Full
                  </button>
                )}
              </div>
            </div>
            <input
              id="payment-amount"
              type="number"
              step="0.01"
              min="0.01"
              required
              value={amount}
              onChange={(e) => setAmount(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
          </div>

          <div>
            <label
              htmlFor="payment-date"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Payment Date
            </label>
            <input
              id="payment-date"
              type="date"
              required
              value={paymentDate}
              onChange={(e) => setPaymentDate(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
          </div>

          <div>
            <label
              htmlFor="payment-note"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Note (Optional)
            </label>
            <textarea
              id="payment-note"
              rows={2}
              maxLength={1000}
              placeholder="e.g., Extra principal payment from bonus"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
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
              className="rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
            >
              {submitting ? "Logging..." : "Log Payment"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
