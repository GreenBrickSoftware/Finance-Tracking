import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  ArrowDownLeft,
  ArrowLeftRight,
  ArrowUpRight,
  Calculator,
  ChevronDown,
  ChevronRight,
  Edit3,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { useModalBehavior } from "../hooks/useModalBehavior";
import type {
  AssetAccountResponse,
  CashflowLedgerResponse,
  CashflowLedgerUpdate,
  DebtAccountResponse,
} from "../types/api";
import {
  ASSET_TYPE_LABELS,
  CASHFLOW_TYPE_LABELS,
  DEBT_CATEGORY_LABELS,
  estimatePrincipalInterestSplit,
  formatAccountLabel,
  formatCurrency,
} from "../utils/format";
import {
  MAX_MONETARY_AMOUNT,
  MAX_TITLE_LENGTH,
  isValidIsoDate,
  roundMoney,
  toCents,
} from "../utils/validation";

interface EditLedgerEntryModalProps {
  entry: CashflowLedgerResponse;
  assets: AssetAccountResponse[];
  debts: DebtAccountResponse[];
  onClose: () => void;
  onSuccess: (updated: CashflowLedgerResponse) => void;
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

export function EditLedgerEntryModal({
  entry,
  assets,
  debts,
  onClose,
  onSuccess,
}: EditLedgerEntryModalProps) {
  const isTransfer = entry.flow_type === "transfer";
  const [nonTransferFlowType, setNonTransferFlowType] = useState<"deposit" | "debit">(
    entry.flow_type === "deposit" ? "deposit" : "debit"
  );
  const isDeposit = !isTransfer && nonTransferFlowType === "deposit";

  const initialDestKey =
    entry.to_asset_account_id != null
      ? `asset:${entry.to_asset_account_id}`
      : entry.linked_debt_id != null
        ? `debt:${entry.linked_debt_id}`
        : "";

  const [title, setTitle] = useState(entry.title);
  const [amount, setAmount] = useState(entry.amount.toFixed(2));
  const [postedDate, setPostedDate] = useState(entry.posted_date.slice(0, 10));
  const [assetAccountId, setAssetAccountId] = useState(String(entry.asset_account_id));
  const [destinationKey, setDestinationKey] = useState(isTransfer ? initialDestKey : "");
  const [debitLinkedDebtId, setDebitLinkedDebtId] = useState(
    !isTransfer && entry.linked_debt_id != null ? String(entry.linked_debt_id) : ""
  );
  const [principalAmount, setPrincipalAmount] = useState("");
  const [interestAmount, setInterestAmount] = useState("");
  const [escrowAmount, setEscrowAmount] = useState("");
  const [breakdownOpen, setBreakdownOpen] = useState(false);
  const [hadInitialBreakdown, setHadInitialBreakdown] = useState(false);
  const [saving, setSaving] = useState(false);

  useModalBehavior(true, onClose, saving);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const debtsById = useMemo(() => new Map(debts.map((d) => [d.id, d])), [debts]);
  const sourceAssetIdNum = Number.parseInt(assetAccountId, 10);

  const currentLinkedDebtId = isTransfer
    ? parseDestinationKey(destinationKey).linked_debt_id
    : !isDeposit && debitLinkedDebtId
      ? Number.parseInt(debitLinkedDebtId, 10)
      : null;
  const destDebt =
    currentLinkedDebtId != null ? debtsById.get(currentLinkedDebtId) : undefined;
  const isDebtPayment = destDebt != null && !isDeposit;
  const isMortgagePayment = destDebt?.category === "mortgage";

  useEffect(() => {
    let active = true;
    if (entry.linked_payment_id != null) {
      api
        .getPayment(entry.linked_payment_id)
        .then((pmt) => {
          if (!active) return;
          if (
            pmt.principal_amount != null ||
            pmt.interest_amount != null ||
            pmt.escrow_amount != null
          ) {
            setPrincipalAmount((pmt.principal_amount ?? 0).toFixed(2));
            setInterestAmount((pmt.interest_amount ?? 0).toFixed(2));
            setEscrowAmount((pmt.escrow_amount ?? 0).toFixed(2));
            setHadInitialBreakdown(true);
            setBreakdownOpen(true);
          }
        })
        .catch(() => {
          // Ignore if linked payment is no longer present.
        });
    }
    return () => {
      active = false;
    };
  }, [entry.linked_payment_id]);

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
      if (Number.isFinite(p) && Number.isFinite(i) && Number.isFinite(e) && p >= 0 && i >= 0 && e >= 0) {
        setAmount((p + i + e).toFixed(2));
      }
    }
  }

  function handleEstimateFromApr() {
    if (!destDebt) return;
    setErrorMsg(null);
    const parsedAmt = Number.parseFloat(amount);
    const totalForSplit = Number.isFinite(parsedAmt) && parsedAmt > 0 ? parsedAmt : destDebt.min_payment;
    if (totalForSplit <= 0) {
      setErrorMsg("Enter an amount first to estimate Principal / Interest.");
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

  const destinationAssets = useMemo(
    () => assets.filter((a) => a.id !== sourceAssetIdNum),
    [assets, sourceAssetIdNum]
  );

  const selectableDebts = useMemo(() => {
    const list = debts.filter((d) => d.is_active);
    if (entry.linked_debt_id != null && !list.some((d) => d.id === entry.linked_debt_id)) {
      const existing = debtsById.get(entry.linked_debt_id);
      if (existing) list.push(existing);
    }
    return list;
  }, [debts, debtsById, entry.linked_debt_id]);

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
    const parsedAmount = Number.parseFloat(amount);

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
      CashflowLedgerUpdate,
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
            ...(hadInitialBreakdown ? { escrow_amount: null } : {}),
          };
    } else if (hadInitialBreakdown && isDebtPayment) {
      breakdownFields = {
        principal_amount: null,
        interest_amount: null,
        escrow_amount: null,
      };
    }

    let payload: CashflowLedgerUpdate;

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
        flow_type: nonTransferFlowType,
        amount: roundedAmount,
        ...breakdownFields,
        posted_date: postedDate,
        asset_account_id: sourceAssetIdNum,
        to_asset_account_id: null,
        linked_debt_id: Number.isInteger(linkedDebtId) ? linkedDebtId : null,
      };
    }

    setSaving(true);
    try {
      const updated = await api.updateLedgerEntry(entry.id, payload);
      onSuccess(updated);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to update ledger transaction.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="edit-ledger-modal-title"
    >
      <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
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
                  id="edit-ledger-modal-title"
                  className="text-lg font-semibold text-slate-900 dark:text-white"
                >
                  Edit Recorded Transaction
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
                  {isTransfer
                    ? CASHFLOW_TYPE_LABELS[entry.flow_type]
                    : isDeposit
                      ? "Credit"
                      : "Debit"}
                </span>
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Changes atomically roll back the previous balance impact and apply your updated
                values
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

        {errorMsg && (
          <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
            {errorMsg}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {!isTransfer && (
            <div
              role="radiogroup"
              aria-label="Transaction type"
              className="grid grid-cols-2 gap-2 rounded-xl bg-slate-100 p-1 dark:bg-slate-950"
            >
              <button
                type="button"
                role="radio"
                aria-checked={nonTransferFlowType === "debit"}
                onClick={() => setNonTransferFlowType("debit")}
                className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  nonTransferFlowType === "debit"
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
                aria-checked={nonTransferFlowType === "deposit"}
                onClick={() => {
                  setNonTransferFlowType("deposit");
                  setDebitLinkedDebtId("");
                }}
                className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  nonTransferFlowType === "deposit"
                    ? "bg-white text-emerald-600 shadow-xs dark:bg-slate-800 dark:text-emerald-400"
                    : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                }`}
              >
                <ArrowDownLeft className="h-3.5 w-3.5" />
                Credit (+)
              </button>
            </div>
          )}

          <div>
            <label
              htmlFor="edit-ledger-title"
              className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
            >
              Description / Title
            </label>
            <input
              id="edit-ledger-title"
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
                htmlFor="edit-ledger-amount"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Amount ($)
              </label>
              <input
                id="edit-ledger-amount"
                type="number"
                step="0.01"
                min="0.01"
                max={MAX_MONETARY_AMOUNT}
                required
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div>
              <label
                htmlFor="edit-ledger-date"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Posted Date
              </label>
              <input
                id="edit-ledger-date"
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
                htmlFor="edit-ledger-source"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                {isTransfer ? "From Account" : "Account"}
              </label>
              <select
                id="edit-ledger-source"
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
                  htmlFor="edit-ledger-dest"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  To Account or Debt
                </label>
                <select
                  id="edit-ledger-dest"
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
                  htmlFor="edit-ledger-linked-debt"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Linked Debt (Optional)
                </label>
                <select
                  id="edit-ledger-linked-debt"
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
                        htmlFor="edit-ledger-principal"
                        className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                      >
                        Principal ($)
                      </label>
                      <input
                        id="edit-ledger-principal"
                        type="number"
                        step="0.01"
                        min="0"
                        max={MAX_MONETARY_AMOUNT}
                        placeholder="0.00"
                        value={principalAmount}
                        onChange={(e) => updateBreakdownField("principal", e.target.value)}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor="edit-ledger-interest"
                        className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                      >
                        Interest ($)
                      </label>
                      <input
                        id="edit-ledger-interest"
                        type="number"
                        step="0.01"
                        min="0"
                        max={MAX_MONETARY_AMOUNT}
                        placeholder="0.00"
                        value={interestAmount}
                        onChange={(e) => updateBreakdownField("interest", e.target.value)}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      />
                    </div>
                    {isMortgagePayment && (
                      <div>
                        <label
                          htmlFor="edit-ledger-escrow"
                          className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                        >
                          Escrow ($)
                        </label>
                        <input
                          id="edit-ledger-escrow"
                          type="number"
                          step="0.01"
                          min="0"
                          max={MAX_MONETARY_AMOUNT}
                          placeholder="0.00"
                          value={escrowAmount}
                          onChange={(e) => updateBreakdownField("escrow", e.target.value)}
                          className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                        />
                      </div>
                    )}
                  </div>

                  <p className="text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">
                    Only{" "}
                    <span className="font-semibold text-emerald-700 dark:text-emerald-400">
                      Principal
                    </span>{" "}
                    affects the debt balance; the full Total Payment adjusts the bank account.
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
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
            >
              <Edit3 className="h-3.5 w-3.5" />
              {saving ? "Saving..." : "Save & Reconcile"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
