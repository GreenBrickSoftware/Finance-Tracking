import { useMemo, useState, type FormEvent } from "react";
import { ArrowRight, Calculator, ChevronDown, ChevronRight, DollarSign, Landmark, X } from "lucide-react";
import { ApiError, api } from "../api/client";
import { useModalBehavior } from "../hooks/useModalBehavior";
import type {
  AssetAccountResponse,
  DebtAccountResponse,
  DebtPaymentResponse,
} from "../types/api";
import {
  ASSET_TYPE_LABELS,
  estimatePrincipalInterestSplit,
  formatAccountLabel,
  formatCurrency,
  formatPercent,
  toIsoDate,
} from "../utils/format";
import {
  MAX_MONETARY_AMOUNT,
  MAX_NOTE_LENGTH,
  isValidIsoDate,
  roundMoney,
  toCents,
} from "../utils/validation";

interface LogPaymentModalProps {
  debt: DebtAccountResponse;
  assets?: AssetAccountResponse[];
  defaultSourceAssetId?: number | null;
  onClose: () => void;
  onSuccess: (payment: DebtPaymentResponse) => void;
}

export function LogPaymentModal({
  debt,
  assets = [],
  defaultSourceAssetId = null,
  onClose,
  onSuccess,
}: LogPaymentModalProps) {
  const isMortgage = debt.category === "mortgage";
  const defaultAmount = debt.min_payment > 0 ? Math.min(debt.min_payment, debt.balance) : debt.balance;

  const { bankAccounts, otherSelectableAccounts, selectableAssets } = useMemo(() => {
    const checking = assets.filter((a) => a.account_type === "checking");
    const savings = assets.filter((a) => a.account_type === "savings");
    const bank = [...checking, ...savings];
    const bankIds = new Set(bank.map((a) => a.id));
    const other = assets.filter(
      (a) =>
        !bankIds.has(a.id) &&
        (a.account_type === "investment" ||
          a.account_type === "annuity" ||
          (defaultSourceAssetId != null && a.id === defaultSourceAssetId))
    );
    return {
      bankAccounts: bank,
      otherSelectableAccounts: other,
      selectableAssets: [...bank, ...other],
    };
  }, [assets, defaultSourceAssetId]);

  const initialSourceAssetId = useMemo(() => {
    if (
      defaultSourceAssetId != null &&
      selectableAssets.some((a) => a.id === defaultSourceAssetId)
    ) {
      return String(defaultSourceAssetId);
    }
    return "";
  }, [defaultSourceAssetId, selectableAssets]);

  const [amount, setAmount] = useState<string>(defaultAmount > 0 ? defaultAmount.toFixed(2) : "");
  const [breakdownOpen, setBreakdownOpen] = useState<boolean>(isMortgage);
  const [principalAmount, setPrincipalAmount] = useState<string>("");
  const [interestAmount, setInterestAmount] = useState<string>("");
  const [escrowAmount, setEscrowAmount] = useState<string>("");
  const [sourceAssetId, setSourceAssetId] = useState<string>(initialSourceAssetId);
  const [paymentDate, setPaymentDate] = useState<string>(toIsoDate());
  const [note, setNote] = useState<string>("");
  const [submitting, setSubmitting] = useState(false);

  useModalBehavior(true, onClose, submitting);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const parseNonNeg = (raw: string): number => {
    if (!raw.trim()) return 0;
    const val = Number.parseFloat(raw);
    return Number.isFinite(val) ? val : Number.NaN;
  };

  const parsedPrincipal = parseNonNeg(principalAmount);
  const parsedInterest = parseNonNeg(interestAmount);
  const parsedEscrow = isMortgage ? parseNonNeg(escrowAmount) : 0;
  const hasAnyBreakdownInput = isMortgage
    ? principalAmount.trim() !== "" ||
      interestAmount.trim() !== "" ||
      escrowAmount.trim() !== ""
    : principalAmount.trim() !== "" || interestAmount.trim() !== "";

  const breakdownSum =
    Number.isFinite(parsedPrincipal) &&
    Number.isFinite(parsedInterest) &&
    Number.isFinite(parsedEscrow)
      ? parsedPrincipal + parsedInterest + parsedEscrow
      : Number.NaN;

  const breakdownSumCents =
    Number.isFinite(parsedPrincipal) &&
    Number.isFinite(parsedInterest) &&
    Number.isFinite(parsedEscrow) &&
    Math.abs(parsedPrincipal) <= MAX_MONETARY_AMOUNT &&
    Math.abs(parsedInterest) <= MAX_MONETARY_AMOUNT &&
    Math.abs(parsedEscrow) <= MAX_MONETARY_AMOUNT
      ? toCents(parsedPrincipal) + toCents(parsedInterest) + toCents(parsedEscrow)
      : Number.NaN;
  const roundedBreakdownSum = Number.isFinite(breakdownSumCents)
    ? breakdownSumCents / 100
    : breakdownSum;

  const parsedAmount = isMortgage ? roundedBreakdownSum : Number.parseFloat(amount);
  const roundedAmountDisplay =
    Number.isFinite(parsedAmount) && Math.abs(parsedAmount) <= MAX_MONETARY_AMOUNT
      ? toCents(parsedAmount) / 100
      : parsedAmount;
  const breakdownMismatch =
    !isMortgage &&
    hasAnyBreakdownInput &&
    Number.isFinite(breakdownSumCents) &&
    Number.isFinite(parsedAmount) &&
    Math.abs(parsedAmount) <= MAX_MONETARY_AMOUNT &&
    breakdownSumCents !== toCents(parsedAmount);

  const validPrincipalReduction =
    isMortgage || hasAnyBreakdownInput
      ? Number.isFinite(parsedPrincipal) && parsedPrincipal > 0
        ? parsedPrincipal
        : 0
      : Number.isFinite(parsedAmount) && parsedAmount > 0
        ? parsedAmount
        : 0;
  const projectedBalance = Math.max(0, debt.balance - validPrincipalReduction);

  const validCashPayment = Number.isFinite(parsedAmount) && parsedAmount > 0 ? parsedAmount : 0;
  const selectedSourceAssetIdNum = sourceAssetId ? Number.parseInt(sourceAssetId, 10) : null;
  const selectedSourceAsset =
    selectedSourceAssetIdNum != null && Number.isInteger(selectedSourceAssetIdNum)
      ? selectableAssets.find((a) => a.id === selectedSourceAssetIdNum) ?? null
      : null;
  const projectedBankBalance =
    selectedSourceAsset != null ? selectedSourceAsset.balance - validCashPayment : null;
  const isPreselectedFromSchedule =
    defaultSourceAssetId != null &&
    selectedSourceAsset != null &&
    selectedSourceAsset.id === defaultSourceAssetId;

  const canEstimateFromApr = debt.balance > 0 && debt.apr >= 0;

  function handleEstimateFromApr() {
    setErrorMsg(null);
    if (isMortgage) {
      const escrow = Number.isFinite(parsedEscrow) && parsedEscrow >= 0 ? parsedEscrow : 0;
      const targetTotal =
        Number.isFinite(breakdownSum) && breakdownSum > 0
          ? breakdownSum
          : debt.min_payment > 0
            ? debt.min_payment
            : debt.balance;
      const { principal, interest } = estimatePrincipalInterestSplit(
        debt.balance,
        debt.apr,
        targetTotal,
        escrow
      );
      setPrincipalAmount(principal.toFixed(2));
      setInterestAmount(interest.toFixed(2));
      if (!escrowAmount.trim()) {
        setEscrowAmount("0.00");
      }
      return;
    }

    const totalForSplit =
      Number.isFinite(parsedAmount) && parsedAmount > 0
        ? parsedAmount
        : defaultAmount > 0
          ? defaultAmount
          : debt.balance;
    if (totalForSplit <= 0) {
      setErrorMsg("Enter a payment amount first to estimate the Principal / Interest split.");
      return;
    }
    if (!amount.trim()) {
      setAmount(totalForSplit.toFixed(2));
    }
    const { principal, interest } = estimatePrincipalInterestSplit(
      debt.balance,
      debt.apr,
      totalForSplit
    );
    setBreakdownOpen(true);
    setPrincipalAmount(principal.toFixed(2));
    setInterestAmount(interest.toFixed(2));
  }

  function clearBreakdown() {
    setPrincipalAmount("");
    setInterestAmount("");
    setEscrowAmount("");
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);

    if (!isValidIsoDate(paymentDate)) {
      setErrorMsg("Please select a valid payment date.");
      return;
    }

    const cleanedNote = note.trim();
    if (cleanedNote.length > MAX_NOTE_LENGTH) {
      setErrorMsg(`Note must be ${MAX_NOTE_LENGTH} characters or fewer.`);
      return;
    }

    let finalAmount: number;
    let breakdownFields: {
      principal_amount?: number;
      interest_amount?: number;
      escrow_amount?: number;
    } = {};

    if (isMortgage) {
      if (
        !hasAnyBreakdownInput ||
        !Number.isFinite(parsedPrincipal) ||
        !Number.isFinite(parsedInterest) ||
        !Number.isFinite(parsedEscrow) ||
        parsedPrincipal < 0 ||
        parsedInterest < 0 ||
        parsedEscrow < 0 ||
        parsedPrincipal > MAX_MONETARY_AMOUNT ||
        parsedInterest > MAX_MONETARY_AMOUNT ||
        parsedEscrow > MAX_MONETARY_AMOUNT
      ) {
        setErrorMsg(
          "Enter valid Principal, Interest, and Escrow amounts between $0.00 and $999,999,999.99."
        );
        return;
      }
      const pRounded = roundMoney(parsedPrincipal);
      const iRounded = roundMoney(parsedInterest);
      const eRounded = roundMoney(parsedEscrow);
      const totalCents = toCents(pRounded) + toCents(iRounded) + toCents(eRounded);
      const totalRounded = totalCents / 100;
      if (totalRounded <= 0) {
        setErrorMsg(
          "Total mortgage payment (Principal + Interest + Escrow) must be at least $0.01."
        );
        return;
      }
      if (totalRounded > MAX_MONETARY_AMOUNT) {
        setErrorMsg("Total mortgage payment cannot exceed $999,999,999.99.");
        return;
      }
      finalAmount = totalRounded;
      breakdownFields = {
        principal_amount: pRounded,
        interest_amount: iRounded,
        escrow_amount: eRounded,
      };
    } else {
      if (
        !Number.isFinite(parsedAmount) ||
        parsedAmount <= 0 ||
        parsedAmount > MAX_MONETARY_AMOUNT
      ) {
        setErrorMsg("Payment amount must be between $0.01 and $999,999,999.99.");
        return;
      }
      const roundedAmount = roundMoney(parsedAmount);
      if (roundedAmount < 0.01 || roundedAmount > MAX_MONETARY_AMOUNT) {
        setErrorMsg("Payment amount must be between $0.01 and $999,999,999.99.");
        return;
      }
      finalAmount = roundedAmount;

      if (hasAnyBreakdownInput) {
        if (
          !Number.isFinite(parsedPrincipal) ||
          !Number.isFinite(parsedInterest) ||
          parsedPrincipal < 0 ||
          parsedInterest < 0 ||
          parsedPrincipal > MAX_MONETARY_AMOUNT ||
          parsedInterest > MAX_MONETARY_AMOUNT
        ) {
          setErrorMsg(
            "Principal and Interest must be valid amounts between $0.00 and $999,999,999.99."
          );
          return;
        }
        const pRounded = roundMoney(parsedPrincipal);
        const iRounded = roundMoney(parsedInterest);
        const sumCents = toCents(pRounded) + toCents(iRounded);
        const amountCents = toCents(roundedAmount);
        if (sumCents !== amountCents) {
          setErrorMsg(
            `Principal + Interest (${formatCurrency(sumCents / 100)}) must equal Total Payment (${formatCurrency(roundedAmount)}).`
          );
          return;
        }
        breakdownFields = {
          principal_amount: pRounded,
          interest_amount: iRounded,
        };
      }
    }

    setSubmitting(true);
    try {
      const payment = await api.createDebtPayment(debt.id, {
        entry_type: "payment",
        amount: finalAmount,
        ...breakdownFields,
        payment_date: paymentDate,
        note: cleanedNote ? cleanedNote : null,
        source_asset_id: selectedSourceAsset ? selectedSourceAsset.id : null,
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
      <div className="max-h-[90vh] w-full max-w-md overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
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
                {isMortgage ? "Log Mortgage Payment" : "Log Debt Payment"}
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
            <p className="text-slate-500 dark:text-slate-400">Balance After Payment</p>
            <p className="mt-0.5 text-sm font-semibold tabular-nums text-emerald-600 dark:text-emerald-400">
              {formatCurrency(projectedBalance)}
            </p>
            {(isMortgage || hasAnyBreakdownInput) && Number.isFinite(parsedPrincipal) && (
              <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                −{formatCurrency(validPrincipalReduction)} principal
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
          {isMortgage ? (
            <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50/80 p-3.5 dark:border-slate-800 dark:bg-slate-950/50">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
                  Mortgage Payment Breakdown
                </span>
                <div className="flex items-center gap-2.5">
                  {canEstimateFromApr && (
                    <button
                      type="button"
                      onClick={handleEstimateFromApr}
                      className="inline-flex items-center gap-1 text-xs font-medium text-emerald-600 hover:underline dark:text-emerald-400"
                    >
                      <Calculator className="h-3 w-3" />
                      Estimate from APR
                    </button>
                  )}
                  {debt.balance > 0 && (
                    <button
                      type="button"
                      onClick={() => {
                        setPrincipalAmount(debt.balance.toFixed(2));
                        setInterestAmount("0.00");
                        setEscrowAmount("0.00");
                      }}
                      className="text-xs font-medium text-sky-600 hover:underline dark:text-sky-400"
                    >
                      Pay Full Principal
                    </button>
                  )}
                </div>
              </div>

              <div className="grid gap-3 sm:grid-cols-3">
                <div>
                  <label
                    htmlFor="payment-principal"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Principal ($)
                  </label>
                  <input
                    id="payment-principal"
                    type="number"
                    step="0.01"
                    min="0"
                    max={MAX_MONETARY_AMOUNT}
                    placeholder="0.00"
                    value={principalAmount}
                    onChange={(e) => setPrincipalAmount(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>
                <div>
                  <label
                    htmlFor="payment-interest"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Interest ($)
                  </label>
                  <input
                    id="payment-interest"
                    type="number"
                    step="0.01"
                    min="0"
                    max={MAX_MONETARY_AMOUNT}
                    placeholder="0.00"
                    value={interestAmount}
                    onChange={(e) => setInterestAmount(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>
                <div>
                  <label
                    htmlFor="payment-escrow"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Escrow ($)
                  </label>
                  <input
                    id="payment-escrow"
                    type="number"
                    step="0.01"
                    min="0"
                    max={MAX_MONETARY_AMOUNT}
                    placeholder="0.00"
                    value={escrowAmount}
                    onChange={(e) => setEscrowAmount(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>
              </div>

              <div className="flex items-center justify-between border-t border-slate-200 pt-2.5 text-sm dark:border-slate-800">
                <span className="font-medium text-slate-600 dark:text-slate-300">
                  Total Payment (P + I + E)
                </span>
                <span className="font-bold tabular-nums text-slate-900 dark:text-white">
                  {formatCurrency(Number.isFinite(roundedBreakdownSum) ? roundedBreakdownSum : 0)}
                </span>
              </div>

              <p className="text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">
                Only <span className="font-semibold text-emerald-700 dark:text-emerald-400">Principal</span> reduces your mortgage balance. Interest and Escrow are tracked in your payment history.
              </p>
            </div>
          ) : (
            <>
              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label
                    htmlFor="payment-amount"
                    className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Total Payment ($)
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
                  max={MAX_MONETARY_AMOUNT}
                  required
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>

              {/* Optional Collapsible Principal / Interest Split */}
              <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3 dark:border-slate-800 dark:bg-slate-950/50">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => setBreakdownOpen((prev) => !prev)}
                    className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white"
                  >
                    {breakdownOpen ? (
                      <ChevronDown className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5" />
                    )}
                    Principal / Interest Split (Optional)
                    {hasAnyBreakdownInput && (
                      <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold normal-case text-emerald-700 dark:text-emerald-300">
                        Active
                      </span>
                    )}
                  </button>

                  <div className="flex items-center gap-2">
                    {canEstimateFromApr && (
                      <button
                        type="button"
                        onClick={handleEstimateFromApr}
                        className="inline-flex items-center gap-1 rounded-lg bg-emerald-500/10 px-2 py-1 text-[11px] font-semibold text-emerald-700 transition hover:bg-emerald-500/20 dark:text-emerald-300"
                      >
                        <Calculator className="h-3 w-3" />
                        Estimate from APR
                      </button>
                    )}
                    {hasAnyBreakdownInput && (
                      <button
                        type="button"
                        onClick={clearBreakdown}
                        className="text-xs font-medium text-slate-500 hover:underline dark:text-slate-400"
                      >
                        Clear
                      </button>
                    )}
                  </div>
                </div>

                {breakdownOpen && (
                  <div className="mt-3 space-y-2.5 border-t border-slate-200 pt-3 dark:border-slate-800">
                    <div className="grid gap-3 sm:grid-cols-2">
                      <div>
                        <label
                          htmlFor="payment-principal"
                          className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                        >
                          Principal ($)
                        </label>
                        <input
                          id="payment-principal"
                          type="number"
                          step="0.01"
                          min="0"
                          max={MAX_MONETARY_AMOUNT}
                          placeholder="0.00"
                          value={principalAmount}
                          onChange={(e) => setPrincipalAmount(e.target.value)}
                          className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                        />
                      </div>
                      <div>
                        <label
                          htmlFor="payment-interest"
                          className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                        >
                          Interest ($)
                        </label>
                        <input
                          id="payment-interest"
                          type="number"
                          step="0.01"
                          min="0"
                          max={MAX_MONETARY_AMOUNT}
                          placeholder="0.00"
                          value={interestAmount}
                          onChange={(e) => setInterestAmount(e.target.value)}
                          className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                        />
                      </div>
                    </div>

                    {breakdownMismatch && (
                      <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/40 bg-amber-50 px-2.5 py-1.5 text-xs text-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
                        <span>
                          P + I ({formatCurrency(roundedBreakdownSum)}) ≠ Total (
                          {formatCurrency(roundedAmountDisplay)}).
                        </span>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => setAmount(roundedBreakdownSum.toFixed(2))}
                            className="font-semibold underline"
                          >
                            Sync Total
                          </button>
                          {Number.isFinite(parsedInterest) &&
                            toCents(parsedAmount) >= toCents(parsedInterest) && (
                              <button
                                type="button"
                                onClick={() =>
                                  setPrincipalAmount(
                                    (
                                      Math.max(
                                        0,
                                        toCents(parsedAmount) - toCents(parsedInterest)
                                      ) / 100
                                    ).toFixed(2)
                                  )
                                }
                                className="font-semibold underline"
                              >
                                Adjust Principal
                              </button>
                            )}
                        </div>
                      </div>
                    )}

                    <p className="text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">
                      Only <span className="font-semibold text-emerald-700 dark:text-emerald-400">Principal</span> reduces your balance. Leave blank to apply the full payment to principal.
                    </p>
                  </div>
                )}
              </div>
            </>
          )}

          <div>
            <div className="mb-1 flex items-center justify-between gap-2">
              <label
                htmlFor="payment-source-asset"
                className="block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Payment Source (Bank Account)
              </label>
              {isPreselectedFromSchedule && (
                <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700 dark:text-emerald-300">
                  From linked schedule
                </span>
              )}
            </div>
            <select
              id="payment-source-asset"
              value={sourceAssetId}
              onChange={(e) => setSourceAssetId(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            >
              <option value="">None (do not deduct from a bank account)</option>
              {bankAccounts.length > 0 && otherSelectableAccounts.length > 0 ? (
                <>
                  <optgroup label="Bank Accounts">
                    {bankAccounts.map((acc) => (
                      <option key={acc.id} value={acc.id}>
                        {formatAccountLabel(acc)} ({ASSET_TYPE_LABELS[acc.account_type]} ·{" "}
                        {formatCurrency(acc.balance)})
                      </option>
                    ))}
                  </optgroup>
                  <optgroup label="Other Accounts">
                    {otherSelectableAccounts.map((acc) => (
                      <option key={acc.id} value={acc.id}>
                        {formatAccountLabel(acc)} ({ASSET_TYPE_LABELS[acc.account_type]} ·{" "}
                        {formatCurrency(acc.balance)})
                      </option>
                    ))}
                  </optgroup>
                </>
              ) : (
                selectableAssets.map((acc) => (
                  <option key={acc.id} value={acc.id}>
                    {formatAccountLabel(acc)} ({ASSET_TYPE_LABELS[acc.account_type]} ·{" "}
                    {formatCurrency(acc.balance)})
                  </option>
                ))
              )}
            </select>

            {selectedSourceAsset && projectedBankBalance !== null ? (
              <div className="mt-2 rounded-xl border border-sky-500/25 bg-sky-50/70 px-3 py-2 text-xs dark:border-sky-500/30 dark:bg-sky-950/30">
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <span className="inline-flex items-center gap-1.5 font-medium text-sky-900 dark:text-sky-200">
                    <Landmark className="h-3.5 w-3.5 text-sky-600 dark:text-sky-400" />
                    {formatAccountLabel(selectedSourceAsset)}
                  </span>
                  <span className="inline-flex items-center gap-1 tabular-nums">
                    <span className="text-slate-500 dark:text-slate-400">
                      {formatCurrency(selectedSourceAsset.balance)}
                    </span>
                    <ArrowRight className="h-3 w-3 text-slate-400" />
                    <span
                      className={`font-semibold ${
                        projectedBankBalance < 0
                          ? "text-rose-600 dark:text-rose-400"
                          : "text-slate-900 dark:text-white"
                      }`}
                    >
                      {formatCurrency(projectedBankBalance)}
                    </span>
                  </span>
                </div>
                <p className="mt-1 text-[11px] text-slate-600 dark:text-slate-400">
                  Debits this account by the full payment and records a one-time entry in its Bank
                  Register.
                </p>
              </div>
            ) : selectableAssets.length === 0 ? (
              <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                No bank accounts available yet. Add a checking or savings account on the Banking
                page to deduct payments automatically.
              </p>
            ) : null}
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
