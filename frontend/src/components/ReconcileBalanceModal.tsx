import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Calculator, CalendarClock, ChevronDown, ChevronUp, Info, Scale, X } from "lucide-react";
import { ApiError, api } from "../api/client";
import { useModalBehavior } from "../hooks/useModalBehavior";
import type {
  DebtAccountResponse,
  DebtReconcileResponse,
  ScheduledDebtChargeResponse,
} from "../types/api";
import {
  CASHFLOW_FREQUENCY_LABELS,
  estimateMonthlyInterest,
  formatAccountLabel,
  formatCurrency,
  formatDate,
  toIsoDate,
} from "../utils/format";
import { MAX_MONETARY_AMOUNT, isValidIsoDate } from "../utils/validation";

interface ReconcileBalanceModalProps {
  debt: DebtAccountResponse;
  scheduledCharges: ScheduledDebtChargeResponse[];
  chargesLoadError?: boolean;
  onClose: () => void;
  onSuccess: (result: DebtReconcileResponse) => void;
}

function roundMoney(value: number): number {
  return Math.round(value * 100) / 100;
}

function parseMoneyOrZero(raw: string): number {
  if (!raw.trim()) return 0;
  const parsed = Number.parseFloat(raw);
  return Number.isFinite(parsed) ? roundMoney(parsed) : Number.NaN;
}

function distributeAcrossSchedules(
  totalSpend: number,
  schedules: ScheduledDebtChargeResponse[]
): Record<number, string> {
  const result: Record<number, string> = {};
  if (schedules.length === 0) return result;
  if (totalSpend <= 0) {
    for (const s of schedules) {
      result[s.id] = "0.00";
    }
    return result;
  }

  const totalCents = Math.round(totalSpend * 100);
  if (schedules.length === 1) {
    result[schedules[0].id] = (totalCents / 100).toFixed(2);
    return result;
  }

  const weights = schedules.map((s) => Math.max(1, Math.round(s.estimated_amount * 100)));
  const totalWeight = weights.reduce((acc, w) => acc + w, 0);
  let allocated = 0;

  schedules.forEach((sched, idx) => {
    let shareCents: number;
    if (idx === schedules.length - 1) {
      shareCents = Math.max(0, totalCents - allocated);
    } else {
      const remainingSlots = schedules.length - idx - 1;
      const rawShare = Math.round(totalCents * (weights[idx] / totalWeight));
      const minShare = totalCents >= schedules.length ? 1 : 0;
      const maxShare = Math.max(minShare, totalCents - allocated - (totalCents >= schedules.length ? remainingSlots : 0));
      shareCents = Math.max(minShare, Math.min(rawShare, maxShare));
    }
    allocated += shareCents;
    result[sched.id] = (shareCents / 100).toFixed(2);
  });

  return result;
}

