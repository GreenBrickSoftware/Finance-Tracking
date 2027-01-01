import { useMemo, useState, type FormEvent } from "react";
import {
  ArrowDownLeft,
  ArrowLeftRight,
  ArrowRight,
  ArrowUpRight,
  Calculator,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { useModalBehavior } from "../hooks/useModalBehavior";
import type {
  AssetAccountResponse,
  CashflowExecuteRequest,
  CashflowExecuteResponse,
  CashflowType,
  DebtAccountResponse,
} from "../types/api";
import {
  ASSET_TYPE_LABELS,
  CASHFLOW_TYPE_LABELS,
  DEBT_CATEGORY_LABELS,
  estimatePrincipalInterestSplit,
  formatAccountLabel,
  formatCurrency,
  formatShortDate,
  toIsoDate,
} from "../utils/format";
import {
  MAX_MONETARY_AMOUNT,
  MAX_TITLE_LENGTH,
  isValidIsoDate,
  roundMoney,
  toCents,
} from "../utils/validation";

export interface PostTransactionCandidate {
  id: number;
  title: string;
  flow_type: CashflowType;
  amount: number;
  next_date: string;
  asset_account_id: number;
  to_asset_account_id: number | null;
  linked_debt_id: number | null;
}

interface PostTransactionModalProps {
  cashflow: PostTransactionCandidate;
  assets: AssetAccountResponse[];
  debts: DebtAccountResponse[];
  onClose: () => void;
  onSuccess: (result: CashflowExecuteResponse) => void;
}

function parseDestinationKey(
  key: string
): { to_asset_account_id: number | null; linked_debt_id: number | null } {
  if (key.startsWith("asset:")) {
    const id = Number.parseInt(key.slice(6), 10);
    return { to_asset_account_id: Number.isInteger(id) ? id : null, linked_debt_id: null };
  }
  if (key.startsWith("debt:")) {
    const id = Number.parseInt(key.slice(5), 10);
    return { to_asset_account_id: null, linked_debt_id: Number.isInteger(id) ? id : null };
  }
  return { to_asset_account_id: null, linked_debt_id: null };
}

export function PostTransactionModal({
  cashflow,
  assets,
  debts,
  onClose,
  onSuccess,
}: PostTransactionModalProps) {
  const isTransfer = cashflow.flow_type === "transfer";
  const isDeposit = cashflow.flow_type === "deposit";
  const scheduledDateIso =
    typeof cashflow.next_date === "string" ? cashflow.next_date.trim().slice(0, 10) : "";
  const hasValidScheduledDate = isValidIsoDate(scheduledDateIso);
  const todayIso = toIsoDate();
  const defaultPostedDate = hasValidScheduledDate ? scheduledDateIso : todayIso;

  const initialDestKey =
    cashflow.to_asset_account_id != null
      ? `asset:${cashflow.to_asset_account_id}`
      : cashflow.linked_debt_id != null
        ? `debt:${cashflow.linked_debt_id}`
        : "";

  const [title, setTitle] = useState(cashflow.title);
  const [amount, setAmount] = useState(cashflow.amount.toFixed(2));
  const [postedDate, setPostedDate] = useState(defaultPostedDate);
  const [assetAccountId, setAssetAccountId] = useState(String(cashflow.asset_account_id));
  const [destinationKey, setDestinationKey] = useState(isTransfer ? initialDestKey : "");
  const [debitLinkedDebtId, setDebitLinkedDebtId] = useState(
    !isTransfer && cashflow.linked_debt_id != null ? String(cashflow.linked_debt_id) : ""
  );
  const [principalAmount, setPrincipalAmount] = useState("");
  const [interestAmount, setInterestAmount] = useState("");
  const [escrowAmount, setEscrowAmount] = useState("");
  const [breakdownOpen, setBreakdownOpen] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  useModalBehavior(true, onClose, submitting);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const assetsById = useMemo(() => new Map(assets.map((a) => [a.id, a])), [assets]);
  const debtsById = useMemo(() => new Map(debts.map((d) => [d.id, d])), [debts]);

  const parsedAmount = Number.parseFloat(amount);
  const validAmount = Number.isFinite(parsedAmount) && parsedAmount > 0 ? parsedAmount : 0;
  const sourceAssetIdNum = Number.parseInt(assetAccountId, 10);
  const sourceAsset = Number.isInteger(sourceAssetIdNum)
    ? assetsById.get(sourceAssetIdNum)
    : undefined;

  const destinationAssets = useMemo(
    () => assets.filter((a) => a.id !== sourceAssetIdNum),
    [assets, sourceAssetIdNum]
  );

  const selectableDebts = useMemo(() => {
    const list = debts.filter((d) => d.is_active);
    if (
      cashflow.linked_debt_id != null &&
      !list.some((d) => d.id === cashflow.linked_debt_id)
    ) {
      const existing = debtsById.get(cashflow.linked_debt_id);
      if (existing) list.push(existing);
    }
    return list;
  }, [debts, debtsById, cashflow.linked_debt_id]);

  const parsedTransferDest = isTransfer
    ? parseDestinationKey(destinationKey)
    : {
        to_asset_account_id: null,
        linked_debt_id:
          !isDeposit && debitLinkedDebtId ? Number.parseInt(debitLinkedDebtId, 10) : null,
      };

  const destAsset =
    parsedTransferDest.to_asset_account_id != null
      ? assetsById.get(parsedTransferDest.to_asset_account_id)
      : undefined;
  const destDebt =
    parsedTransferDest.linked_debt_id != null
      ? debtsById.get(parsedTransferDest.linked_debt_id)
      : undefined;
  const isDebtPayment = destDebt != null && !isDeposit;
  const isMortgagePayment = destDebt?.category === "mortgage";

  const parseBreakdownField = (raw: string): number => {
    if (!raw.trim()) return 0;
    const val = Number.parseFloat(raw);
    return Number.isFinite(val) ? val : Number.NaN;
  };

  const hasBreakdownInput =
    isDebtPayment &&
    (principalAmount.trim() !== "" ||
      interestAmount.trim() !== "" ||
      (isMortgagePayment && escrowAmount.trim() !== ""));
  const parsedPrincipal = parseBreakdownField(principalAmount);
  const parsedInterest = parseBreakdownField(interestAmount);
  const parsedEscrow = isMortgagePayment ? parseBreakdownField(escrowAmount) : 0;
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
  const roundedAmountDisplay =
    Number.isFinite(parsedAmount) && Math.abs(parsedAmount) <= MAX_MONETARY_AMOUNT
      ? toCents(parsedAmount) / 100
      : parsedAmount;
  const breakdownMismatch =
    hasBreakdownInput &&
    Number.isFinite(breakdownSumCents) &&
    Number.isFinite(parsedAmount) &&
    Math.abs(parsedAmount) <= MAX_MONETARY_AMOUNT &&
    breakdownSumCents !== toCents(parsedAmount);

  function updateBreakdownField(
    field: "principal" | "interest" | "escrow",
    nextVal: string
  ) {
    const nextP = field === "principal" ? nextVal : principalAmount;
    const nextI = field === "interest" ? nextVal : interestAmount;
    const nextE = field === "escrow" ? nextVal : escrowAmount;
    if (field === "principal") setPrincipalAmount(nextVal);
    else if (field === "interest") setInterestAmount(nextVal);
    else setEscrowAmount(nextVal);

    if (isMortgagePayment && (nextP.trim() !== "" || nextI.trim() !== "" || nextE.trim() !== "")) {
      const p = parseBreakdownField(nextP);
      const i = parseBreakdownField(nextI);
      const e = parseBreakdownField(nextE);
      if (
        Number.isFinite(p) &&
        Number.isFinite(i) &&
        Number.isFinite(e) &&
        p >= 0 &&
        i >= 0 &&
        e >= 0 &&
        p <= MAX_MONETARY_AMOUNT &&
        i <= MAX_MONETARY_AMOUNT &&
        e <= MAX_MONETARY_AMOUNT
      ) {
        setAmount(((toCents(p) + toCents(i) + toCents(e)) / 100).toFixed(2));
      }
    }
  }

  function handleEstimateFromApr() {
    if (!destDebt) return;
    setErrorMsg(null);
    const totalForSplit = validAmount > 0 ? validAmount : destDebt.min_payment;
    if (totalForSplit <= 0) {
      setErrorMsg("Enter a payment amount first to estimate Principal / Interest.");
      return;
    }
    const escrow =
      isMortgagePayment && Number.isFinite(parsedEscrow) && parsedEscrow >= 0 ? parsedEscrow : 0;
    const { principal, interest } = estimatePrincipalInterestSplit(
      destDebt.balance,
      destDebt.apr,
      totalForSplit,
      escrow
    );
    setBreakdownOpen(true);
    setPrincipalAmount(principal.toFixed(2));
    setInterestAmount(interest.toFixed(2));
    if (isMortgagePayment && !escrowAmount.trim()) {
      setEscrowAmount("0.00");
    }
  }

  const projectedSourceBalance =
    sourceAsset != null
      ? isDeposit
        ? sourceAsset.balance + validAmount
        : sourceAsset.balance - validAmount
      : null;
  const projectedDestAssetBalance =
    destAsset != null ? destAsset.balance + validAmount : null;
  const effectiveDebtReduction = hasBreakdownInput
    ? Number.isFinite(parsedPrincipal) && parsedPrincipal > 0
      ? parsedPrincipal
      : 0
    : validAmount;
  const projectedDebtBalance =
    destDebt != null ? Math.max(0, destDebt.balance - effectiveDebtReduction) : null;

  function handleSourceAccountChange(nextIdStr: string) {
    setAssetAccountId(nextIdStr);
    if (isTransfer && destinationKey === `asset:${nextIdStr}`) {
      setDestinationKey("");
    }
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);

    const cleanedTitle = title.trim();
    if (!cleanedTitle) {
      setErrorMsg("Title cannot be blank.");
      return;
    }
    if (cleanedTitle.length > MAX_TITLE_LENGTH) {
      setErrorMsg(`Title must be ${MAX_TITLE_LENGTH} characters or fewer.`);
      return;
    }
    if (!isValidIsoDate(postedDate)) {
      setErrorMsg("Please select a valid posted date.");
      return;
    }
    if (!Number.isFinite(parsedAmount) || parsedAmount <= 0 || parsedAmount > MAX_MONETARY_AMOUNT) {
      setErrorMsg("Amount must be between $0.01 and $999,999,999.99.");
      return;
    }
    const roundedAmount = roundMoney(parsedAmount);
    if (roundedAmount < 0.01 || roundedAmount > MAX_MONETARY_AMOUNT) {
      setErrorMsg("Amount must be between $0.01 and $999,999,999.99.");
      return;
    }
    if (!Number.isInteger(sourceAssetIdNum)) {
      setErrorMsg("Please select an account.");
      return;
    }

    let breakdownFields: Pick<
      CashflowExecuteRequest,
      "principal_amount" | "interest_amount" | "escrow_amount"
    > = {};

    if (hasBreakdownInput) {
      if (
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
          "Principal, Interest, and Escrow must be valid amounts between $0.00 and $999,999,999.99."
        );
        return;
      }
      const roundedPrincipal = roundMoney(parsedPrincipal);
      const roundedInterest = roundMoney(parsedInterest);
      const roundedEscrow = isMortgagePayment ? roundMoney(parsedEscrow) : 0;
      const sumCents =
        toCents(roundedPrincipal) + toCents(roundedInterest) + toCents(roundedEscrow);
      const roundedBreakdownSum = sumCents / 100;
      if (sumCents !== toCents(roundedAmount)) {
        setErrorMsg(
          isMortgagePayment
            ? `Principal + Interest + Escrow (${formatCurrency(roundedBreakdownSum)}) must equal Total Payment (${formatCurrency(roundedAmount)}).`
            : `Principal + Interest (${formatCurrency(roundedBreakdownSum)}) must equal Total Payment (${formatCurrency(roundedAmount)}).`
        );
        return;
      }
      breakdownFields = isMortgagePayment
        ? {
            principal_amount: roundedPrincipal,
            interest_amount: roundedInterest,
            escrow_amount: roundedEscrow,
          }
        : {
            principal_amount: roundedPrincipal,
            interest_amount: roundedInterest,
          };
    }

    let payload: CashflowExecuteRequest;

    if (isTransfer) {
      const { to_asset_account_id, linked_debt_id } = parseDestinationKey(destinationKey);
      if (to_asset_account_id == null && linked_debt_id == null) {
        setErrorMsg("Please choose a destination account or debt for this transfer.");
        return;
      }
      if (to_asset_account_id === sourceAssetIdNum) {
        setErrorMsg("Destination account must differ from source account.");
        return;
      }
      payload = {
        title: cleanedTitle,
        amount: roundedAmount,
        ...breakdownFields,
        posted_date: postedDate,
        asset_account_id: sourceAssetIdNum,
        to_asset_account_id,
        linked_debt_id,
      };
    } else {
      const linkedDebtId =
        !isDeposit && debitLinkedDebtId ? Number.parseInt(debitLinkedDebtId, 10) : null;
      payload = {
        title: cleanedTitle,
        amount: roundedAmount,
        ...breakdownFields,
        posted_date: postedDate,
        asset_account_id: sourceAssetIdNum,
        to_asset_account_id: null,
        linked_debt_id: Number.isInteger(linkedDebtId) ? linkedDebtId : null,
      };
    }

    setSubmitting(true);
    try {
      const result = await api.executeCashflow(cashflow.id, payload);
      onSuccess(result);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to post transaction.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="post-tx-modal-title"
    >
      <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        {/* Header */}
        <div className="mb-4 flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div
              className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${
                isTransfer
                  ? "bg-sky-500/15 text-sky-600 dark:text-sky-400"
                  : isDeposit
                    ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                    : "bg-rose-500/15 text-rose-600 dark:text-rose-400"
              }`}
            >
              {isTransfer ? (
                <ArrowLeftRight className="h-5 w-5" />
              ) : isDeposit ? (
                <ArrowDownLeft className="h-5 w-5" />
              ) : (
                <ArrowUpRight className="h-5 w-5" />
              )}
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h2
                  id="post-tx-modal-title"
                  className="text-lg font-semibold text-slate-900 dark:text-white"
                >
                  Confirm &amp; Post Transaction
                </h2>
                <span
                  className={`rounded-md px-2 py-0.5 text-[11px] font-semibold ${
                    isTransfer
                      ? "bg-sky-500/15 text-sky-700 dark:text-sky-300"
                      : isDeposit
                        ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                        : "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                  }`}
                >
                  {CASHFLOW_TYPE_LABELS[cashflow.flow_type]}
                </span>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Review or edit details before posting to ledger and advancing the schedule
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

        {/* Live Balance Impact Preview */}
        {sourceAsset && projectedSourceBalance !== null && (
          <div className="mb-4 space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-xs dark:border-slate-800 dark:bg-slate-950/60">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-slate-600 dark:text-slate-300">
                {formatAccountLabel(sourceAsset)}
              </span>
              <span className="inline-flex items-center gap-1.5 font-semibold tabular-nums text-slate-900 dark:text-white">
                <span className="text-slate-500 dark:text-slate-400">
                  {formatCurrency(sourceAsset.balance)}
                </span>
                <ArrowRight className="h-3 w-3 text-slate-400" />
                <span
                  className={
                    projectedSourceBalance < 0
                      ? "text-rose-600 dark:text-rose-400"
                      : isDeposit
                        ? "text-emerald-600 dark:text-emerald-400"
                        : "text-slate-900 dark:text-white"
                  }
                >
                  {formatCurrency(projectedSourceBalance)}
                </span>
              </span>
            </div>

            {destAsset && projectedDestAssetBalance !== null && (
              <div className="flex items-center justify-between gap-2 border-t border-slate-200 pt-2 dark:border-slate-800">
                <span className="font-medium text-slate-600 dark:text-slate-300">
                  {formatAccountLabel(destAsset)}
                </span>
                <span className="inline-flex items-center gap-1.5 font-semibold tabular-nums">
                  <span className="text-slate-500 dark:text-slate-400">
                    {formatCurrency(destAsset.balance)}
                  </span>
                  <ArrowRight className="h-3 w-3 text-slate-400" />
                  <span className="text-emerald-600 dark:text-emerald-400">
                    {formatCurrency(projectedDestAssetBalance)}
                  </span>
                </span>
              </div>
            )}

            {destDebt && projectedDebtBalance !== null && (
              <div className="flex items-center justify-between gap-2 border-t border-slate-200 pt-2 dark:border-slate-800">
                <span className="font-medium text-slate-600 dark:text-slate-300">
                  {formatAccountLabel(destDebt)} ({isMortgagePayment ? "Mortgage" : "Debt"})
                  {hasBreakdownInput && Number.isFinite(parsedPrincipal) && (
                    <span className="ml-1.5 rounded bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700 dark:text-emerald-300">
                      −{formatCurrency(parsedPrincipal)} principal
                    </span>
                  )}
                </span>
                <span className="inline-flex items-center gap-1.5 font-semibold tabular-nums">
                  <span className="text-slate-500 dark:text-slate-400">
                    {formatCurrency(destDebt.balance)}
                  </span>
                  <ArrowRight className="h-3 w-3 text-slate-400" />
                  <span className="text-emerald-600 dark:text-emerald-400">
                    {formatCurrency(projectedDebtBalance)}
                  </span>
                </span>
              </div>
            )}
          </div>
        )}

        {errorMsg && (
          <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
            {errorMsg}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="post-tx-title"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Title
            </label>
            <input
              id="post-tx-title"
              type="text"
              required
              maxLength={150}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="post-tx-amount"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                {isDebtPayment ? "Total Payment ($)" : "Amount ($)"}
              </label>
              <input
                id="post-tx-amount"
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

            <div>
              <div className="mb-1 flex items-center justify-between gap-1">
                <label
                  htmlFor="post-tx-date"
                  className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Posted Date
                </label>
                <div className="flex gap-2">
                  {postedDate !== todayIso && (
                    <button
                      type="button"
                      onClick={() => setPostedDate(todayIso)}
                      className="text-[11px] font-medium text-emerald-600 hover:underline dark:text-emerald-400"
                    >
                      Today
                    </button>
                  )}
                  {hasValidScheduledDate && postedDate !== scheduledDateIso && (
                    <button
                      type="button"
                      onClick={() => setPostedDate(scheduledDateIso)}
                      className="text-[11px] font-medium text-sky-600 hover:underline dark:text-sky-400"
                    >
                      Scheduled ({formatShortDate(scheduledDateIso)})
                    </button>
                  )}
                </div>
              </div>
              <input
                id="post-tx-date"
                type="date"
                required
                value={postedDate}
                onChange={(e) => setPostedDate(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>
          </div>

          <div className={isTransfer ? "grid gap-4 sm:grid-cols-2" : "space-y-4"}>
            <div>
              <label
                htmlFor="post-tx-source"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                {isTransfer ? "From Account" : "Account"}
              </label>
              <select
                id="post-tx-source"
                required
                value={assetAccountId}
                onChange={(e) => handleSourceAccountChange(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              >
                {assets.map((acc) => (
                  <option key={acc.id} value={acc.id}>
                    {formatAccountLabel(acc)} ({ASSET_TYPE_LABELS[acc.account_type]} •{" "}
                    {formatCurrency(acc.balance)})
                  </option>
                ))}
              </select>
            </div>

            {isTransfer ? (
              <div>
                <label
                  htmlFor="post-tx-dest"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  To Account or Debt
                </label>
                <select
                  id="post-tx-dest"
                  required
                  value={destinationKey}
                  onChange={(e) => setDestinationKey(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                >
                  <option value="">Select destination...</option>
                  {destinationAssets.length > 0 && (
                    <optgroup label="Asset Accounts">
                      {destinationAssets.map((acc) => (
                        <option key={`asset-${acc.id}`} value={`asset:${acc.id}`}>
                          {formatAccountLabel(acc)} ({ASSET_TYPE_LABELS[acc.account_type]} •{" "}
                          {formatCurrency(acc.balance)})
                        </option>
                      ))}
                    </optgroup>
                  )}
                  {selectableDebts.length > 0 && (
                    <optgroup label="Debts & Mortgages">
                      {selectableDebts.map((debt) => (
                        <option key={`debt-${debt.id}`} value={`debt:${debt.id}`}>
                          {formatAccountLabel(debt)} ({DEBT_CATEGORY_LABELS[debt.category]} •{" "}
                          {formatCurrency(debt.balance)} bal)
                        </option>
                      ))}
                    </optgroup>
                  )}
                </select>
              </div>
            ) : !isDeposit && selectableDebts.length > 0 ? (
              <div>
                <label
                  htmlFor="post-tx-linked-debt"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Linked Debt (Optional)
                </label>
                <select
                  id="post-tx-linked-debt"
                  value={debitLinkedDebtId}
                  onChange={(e) => setDebitLinkedDebtId(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                >
                  <option value="">None (Standard Expense)</option>
                  {selectableDebts.map((debt) => (
                    <option key={debt.id} value={debt.id}>
                      {formatAccountLabel(debt)} ({formatCurrency(debt.balance)} bal)
                    </option>
                  ))}
                </select>
              </div>
            ) : null}
          </div>

          {isDebtPayment && destDebt && (
            <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50/80 p-3.5 dark:border-slate-800 dark:bg-slate-950/50">
              <div className="flex flex-wrap items-center justify-between gap-2">
                {isMortgagePayment ? (
                  <span className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
                    Mortgage Payment Breakdown
                  </span>
                ) : (
                  <button
                    type="button"
                    onClick={() => setBreakdownOpen((prev) => !prev)}
                    className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white"
                  >
                    {breakdownOpen || hasBreakdownInput ? (
                      <ChevronDown className="h-3.5 w-3.5" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5" />
                    )}
                    Principal / Interest Split (Optional)
                    {hasBreakdownInput && (
                      <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-semibold normal-case text-emerald-700 dark:text-emerald-300">
                        Active
                      </span>
                    )}
                  </button>
                )}

                <div className="flex items-center gap-2">
                  {destDebt.balance > 0 && destDebt.apr >= 0 && (
                    <button
                      type="button"
                      onClick={handleEstimateFromApr}
                      className="inline-flex items-center gap-1 rounded-lg bg-emerald-500/10 px-2 py-1 text-[11px] font-semibold text-emerald-700 transition hover:bg-emerald-500/20 dark:text-emerald-300"
                    >
                      <Calculator className="h-3 w-3" />
                      Estimate from APR
                    </button>
                  )}
                  {hasBreakdownInput && (
                    <button
                      type="button"
                      onClick={() => {
                        setPrincipalAmount("");
                        setInterestAmount("");
                        setEscrowAmount("");
                      }}
                      className="text-xs font-medium text-slate-500 hover:underline dark:text-slate-400"
                    >
                      Clear split
                    </button>
                  )}
                </div>
              </div>

              {(isMortgagePayment || breakdownOpen || hasBreakdownInput) && (
                <>
                  <div
                    className={`grid gap-3 ${
                      isMortgagePayment ? "sm:grid-cols-3" : "sm:grid-cols-2"
                    }`}
                  >
                    <div>
                      <label
                        htmlFor="post-tx-principal"
                        className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                      >
                        Principal ($)
                      </label>
                      <input
                        id="post-tx-principal"
                        type="number"
                        step="0.01"
                        min="0"
                        max={MAX_MONETARY_AMOUNT}
                        placeholder="0.00"
                        value={principalAmount}
                        onChange={(e) => updateBreakdownField("principal", e.target.value)}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor="post-tx-interest"
                        className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                      >
                        Interest ($)
                      </label>
                      <input
                        id="post-tx-interest"
                        type="number"
                        step="0.01"
                        min="0"
                        max={MAX_MONETARY_AMOUNT}
                        placeholder="0.00"
                        value={interestAmount}
                        onChange={(e) => updateBreakdownField("interest", e.target.value)}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      />
                    </div>
                    {isMortgagePayment && (
                      <div>
                        <label
                          htmlFor="post-tx-escrow"
                          className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                        >
                          Escrow ($)
                        </label>
                        <input
                          id="post-tx-escrow"
                          type="number"
                          step="0.01"
                          min="0"
                          max={MAX_MONETARY_AMOUNT}
                          placeholder="0.00"
                          value={escrowAmount}
                          onChange={(e) => updateBreakdownField("escrow", e.target.value)}
                          className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                        />
                      </div>
                    )}
                  </div>

                  {breakdownMismatch && (
                    <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500/40 bg-amber-50 px-2.5 py-1.5 text-xs text-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
                      <span>
                        {isMortgagePayment ? "P + I + E" : "P + I"} sum (
                        {formatCurrency(roundedBreakdownSum)}) differs from Total Payment (
                        {formatCurrency(roundedAmountDisplay)}).
                      </span>
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => setAmount(roundedBreakdownSum.toFixed(2))}
                          className="shrink-0 font-semibold underline"
                        >
                          Sync Total
                        </button>
                        {!isMortgagePayment &&
                          Number.isFinite(parsedInterest) &&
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
                              className="shrink-0 font-semibold underline"
                            >
                              Adjust Principal
                            </button>
                          )}
                      </div>
                    </div>
                  )}

                  <p className="text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">
                    Only{" "}
                    <span className="font-semibold text-emerald-700 dark:text-emerald-400">
                      Principal
                    </span>{" "}
                    reduces the debt balance while the full{" "}
                    <span className="font-semibold text-slate-700 dark:text-slate-200">
                      Total Payment
                    </span>{" "}
                    is debited from the bank account. Leave blank to apply the full payment to
                    principal.
                  </p>
                </>
              )}
            </div>
          )}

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
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
            >
              <CheckCircle2 className="h-4 w-4" />
              {submitting ? "Posting..." : "Confirm & Post"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