export function ReconcileBalanceModal({
  debt,
  scheduledCharges,
  chargesLoadError = false,
  onClose,
  onSuccess,
}: ReconcileBalanceModalProps) {
  const todayIso = toIsoDate();
  const activeCharges = useMemo(
    () =>
      scheduledCharges
        .filter((c) => c.is_active)
        .sort((a, b) => a.next_date.localeCompare(b.next_date) || a.id - b.id),
    [scheduledCharges]
  );

  const estimatedAprInterest = useMemo(
    () => estimateMonthlyInterest(debt.balance, debt.apr),
    [debt.balance, debt.apr]
  );

  const [statementBalance, setStatementBalance] = useState<string>(debt.balance.toFixed(2));
  const [entryDate, setEntryDate] = useState<string>(todayIso);
  const [newSpendInput, setNewSpendInput] = useState<string>("0.00");
  const [interestInput, setInterestInput] = useState<string>("0.00");
  const [feeInput, setFeeInput] = useState<string>("0.00");
  const [adjustmentInput, setAdjustmentInput] = useState<string>("0.00");
  const [negativeType, setNegativeType] = useState<"adjustment" | "payment">("adjustment");
  const [showAdvancedFields, setShowAdvancedFields] = useState<boolean>(false);
  const [note, setNote] = useState<string>("Statement balance reconciliation");

  // Auto-select schedules that are due on or before the reconcile date.
  const [selectedChargeIds, setSelectedChargeIds] = useState<number[]>(() =>
    activeCharges.filter((c) => c.next_date <= todayIso).map((c) => c.id)
  );
  const [perScheduleSpend, setPerScheduleSpend] = useState<Record<number, string>>({});
  const [submitting, setSubmitting] = useState(false);

  useModalBehavior(true, onClose, submitting);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const selectedSchedules = useMemo(
    () => activeCharges.filter((c) => selectedChargeIds.includes(c.id)),
    [activeCharges, selectedChargeIds]
  );

  const parsedStatement = Number.parseFloat(statementBalance);
  const isValidStatement =
    Number.isFinite(parsedStatement) &&
    parsedStatement >= 0 &&
    parsedStatement <= MAX_MONETARY_AMOUNT;
  const delta = isValidStatement ? roundMoney(parsedStatement - debt.balance) : 0;

  const parsedSpend = parseMoneyOrZero(newSpendInput);
  const parsedInterest = parseMoneyOrZero(interestInput);
  const parsedFee = parseMoneyOrZero(feeInput);
  const parsedAdjustment = parseMoneyOrZero(adjustmentInput);

  // When delta < 0 and user didn't enter advanced positive spend/interest, treat negative delta
  // cleanly via their selected negativeType (Balance Adjustment or Payment).
  const isSimpleNegativeMode =
    isValidStatement &&
    delta < 0 &&
    !showAdvancedFields &&
    (parsedSpend === 0 || Number.isNaN(parsedSpend)) &&
    (parsedInterest === 0 || Number.isNaN(parsedInterest));

  const effectiveSpend = isSimpleNegativeMode ? 0 : Number.isFinite(parsedSpend) ? parsedSpend : 0;
  const effectiveInterest = isSimpleNegativeMode
    ? 0
    : Number.isFinite(parsedInterest)
      ? parsedInterest
      : 0;
  const effectiveFee = isSimpleNegativeMode ? 0 : Number.isFinite(parsedFee) ? parsedFee : 0;
  const effectivePayment = isSimpleNegativeMode && negativeType === "payment" ? Math.abs(delta) : 0;
  const effectiveAdjustment = isSimpleNegativeMode
    ? negativeType === "adjustment"
      ? delta
      : 0
    : Number.isFinite(parsedAdjustment)
      ? parsedAdjustment
      : 0;

  const breakdownTotal = roundMoney(
    effectiveSpend + effectiveInterest + effectiveFee + effectiveAdjustment - effectivePayment
  );
  const unallocated = isValidStatement ? roundMoney(delta - breakdownTotal) : 0;

  // Keep per-schedule allocations synced when selection count >= 2 or new spend changes.
  useEffect(() => {
    if (selectedSchedules.length >= 2) {
      setPerScheduleSpend(distributeAcrossSchedules(Math.max(0, effectiveSpend), selectedSchedules));
    }
  }, [selectedSchedules, effectiveSpend]);

  function handleStatementBalanceChange(nextRaw: string) {
    setStatementBalance(nextRaw);
    setErrorMsg(null);
    const parsed = Number.parseFloat(nextRaw);
    if (!Number.isFinite(parsed) || parsed < 0) return;

    const nextDelta = roundMoney(parsed - debt.balance);
    if (nextDelta > 0) {
      const autoInterest =
        estimatedAprInterest > 0 ? roundMoney(Math.min(nextDelta, estimatedAprInterest)) : 0;
      const autoSpend = roundMoney(Math.max(0, nextDelta - autoInterest));
      setInterestInput(autoInterest.toFixed(2));
      setNewSpendInput(autoSpend.toFixed(2));
      setFeeInput("0.00");
      setAdjustmentInput("0.00");
    } else {
      setInterestInput("0.00");
      setNewSpendInput("0.00");
      setFeeInput("0.00");
      setAdjustmentInput("0.00");
    }
  }

  function handleUseAprInterest() {
    if (!isValidStatement || delta <= 0) return;
    const clampedInterest = roundMoney(Math.min(delta, estimatedAprInterest));
    const currentFee = Number.isFinite(parsedFee) && parsedFee > 0 ? parsedFee : 0;
    const currentAdj = Number.isFinite(parsedAdjustment) ? parsedAdjustment : 0;
    const remainderSpend = roundMoney(Math.max(0, delta - clampedInterest - currentFee - currentAdj));
    setInterestInput(clampedInterest.toFixed(2));
    setNewSpendInput(remainderSpend.toFixed(2));
  }

  function handleFillRemainderAs(target: "spend" | "interest") {
    if (!isValidStatement) return;
    if (target === "spend") {
      const next = roundMoney(Math.max(0, effectiveSpend + unallocated));
      setNewSpendInput(next.toFixed(2));
    } else {
      const next = roundMoney(Math.max(0, effectiveInterest + unallocated));
      setInterestInput(next.toFixed(2));
    }
  }

  function toggleScheduleSelection(chargeId: number) {
    setSelectedChargeIds((prev) =>
      prev.includes(chargeId) ? prev.filter((id) => id !== chargeId) : [...prev, chargeId]
    );
  }

  const perScheduleSum = useMemo(() => {
    if (selectedSchedules.length < 2) return effectiveSpend;
    let sum = 0;
    for (const sched of selectedSchedules) {
      const val = parseMoneyOrZero(perScheduleSpend[sched.id] ?? "0");
      if (!Number.isFinite(val)) return Number.NaN;
      sum = roundMoney(sum + val);
    }
    return sum;
  }, [selectedSchedules, perScheduleSpend, effectiveSpend]);

  const hasPerScheduleMismatch =
    selectedSchedules.length >= 2 &&
    effectiveSpend > 0 &&
    (!Number.isFinite(perScheduleSum) || Math.abs(perScheduleSum - effectiveSpend) > 0.001);

  const canSubmit =
    !submitting &&
    !chargesLoadError &&
    isValidStatement &&
    isValidIsoDate(entryDate) &&
    Math.abs(unallocated) < 0.001 &&
    !hasPerScheduleMismatch &&
    (delta !== 0 ||
      effectiveSpend > 0 ||
      effectiveInterest > 0 ||
      effectiveFee > 0 ||
      effectiveAdjustment !== 0 ||
      selectedSchedules.length > 0);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);

    if (chargesLoadError) {
      setErrorMsg(
        "Estimated debt charge schedules failed to load. Close and reload debt accounts before reconciling."
      );
      return;
    }

    if (!isValidStatement) {
      setErrorMsg("Enter a valid statement balance between $0.00 and $999,999,999.99.");
      return;
    }

    if (!isValidIsoDate(entryDate)) {
      setErrorMsg("Please select a valid statement date.");
      return;
    }

    if (!isSimpleNegativeMode) {
      if (
        !Number.isFinite(parsedSpend) ||
        parsedSpend < 0 ||
        parsedSpend > MAX_MONETARY_AMOUNT ||
        !Number.isFinite(parsedInterest) ||
        parsedInterest < 0 ||
        parsedInterest > MAX_MONETARY_AMOUNT ||
        !Number.isFinite(parsedFee) ||
        parsedFee < 0 ||
        parsedFee > MAX_MONETARY_AMOUNT ||
        !Number.isFinite(parsedAdjustment) ||
        Math.abs(parsedAdjustment) > MAX_MONETARY_AMOUNT
      ) {
        setErrorMsg("Enter valid bounded amounts (up to $999,999,999.99) for new spend, interest, fees, and adjustments.");
        return;
      }
    }

    if (Math.abs(unallocated) >= 0.001) {
      setErrorMsg(
        `Breakdown total (${formatCurrency(breakdownTotal)}) must match the statement difference (${formatCurrency(delta)}).`
      );
      return;
    }

    if (
      delta === 0 &&
      effectiveSpend === 0 &&
      effectiveInterest === 0 &&
      effectiveFee === 0 &&
      effectiveAdjustment === 0 &&
      selectedSchedules.length === 0
    ) {
      setErrorMsg(
        "Statement balance matches your tracked balance ($0.00 difference) and no scheduled estimates are selected."
      );
      return;
    }

    const updatedEstimates: Array<{ charge_id: number; estimated_amount: number }> = [];
    if (selectedSchedules.length === 1 && effectiveSpend > 0) {
      updatedEstimates.push({
        charge_id: selectedSchedules[0].id,
        estimated_amount: Number(effectiveSpend.toFixed(2)),
      });
    } else if (selectedSchedules.length >= 2 && effectiveSpend > 0) {
      if (!Number.isFinite(perScheduleSum) || Math.abs(perScheduleSum - effectiveSpend) > 0.001) {
        setErrorMsg(
          `Per-schedule actual spend allocations must sum to New Spend (${formatCurrency(effectiveSpend)}).`
        );
        return;
      }
      for (const sched of selectedSchedules) {
        const share = parseMoneyOrZero(perScheduleSpend[sched.id] ?? "0");
        if (!Number.isFinite(share) || share < 0) {
          setErrorMsg(`Enter a valid non-negative actual spend for "${sched.title}".`);
          return;
        }
        // Only overwrite recurring estimate when that schedule's actual spend > 0
        // (preserving the estimated_amount > 0 constraint).
        if (share > 0) {
          updatedEstimates.push({
            charge_id: sched.id,
            estimated_amount: Number(share.toFixed(2)),
          });
        }
      }
    }

    setSubmitting(true);
    try {
      const result = await api.reconcileDebt(debt.id, {
        statement_balance: Number(parsedStatement.toFixed(2)),
        reconcile_date: entryDate,
        new_spend_amount: Number(effectiveSpend.toFixed(2)),
        interest_amount: Number(effectiveInterest.toFixed(2)),
        fee_amount: Number(effectiveFee.toFixed(2)),
        adjustment_amount: Number(effectiveAdjustment.toFixed(2)),
        payment_amount: Number(effectivePayment.toFixed(2)),
        note: note.trim() ? note.trim() : null,
        reconciled_charge_ids: selectedSchedules.map((s) => s.id),
        updated_charge_estimates: updatedEstimates,
      });
      onSuccess(result);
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
      <div className="max-h-[92vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        <div className="mb-5 flex items-start justify-between gap-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-sky-500/15 text-sky-600 dark:text-sky-400">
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
                {formatAccountLabel(debt)} · Record exact new spend &amp; interest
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

        {chargesLoadError && (
          <div className="mb-4 rounded-xl border border-amber-500/40 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/50 dark:text-amber-200">
            Scheduled estimated charges failed to load. Close this modal and reload the page before
            reconciling so due charge schedules stay synchronized.
          </div>
        )}

        {errorMsg && (
          <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
            {errorMsg}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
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
                max={MAX_MONETARY_AMOUNT}
                required
                value={statementBalance}
                onChange={(e) => handleStatementBalanceChange(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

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
          </div>

          {/* Exact New Spend + Interest Split (primary workflow when delta >= 0 or advanced expanded) */}
          {isValidStatement && (delta > 0 || showAdvancedFields) && (
            <div className="space-y-3 rounded-xl border border-amber-500/30 bg-amber-50/60 p-3.5 dark:bg-amber-950/25">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs font-semibold text-amber-950 dark:text-amber-200">
                  Actual Statement Breakdown
                </p>
                {estimatedAprInterest > 0 && delta > 0 && (
                  <button
                    type="button"
                    onClick={handleUseAprInterest}
                    className="inline-flex items-center gap-1 text-[11px] font-semibold text-amber-800 hover:underline dark:text-amber-300"
                  >
                    <Calculator className="h-3 w-3" />
                    Est. APR Interest ({formatCurrency(estimatedAprInterest)})
                  </button>
                )}
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="reconcile-new-spend"
                    className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300"
                  >
                    New Spend ($)
                  </label>
                  <input
                    id="reconcile-new-spend"
                    type="number"
                    step="0.01"
                    min="0"
                    value={newSpendInput}
                    onChange={(e) => setNewSpendInput(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-sm tabular-nums text-slate-900 outline-none focus:border-amber-500 focus:ring-2 focus:ring-amber-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label
                    htmlFor="reconcile-interest"
                    className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300"
                  >
                    Interest Added ($)
                  </label>
                  <input
                    id="reconcile-interest"
                    type="number"
                    step="0.01"
                    min="0"
                    value={interestInput}
                    onChange={(e) => setInterestInput(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-sm tabular-nums text-slate-900 outline-none focus:border-amber-500 focus:ring-2 focus:ring-amber-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>
              </div>

              <button
                type="button"
                onClick={() => setShowAdvancedFields((prev) => !prev)}
                className="inline-flex items-center gap-1 text-[11px] font-semibold text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-200"
              >
                {showAdvancedFields ? (
                  <ChevronUp className="h-3.5 w-3.5" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5" />
                )}
                {showAdvancedFields ? "Hide fee / adjustment fields" : "Add fee or adjustment"}
              </button>

              {showAdvancedFields && (
                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <label
                      htmlFor="reconcile-fee"
                      className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300"
                    >
                      Fee ($)
                    </label>
                    <input
                      id="reconcile-fee"
                      type="number"
                      step="0.01"
                      min="0"
                      value={feeInput}
                      onChange={(e) => setFeeInput(e.target.value)}
                      className="w-full rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-sm tabular-nums text-slate-900 outline-none focus:border-amber-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="reconcile-adjustment"
                      className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300"
                    >
                      Adjustment ($ ±)
                    </label>
                    <input
                      id="reconcile-adjustment"
                      type="number"
                      step="0.01"
                      value={adjustmentInput}
                      onChange={(e) => setAdjustmentInput(e.target.value)}
                      className="w-full rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-sm tabular-nums text-slate-900 outline-none focus:border-amber-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                    />
                  </div>
                </div>
              )}

              {Math.abs(unallocated) >= 0.001 && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-rose-400/40 bg-rose-50/80 px-2.5 py-1.5 text-[11px] text-rose-800 dark:bg-rose-950/50 dark:text-rose-200">
                  <span>
                    Remaining difference:{" "}
                    <strong className="tabular-nums">
                      {unallocated > 0 ? "+" : "−"}
                      {formatCurrency(Math.abs(unallocated))}
                    </strong>
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => handleFillRemainderAs("spend")}
                      className="font-semibold underline hover:no-underline"
                    >
                      Add to New Spend
                    </button>
                    <button
                      type="button"
                      onClick={() => handleFillRemainderAs("interest")}
                      className="font-semibold underline hover:no-underline"
                    >
                      Add to Interest
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Negative Statement Delta (Statement < Tracked Balance) */}
          {isSimpleNegativeMode && (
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
              <button
                type="button"
                onClick={() => {
                  setShowAdvancedFields(true);
                  setAdjustmentInput(delta.toFixed(2));
                }}
                className="text-[11px] font-medium text-emerald-800 hover:underline dark:text-emerald-300"
              >
                Or split into new spend, interest, and adjustment...
              </button>
            </div>
          )}

          {/* Active Scheduled Estimated Debt Charges Section */}
          {activeCharges.length > 0 && (
            <div className="space-y-2.5 rounded-xl border border-violet-500/30 bg-violet-50/50 p-3.5 dark:border-violet-500/25 dark:bg-violet-950/20">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-center gap-1.5">
                  <CalendarClock className="h-4 w-4 shrink-0 text-violet-600 dark:text-violet-400" />
                  <span className="text-xs font-semibold text-violet-950 dark:text-violet-200">
                    Scheduled Estimated Charges ({activeCharges.length})
                  </span>
                </div>
                <span className="text-[11px] text-violet-700 dark:text-violet-300">
                  {selectedSchedules.length} selected
                </span>
              </div>

              <p className="text-[11px] leading-relaxed text-violet-900/80 dark:text-violet-200/80">
                Select estimated charge schedule(s) covered by this statement. Selected schedules
                advance to their next cycle and{" "}
                <strong>automatically update their recurring estimate</strong> to match your actual
                new spend.
              </p>

              <ul className="space-y-2">
                {activeCharges.map((sched) => {
                  const checked = selectedChargeIds.includes(sched.id);
                  const isDue = sched.next_date <= entryDate;
                  return (
                    <li
                      key={sched.id}
                      className={`rounded-lg border p-2.5 text-xs transition ${
                        checked
                          ? "border-violet-400 bg-white dark:border-violet-500/60 dark:bg-slate-900"
                          : "border-slate-200/80 bg-white/60 dark:border-slate-800 dark:bg-slate-900/40"
                      }`}
                    >
                      <label className="flex cursor-pointer items-start justify-between gap-2">
                        <div className="flex items-start gap-2">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleScheduleSelection(sched.id)}
                            className="mt-0.5 h-4 w-4 rounded accent-violet-600"
                          />
                          <div>
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-semibold text-slate-900 dark:text-white">
                                {sched.title}
                              </span>
                              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                                {CASHFLOW_FREQUENCY_LABELS[sched.frequency]}
                              </span>
                              {isDue && (
                                <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800 dark:text-amber-300">
                                  Due {formatDate(sched.next_date)}
                                </span>
                              )}
                            </div>
                            <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                              Current estimate: {formatCurrency(sched.estimated_amount)} · Next{" "}
                              {formatDate(sched.next_date)}
                            </p>
                          </div>
                        </div>

                        {checked && selectedSchedules.length === 1 && effectiveSpend > 0 && (
                          <span className="shrink-0 rounded-md bg-violet-500/15 px-2 py-0.5 text-[11px] font-semibold tabular-nums text-violet-800 dark:text-violet-200">
                            → {formatCurrency(effectiveSpend)}
                          </span>
                        )}
                      </label>

                      {checked && selectedSchedules.length >= 2 && effectiveSpend > 0 && (
                        <div className="mt-2 flex items-center justify-between gap-2 border-t border-slate-100 pt-2 dark:border-slate-800">
                          <label
                            htmlFor={`reconcile-sched-spend-${sched.id}`}
                            className="text-[11px] font-medium text-slate-600 dark:text-slate-300"
                          >
                            Actual spend for this schedule ($)
                          </label>
                          <input
                            id={`reconcile-sched-spend-${sched.id}`}
                            type="number"
                            step="0.01"
                            min="0"
                            value={perScheduleSpend[sched.id] ?? "0.00"}
                            onChange={(e) =>
                              setPerScheduleSpend((prev) => ({
                                ...prev,
                                [sched.id]: e.target.value,
                              }))
                            }
                            className="w-28 rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-right text-xs font-semibold tabular-nums text-slate-900 outline-none focus:border-violet-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                          />
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>

              {selectedSchedules.length >= 2 && effectiveSpend > 0 && (
                <div
                  className={`flex items-center justify-between rounded-lg px-2.5 py-1.5 text-[11px] font-medium ${
                    hasPerScheduleMismatch
                      ? "bg-rose-50 text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
                      : "bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-200"
                  }`}
                >
                  <span>Allocated across {selectedSchedules.length} schedules:</span>
                  <span className="font-semibold tabular-nums">
                    {Number.isFinite(perScheduleSum) ? formatCurrency(perScheduleSum) : "Invalid"} /{" "}
                    {formatCurrency(effectiveSpend)}
                  </span>
                </div>
              )}

              {selectedSchedules.length > 0 && effectiveSpend === 0 && (
                <div className="flex items-start gap-1.5 rounded-lg bg-slate-100/90 px-2.5 py-2 text-[11px] text-slate-700 dark:bg-slate-800/80 dark:text-slate-300">
                  <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-500" />
                  <span>
                    Actual new spend is $0.00 — selected schedule(s) will advance to their next
                    cycle while keeping their existing recurring estimate intact.
                  </span>
                </div>
              )}
            </div>
          )}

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
              disabled={!canSubmit}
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
