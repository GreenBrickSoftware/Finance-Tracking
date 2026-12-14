import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  Calculator,
  Calendar,
  CalendarSync,
  Check,
  CreditCard,
  DollarSign,
  Edit3,
  History,
  Plus,
  Power,
  Scale,
  Target,
  Trash2,
  TrendingUp,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type { NavSection } from "../components/Layout";
import { LogChargeModal } from "../components/LogChargeModal";
import { LogPaymentModal } from "../components/LogPaymentModal";
import { ReconcileBalanceModal } from "../components/ReconcileBalanceModal";
import type {
  DebtAccountCreate,
  DebtAccountResponse,
  DebtCategory,
  DebtEntryType,
  DebtPaymentResponse,
  DebtSummaryResponse,
  ScheduledCashflowResponse,
} from "../types/api";
import {
  ACCOUNT_LAST4_REGEX,
  CASHFLOW_FREQUENCY_LABELS,
  DEBT_CATEGORIES,
  DEBT_CATEGORY_LABELS,
  DEBT_ENTRY_TYPES,
  DEBT_ENTRY_TYPE_LABELS,
  estimateMonthlyInterest,
  estimatePrincipalInterestSplit,
  formatAccountLabel,
  formatAccountLast4,
  formatCurrency,
  formatDate,
  formatPercent,
  ordinalDay,
} from "../utils/format";

interface DebtsPageProps {
  onNavigate?: (section: NavSection) => void;
}

interface DebtFormState {
  name: string;
  category: DebtCategory;
  account_last4: string;
  notes: string;
  balance: string;
  original_balance: string;
  apr: string;
  min_payment: string;
  due_day: string;
  credit_limit: string;
  is_active: boolean;
}

const EMPTY_DEBT_FORM: DebtFormState = {
  name: "",
  category: "credit_card",
  account_last4: "",
  notes: "",
  balance: "",
  original_balance: "",
  apr: "",
  min_payment: "",
  due_day: "15",
  credit_limit: "",
  is_active: true,
};

export function DebtsPage({ onNavigate }: DebtsPageProps) {
  const [debts, setDebts] = useState<DebtAccountResponse[]>([]);
  const [activeCashflows, setActiveCashflows] = useState<ScheduledCashflowResponse[]>([]);
  const [summary, setSummary] = useState<DebtSummaryResponse | null>(null);
  const [includeInactive, setIncludeInactive] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState<DebtCategory | "all">("all");
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Debt Add/Edit modal state
  const [debtModalOpen, setDebtModalOpen] = useState(false);
  const [editingDebt, setEditingDebt] = useState<DebtAccountResponse | null>(null);
  const [debtForm, setDebtForm] = useState<DebtFormState>(EMPTY_DEBT_FORM);
  const [debtModalError, setDebtModalError] = useState<string | null>(null);
  const [savingDebt, setSavingDebt] = useState(false);

  // Log Payment, Charge, and Reconcile modal state
  const [logPaymentDebt, setLogPaymentDebt] = useState<DebtAccountResponse | null>(null);
  const [logChargeDebt, setLogChargeDebt] = useState<DebtAccountResponse | null>(null);
  const [reconcileDebt, setReconcileDebt] = useState<DebtAccountResponse | null>(null);

  // Payment History modal state
  const [historyDebt, setHistoryDebt] = useState<DebtAccountResponse | null>(null);
  const [payments, setPayments] = useState<DebtPaymentResponse[]>([]);
  const [loadingPayments, setLoadingPayments] = useState(false);
  const [editingPaymentId, setEditingPaymentId] = useState<number | null>(null);
  const [editPayEntryType, setEditPayEntryType] = useState<DebtEntryType>("payment");
  const [editPayAmount, setEditPayAmount] = useState("");
  const [editPayPrincipal, setEditPayPrincipal] = useState("");
  const [editPayInterest, setEditPayInterest] = useState("");
  const [editPayEscrow, setEditPayEscrow] = useState("");
  const [editPayHasBreakdown, setEditPayHasBreakdown] = useState(false);
  const [editPayHadInitialBreakdown, setEditPayHadInitialBreakdown] = useState(false);
  const [editPayDate, setEditPayDate] = useState("");
  const [editPayNote, setEditPayNote] = useState("");
  const [savingPaymentId, setSavingPaymentId] = useState<number | null>(null);

  const loadDebts = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [list, sum, cashflows] = await Promise.all([
        api.listDebts(includeInactive),
        api.getDebtSummary().catch(() => null),
        api.listCashflows(false).catch(() => [] as ScheduledCashflowResponse[]),
      ]);
      setDebts(list);
      setSummary(sum);
      setActiveCashflows(cashflows);
      setHistoryDebt((prev) =>
        prev ? (list.find((d) => d.id === prev.id) ?? prev) : null
      );
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to load debt accounts.");
    } finally {
      setLoading(false);
    }
  }, [includeInactive]);

  useEffect(() => {
    void loadDebts();
  }, [loadDebts]);

  const scheduledPaymentsByDebt = useMemo(() => {
    const map = new Map<number, ScheduledCashflowResponse[]>();
    for (const cf of activeCashflows) {
      if (
        !cf.is_active ||
        cf.linked_debt_id == null ||
        (cf.flow_type !== "debit" && cf.flow_type !== "transfer")
      ) {
        continue;
      }
      const existing = map.get(cf.linked_debt_id);
      if (existing) {
        existing.push(cf);
      } else {
        map.set(cf.linked_debt_id, [cf]);
      }
    }
    return map;
  }, [activeCashflows]);

  const activeDebts = useMemo(() => debts.filter((d) => d.is_active), [debts]);

  const filteredDebts = useMemo(() => {
    if (categoryFilter === "all") return debts;
    return debts.filter((d) => d.category === categoryFilter);
  }, [debts, categoryFilter]);

  const computedStats = useMemo(() => {
    const totalBalance = activeDebts.reduce((s, d) => s + d.balance, 0);
    const totalMinPayment = activeDebts.reduce((s, d) => s + d.min_payment, 0);
    const weightedApr =
      totalBalance > 0
        ? activeDebts.reduce((s, d) => s + d.balance * d.apr, 0) / totalBalance
        : 0;
    const creditAccounts = activeDebts.filter(
      (d) => d.credit_limit != null && d.credit_limit > 0
    );
    const totalCreditLimit = creditAccounts.reduce((s, d) => s + (d.credit_limit ?? 0), 0);
    const totalCreditUsed = creditAccounts.reduce((s, d) => s + d.balance, 0);
    const utilization = totalCreditLimit > 0 ? (totalCreditUsed / totalCreditLimit) * 100 : null;

    return {
      totalBalance: summary?.total_debt ?? totalBalance,
      totalMinPayment:
        summary?.total_monthly_minimums ?? summary?.total_min_monthly_payment ?? totalMinPayment,
      weightedApr: summary?.weighted_avg_apr ?? weightedApr,
      activeCount: summary?.active_debt_count ?? activeDebts.length,
      utilization: summary?.credit_utilization_pct ?? utilization,
    };
  }, [activeDebts, summary]);

  function openCreateModal() {
    setEditingDebt(null);
    setDebtModalError(null);
    setDebtForm(EMPTY_DEBT_FORM);
    setDebtModalOpen(true);
  }

  function openEditModal(debt: DebtAccountResponse) {
    setEditingDebt(debt);
    setDebtModalError(null);
    setDebtForm({
      name: debt.name,
      category: debt.category,
      account_last4: debt.account_last4 ?? "",
      notes: debt.notes ?? "",
      balance: debt.balance.toFixed(2),
      original_balance:
        debt.original_balance != null ? debt.original_balance.toFixed(2) : "",
      apr: String(debt.apr),
      min_payment: debt.min_payment.toFixed(2),
      due_day: String(debt.due_day),
      credit_limit: debt.credit_limit != null ? debt.credit_limit.toFixed(2) : "",
      is_active: debt.is_active,
    });
    setDebtModalOpen(true);
  }

  async function handleSaveDebt(event: FormEvent) {
    event.preventDefault();
    setSavingDebt(true);
    setErrorMsg(null);
    setDebtModalError(null);
    setStatusMsg(null);

    const balance = Number.parseFloat(debtForm.balance);
    const originalBalance =
      debtForm.category === "mortgage" && debtForm.original_balance.trim()
        ? Number.parseFloat(debtForm.original_balance)
        : null;
    const apr = Number.parseFloat(debtForm.apr);
    const minPayment = Number.parseFloat(debtForm.min_payment);
    const dueDay = Number.parseInt(debtForm.due_day, 10);
    const creditLimit =
      debtForm.category !== "mortgage" && debtForm.credit_limit.trim()
        ? Number.parseFloat(debtForm.credit_limit)
        : null;
    const cleanedLast4 = debtForm.account_last4.trim();
    const cleanedNotes = debtForm.notes.trim();

    if (cleanedLast4 && !ACCOUNT_LAST4_REGEX.test(cleanedLast4)) {
      setDebtModalError("Last 4 digits must be exactly 4 numeric digits (0-9).");
      setSavingDebt(false);
      return;
    }

    if (
      originalBalance !== null &&
      (!Number.isFinite(originalBalance) || originalBalance < 0)
    ) {
      setDebtModalError("Original balance must be a valid non-negative number.");
      setSavingDebt(false);
      return;
    }

    if (
      !Number.isFinite(balance) ||
      balance < 0 ||
      !Number.isFinite(apr) ||
      apr < 0 ||
      !Number.isFinite(minPayment) ||
      minPayment < 0 ||
      !Number.isInteger(dueDay) ||
      dueDay < 1 ||
      dueDay > 31
    ) {
      setDebtModalError("Please enter valid non-negative numbers and a due day between 1 and 31.");
      setSavingDebt(false);
      return;
    }

    const payload: DebtAccountCreate = {
      name: debtForm.name.trim(),
      category: debtForm.category,
      account_last4: cleanedLast4 || null,
      notes: cleanedNotes || null,
      balance: Number(balance.toFixed(2)),
      original_balance:
        originalBalance != null && Number.isFinite(originalBalance)
          ? Number(originalBalance.toFixed(2))
          : null,
      apr: Number(apr.toFixed(3)),
      min_payment: Number(minPayment.toFixed(2)),
      due_day: dueDay,
      credit_limit:
        creditLimit != null && Number.isFinite(creditLimit)
          ? Number(creditLimit.toFixed(2))
          : null,
      is_active: debtForm.is_active,
    };

    try {
      const saved = editingDebt
        ? await api.updateDebt(editingDebt.id, payload)
        : await api.createDebt(payload);
      const label = formatAccountLabel(saved);
      setDebts((prev) => {
        if (!includeInactive && !saved.is_active) {
          return prev.filter((d) => d.id !== saved.id);
        }
        const exists = prev.some((d) => d.id === saved.id);
        return exists ? prev.map((d) => (d.id === saved.id ? saved : d)) : [...prev, saved];
      });
      setStatusMsg(editingDebt ? `Updated "${label}".` : `Added "${label}".`);
      setEditingDebt(null);
      setDebtModalOpen(false);
      await loadDebts();
    } catch (err) {
      setDebtModalError(err instanceof ApiError ? err.message : "Failed to save debt account.");
    } finally {
      setSavingDebt(false);
    }
  }

  async function handleToggleActive(debt: DebtAccountResponse) {
    setErrorMsg(null);
    setStatusMsg(null);
    const label = formatAccountLabel(debt);
    try {
      await api.updateDebt(debt.id, { is_active: !debt.is_active });
      setStatusMsg(
        debt.is_active ? `Deactivated "${label}".` : `Reactivated "${label}".`
      );
      await loadDebts();
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to update account status.");
    }
  }

  async function handleDeleteDebt(debt: DebtAccountResponse) {
    const label = formatAccountLabel(debt);
    if (
      !window.confirm(
        `Permanently delete "${label}" and its payment history? This cannot be undone.`
      )
    ) {
      return;
    }
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await api.deleteDebt(debt.id);
      setStatusMsg(`Deleted "${label}".`);
      await loadDebts();
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to delete debt account.");
    }
  }

  async function openHistoryModal(debt: DebtAccountResponse) {
    setHistoryDebt(debt);
    setEditingPaymentId(null);
    setLoadingPayments(true);
    try {
      const list = await api.listDebtPayments(debt.id);
      setPayments(list);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to load payment history.");
      setPayments([]);
    } finally {
      setLoadingPayments(false);
    }
  }

  function startEditPayment(payment: DebtPaymentResponse) {
    const entryType: DebtEntryType = payment.entry_type ?? "payment";
    const hasExistingBreakdown =
      entryType === "payment" &&
      (payment.principal_amount != null ||
        payment.interest_amount != null ||
        payment.escrow_amount != null);
    const useBreakdown =
      entryType === "payment" &&
      (historyDebt?.category === "mortgage" || hasExistingBreakdown);
    setEditingPaymentId(payment.id);
    setEditPayEntryType(entryType);
    setEditPayHasBreakdown(useBreakdown);
    setEditPayHadInitialBreakdown(hasExistingBreakdown);
    setEditPayAmount(payment.amount.toFixed(2));
    if (hasExistingBreakdown) {
      setEditPayPrincipal((payment.principal_amount ?? 0).toFixed(2));
      setEditPayInterest((payment.interest_amount ?? 0).toFixed(2));
      setEditPayEscrow((payment.escrow_amount ?? 0).toFixed(2));
    } else if (useBreakdown) {
      setEditPayPrincipal(payment.amount.toFixed(2));
      setEditPayInterest("0.00");
      setEditPayEscrow("0.00");
    } else {
      setEditPayPrincipal("");
      setEditPayInterest("");
      setEditPayEscrow("");
    }
    setEditPayDate(payment.payment_date.slice(0, 10));
    setEditPayNote(payment.note ?? "");
  }

  function handleEstimateEditFromApr(payment: DebtPaymentResponse) {
    if (!historyDebt) return;
    if (editPayEntryType === "interest_charge") {
      const est = estimateMonthlyInterest(historyDebt.balance, historyDebt.apr);
      if (est > 0) setEditPayAmount(est.toFixed(2));
      return;
    }
    if (editPayEntryType !== "payment") return;
    const isMortgage = historyDebt.category === "mortgage";
    const parsedAmt = Number.parseFloat(editPayAmount);
    const parsedEscrow = isMortgage ? Number.parseFloat(editPayEscrow) || 0 : 0;
    const totalForSplit =
      Number.isFinite(parsedAmt) && parsedAmt > 0 ? parsedAmt : payment.amount;
    const priorPrincipal =
      payment.entry_type === "payment"
        ? (payment.principal_amount ?? payment.amount)
        : 0;
    const referenceBalance = historyDebt.balance + priorPrincipal;
    const { principal, interest } = estimatePrincipalInterestSplit(
      referenceBalance,
      historyDebt.apr,
      totalForSplit,
      parsedEscrow
    );
    setEditPayHasBreakdown(true);
    setEditPayPrincipal(principal.toFixed(2));
    setEditPayInterest(interest.toFixed(2));
    if (isMortgage && !editPayEscrow.trim()) {
      setEditPayEscrow("0.00");
    }
  }

  async function handleSavePaymentEdit(paymentId: number) {
    const parseNonNeg = (raw: string): number => {
      if (!raw.trim()) return 0;
      const val = Number.parseFloat(raw);
      return Number.isFinite(val) ? val : Number.NaN;
    };

    const isMortgage = historyDebt?.category === "mortgage";
    let amountToSave: number;
    let breakdownPayload: {
      principal_amount?: number | null;
      interest_amount?: number | null;
      escrow_amount?: number | null;
    } = {};

    if (editPayEntryType === "payment" && editPayHasBreakdown) {
      const p = parseNonNeg(editPayPrincipal);
      const i = parseNonNeg(editPayInterest);
      const e = isMortgage ? parseNonNeg(editPayEscrow) : 0;
      if (
        !Number.isFinite(p) ||
        !Number.isFinite(i) ||
        !Number.isFinite(e) ||
        p < 0 ||
        i < 0 ||
        e < 0
      ) {
        setErrorMsg(
          isMortgage
            ? "Principal, Interest, and Escrow must be valid non-negative numbers."
            : "Principal and Interest must be valid non-negative numbers."
        );
        return;
      }
      const total = p + i + e;
      if (total <= 0) {
        setErrorMsg("Total payment must be greater than $0.00.");
        return;
      }
      amountToSave = Number(total.toFixed(2));
      breakdownPayload = isMortgage
        ? {
            principal_amount: Number(p.toFixed(2)),
            interest_amount: Number(i.toFixed(2)),
            escrow_amount: Number(e.toFixed(2)),
          }
        : {
            principal_amount: Number(p.toFixed(2)),
            interest_amount: Number(i.toFixed(2)),
            escrow_amount: 0,
          };
    } else {
      const parsedAmount = Number.parseFloat(editPayAmount);
      if (!Number.isFinite(parsedAmount)) {
        setErrorMsg("Enter a valid dollar amount.");
        return;
      }
      if (editPayEntryType === "adjustment") {
        if (parsedAmount === 0) {
          setErrorMsg("Adjustment amount must be non-zero.");
          return;
        }
      } else if (parsedAmount <= 0) {
        setErrorMsg("Amount must be greater than $0.00.");
        return;
      }
      amountToSave = Number(parsedAmount.toFixed(2));
      if (editPayEntryType === "payment" && editPayHadInitialBreakdown) {
        breakdownPayload = {
          principal_amount: null,
          interest_amount: null,
          escrow_amount: null,
        };
      }
    }

    setSavingPaymentId(paymentId);
    setErrorMsg(null);
    try {
      await api.updatePayment(paymentId, {
        entry_type: editPayEntryType,
        amount: amountToSave,
        ...breakdownPayload,
        payment_date: editPayDate,
        note: editPayNote.trim() ? editPayNote.trim() : null,
      });
      setEditingPaymentId(null);
      if (historyDebt) {
        const [updatedPayments] = await Promise.all([
          api.listDebtPayments(historyDebt.id),
          loadDebts(),
        ]);
        setPayments(updatedPayments);
      }
      setStatusMsg("Entry updated and balance reconciled.");
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to update entry.");
    } finally {
      setSavingPaymentId(null);
    }
  }

  async function handleDeletePayment(paymentId: number) {
    if (!window.confirm("Delete this entry and reverse its effect on the balance?")) {
      return;
    }
    setSavingPaymentId(paymentId);
    setErrorMsg(null);
    try {
      await api.deletePayment(paymentId);
      if (historyDebt) {
        const [updatedPayments] = await Promise.all([
          api.listDebtPayments(historyDebt.id),
          loadDebts(),
        ]);
        setPayments(updatedPayments);
      }
      setStatusMsg("Entry deleted and balance adjusted.");
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to delete entry.");
    } finally {
      setSavingPaymentId(null);
    }
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Debt Accounts
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Track balances, APRs, credit utilization, and manual payment history.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {onNavigate && (
            <button
              type="button"
              onClick={() => onNavigate("payoff-plan")}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 shadow-xs transition hover:bg-slate-50 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              <Target className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
              Payoff Plan
            </button>
          )}

          <button
            type="button"
            onClick={openCreateModal}
            className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
          >
            <Plus className="h-4 w-4" />
            Add Debt
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          {errorMsg}
        </div>
      )}
      {statusMsg && (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-50 px-4 py-3 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
          {statusMsg}
        </div>
      )}

      {/* Summary Strip */}
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Total Active Debt
          </p>
          <p className="mt-1.5 text-xl font-bold text-rose-600 tabular-nums dark:text-rose-400">
            {formatCurrency(computedStats.totalBalance)}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            {computedStats.activeCount} active account{computedStats.activeCount === 1 ? "" : "s"}
          </p>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Weighted Avg APR
          </p>
          <p className="mt-1.5 text-xl font-bold text-slate-900 tabular-nums dark:text-white">
            {formatPercent(computedStats.weightedApr, 2)}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Balance-weighted interest rate
          </p>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Minimum Monthly
          </p>
          <p className="mt-1.5 text-xl font-bold text-slate-900 tabular-nums dark:text-white">
            {formatCurrency(computedStats.totalMinPayment)}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Combined required minimums
          </p>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Credit Utilization
          </p>
          <p className="mt-1.5 text-xl font-bold text-slate-900 tabular-nums dark:text-white">
            {computedStats.utilization != null ? formatPercent(computedStats.utilization, 1) : "N/A"}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Across revolving credit limits
          </p>
        </div>
      </section>

      <div className="space-y-4">
        {/* Category Filters & Inactive Toggle */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-1.5">
              <button
                type="button"
                onClick={() => setCategoryFilter("all")}
                className={`rounded-full px-3 py-1 text-xs font-semibold transition ${
                  categoryFilter === "all"
                    ? "bg-slate-900 text-white dark:bg-white dark:text-slate-950"
                    : "border border-slate-200 bg-white text-slate-600 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
                }`}
              >
                All ({debts.length})
              </button>
              {DEBT_CATEGORIES.map((cat) => {
                const count = debts.filter((d) => d.category === cat).length;
                return (
                  <button
                    key={cat}
                    type="button"
                    onClick={() => setCategoryFilter(cat)}
                    className={`rounded-full px-3 py-1 text-xs font-semibold transition ${
                      categoryFilter === cat
                        ? "bg-emerald-600 text-white dark:bg-emerald-500 dark:text-slate-950"
                        : "border border-slate-200 bg-white text-slate-600 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
                    }`}
                  >
                    {DEBT_CATEGORY_LABELS[cat]} ({count})
                  </button>
                );
              })}
            </div>

            <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
              <input
                type="checkbox"
                checked={includeInactive}
                onChange={(e) => setIncludeInactive(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 accent-emerald-600 dark:border-slate-700"
              />
              Show deactivated accounts
            </label>
          </div>

          {loading ? (
            <div className="rounded-2xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
              Loading debt accounts...
            </div>
          ) : filteredDebts.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center dark:border-slate-700 dark:bg-slate-900">
              <CreditCard className="mx-auto h-10 w-10 text-slate-400" />
              <p className="mt-3 text-base font-semibold text-slate-900 dark:text-white">
                No debt accounts found
              </p>
              <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                Add a credit card, loan, mortgage, or line of credit to begin tracking payments and
                payoff projections.
              </p>
              <button
                type="button"
                onClick={openCreateModal}
                className="mt-4 inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950"
              >
                <Plus className="h-4 w-4" />
                Add First Debt
              </button>
            </div>
          ) : (
            <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
              {filteredDebts.map((debt) => {
                const hasLimit = debt.credit_limit != null && debt.credit_limit > 0;
                const utilPct = hasLimit ? (debt.balance / debt.credit_limit!) * 100 : null;
                const utilColor =
                  utilPct == null
                    ? ""
                    : utilPct >= 70
                      ? "bg-rose-500"
                      : utilPct >= 30
                        ? "bg-amber-500"
                        : "bg-emerald-500";
                const hasMortgageOrigin =
                  debt.category === "mortgage" &&
                  debt.original_balance != null &&
                  debt.original_balance > 0;
                const principalPaid = hasMortgageOrigin
                  ? Math.max(0, debt.original_balance! - debt.balance)
                  : 0;
                const paidOffPct = hasMortgageOrigin
                  ? Math.min(100, Math.max(0, (principalPaid / debt.original_balance!) * 100))
                  : null;
                const linkedSchedules = scheduledPaymentsByDebt.get(debt.id) ?? [];
                const hasScheduledPayment =
                  Boolean(debt.has_scheduled_payment) || linkedSchedules.length > 0;
                const scheduledTooltip =
                  linkedSchedules.length > 0
                    ? linkedSchedules
                        .map(
                          (cf) =>
                            `${cf.title}: ${formatCurrency(cf.amount)} (${CASHFLOW_FREQUENCY_LABELS[cf.frequency]}) · Next ${formatDate(cf.next_date)}`
                        )
                        .join(" | ")
                    : "Active scheduled payment configured";

                return (
                  <article
                    key={debt.id}
                    className={`flex flex-col justify-between rounded-2xl border bg-white p-5 shadow-sm transition dark:bg-slate-900 ${
                      debt.is_active
                        ? "border-slate-200 dark:border-slate-800"
                        : "border-slate-200/70 opacity-70 dark:border-slate-800/70"
                    }`}
                  >
                    <div>
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                              {DEBT_CATEGORY_LABELS[debt.category]}
                            </span>
                            {hasScheduledPayment && (
                              <span
                                title={scheduledTooltip}
                                className="inline-flex items-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300"
                              >
                                <CalendarSync className="h-3 w-3" />
                                Scheduled Payment
                              </span>
                            )}
                            {!debt.is_active && (
                              <span className="rounded-md bg-slate-200 px-2 py-0.5 text-[11px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-400">
                                Inactive
                              </span>
                            )}
                          </div>
                          <div className="mt-1.5 flex items-baseline gap-2">
                            <h3 className="truncate text-base font-semibold text-slate-900 dark:text-white">
                              {debt.name}
                            </h3>
                            {formatAccountLast4(debt.account_last4) && (
                              <span className="shrink-0 font-mono text-xs font-medium text-slate-500 dark:text-slate-400">
                                {formatAccountLast4(debt.account_last4)}
                              </span>
                            )}
                          </div>
                        </div>

                        <span className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-[11px] font-semibold text-amber-700 dark:text-amber-300">
                          <Calendar className="h-3 w-3" />
                          Due {ordinalDay(debt.due_day)}
                        </span>
                      </div>

                      <div className="mt-4 flex items-baseline justify-between gap-2">
                        <p className="text-2xl font-bold tracking-tight text-slate-900 tabular-nums dark:text-white">
                          {formatCurrency(debt.balance)}
                        </p>
                        <span className="rounded-lg bg-rose-500/10 px-2 py-0.5 text-xs font-semibold text-rose-700 dark:text-rose-300">
                          {formatPercent(debt.apr, 2)} APR
                        </span>
                      </div>

                      <div className="mt-3 flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                        <span>Min Payment</span>
                        <span className="font-semibold text-slate-800 dark:text-slate-200">
                          {formatCurrency(debt.min_payment)} / mo
                        </span>
                      </div>

                      {hasLimit && utilPct !== null && (
                        <div className="mt-3">
                          <div className="mb-1 flex items-center justify-between text-xs">
                            <span className="text-slate-500 dark:text-slate-400">
                              Utilization ({formatCurrency(debt.credit_limit!)} limit)
                            </span>
                            <span className="font-semibold text-slate-700 dark:text-slate-200">
                              {formatPercent(utilPct, 1)}
                            </span>
                          </div>
                          <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                            <div
                              className={`h-full rounded-full transition-all ${utilColor}`}
                              style={{ width: `${Math.min(100, Math.max(0, utilPct))}%` }}
                            />
                          </div>
                        </div>
                      )}

                      {hasMortgageOrigin && paidOffPct !== null && (
                        <div className="mt-3 space-y-2">
                          <div className="flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                            <span>Original Balance</span>
                            <span className="font-semibold tabular-nums text-slate-800 dark:text-slate-200">
                              {formatCurrency(debt.original_balance!)}
                            </span>
                          </div>
                          <div>
                            <div className="mb-1 flex items-center justify-between text-xs">
                              <span className="text-slate-500 dark:text-slate-400">
                                Principal Paid ({formatCurrency(principalPaid)})
                              </span>
                              <span className="font-semibold tabular-nums text-emerald-600 dark:text-emerald-400">
                                {formatPercent(paidOffPct, 1)} paid off
                              </span>
                            </div>
                            <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                              <div
                                className="h-full rounded-full bg-emerald-500 transition-all"
                                style={{ width: `${paidOffPct}%` }}
                              />
                            </div>
                          </div>
                        </div>
                      )}

                      {debt.notes && (
                        <p
                          title={debt.notes}
                          className="mt-3 line-clamp-2 whitespace-pre-wrap break-words rounded-lg bg-slate-50 px-2.5 py-1.5 text-xs text-slate-600 dark:bg-slate-800/60 dark:text-slate-300"
                        >
                          {debt.notes}
                        </p>
                      )}
                    </div>

                    <div className="mt-5 space-y-2 border-t border-slate-200 pt-4 dark:border-slate-800">
                      <div className="flex items-center gap-2">
                        <button
                          type="button"
                          disabled={!debt.is_active || debt.balance <= 0}
                          onClick={() => setLogPaymentDebt(debt)}
                          className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl bg-emerald-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-45 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                        >
                          <DollarSign className="h-3.5 w-3.5" />
                          Log Payment
                        </button>

                        <button
                          type="button"
                          onClick={() => setLogChargeDebt(debt)}
                          title="Log interest charge, fee, or adjustment"
                          className="inline-flex items-center justify-center gap-1 rounded-xl border border-amber-500/40 bg-amber-50 px-2.5 py-2 text-xs font-semibold text-amber-800 transition hover:bg-amber-100 dark:border-amber-500/30 dark:bg-amber-950/40 dark:text-amber-200 dark:hover:bg-amber-950/70"
                        >
                          <TrendingUp className="h-3.5 w-3.5" />
                          Charge
                        </button>

                        <button
                          type="button"
                          onClick={() => setReconcileDebt(debt)}
                          title="Reconcile against statement balance"
                          className="inline-flex items-center justify-center gap-1 rounded-xl border border-sky-500/40 bg-sky-50 px-2.5 py-2 text-xs font-semibold text-sky-800 transition hover:bg-sky-100 dark:border-sky-500/30 dark:bg-sky-950/40 dark:text-sky-200 dark:hover:bg-sky-950/70"
                        >
                          <Scale className="h-3.5 w-3.5" />
                          Reconcile
                        </button>
                      </div>

                      <div className="flex items-center justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => void openHistoryModal(debt)}
                          title="Payment & balance history"
                          className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                        >
                          <History className="h-3.5 w-3.5" />
                          History
                        </button>

                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => openEditModal(debt)}
                            aria-label={`Edit ${formatAccountLabel(debt)}`}
                            title="Edit debt"
                            className="inline-flex h-8 w-8 items-center justify-center rounded-xl border border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                          </button>

                          <button
                            type="button"
                            onClick={() => void handleToggleActive(debt)}
                            aria-label={
                              debt.is_active
                                ? `Deactivate ${formatAccountLabel(debt)}`
                                : `Reactivate ${formatAccountLabel(debt)}`
                            }
                            title={debt.is_active ? "Deactivate" : "Reactivate"}
                            className="inline-flex h-8 w-8 items-center justify-center rounded-xl border border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                          >
                            <Power className="h-3.5 w-3.5" />
                          </button>

                          <button
                            type="button"
                            onClick={() => void handleDeleteDebt(debt)}
                            aria-label={`Delete ${formatAccountLabel(debt)}`}
                            title="Delete debt"
                            className="inline-flex h-8 w-8 items-center justify-center rounded-xl border border-rose-200 bg-rose-50 text-rose-600 hover:bg-rose-100 dark:border-rose-500/30 dark:bg-rose-950/40 dark:text-rose-400 dark:hover:bg-rose-950/80"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
      </div>

      {/* Add / Edit Debt Account Modal */}
      {debtModalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="debt-modal-title"
        >
          <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-5 flex items-center justify-between">
              <h2
                id="debt-modal-title"
                className="text-lg font-semibold text-slate-900 dark:text-white"
              >
                {editingDebt ? "Edit Debt Account" : "Add Debt Account"}
              </h2>
              <button
                type="button"
                onClick={() => setDebtModalOpen(false)}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {debtModalError && (
              <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
                {debtModalError}
              </div>
            )}

            <form onSubmit={handleSaveDebt} className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="grid gap-4 sm:col-span-2 sm:grid-cols-3">
                  <div className="sm:col-span-2">
                    <label
                      htmlFor="debt-name"
                      className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                    >
                      Account Name
                    </label>
                    <input
                      id="debt-name"
                      type="text"
                      required
                      maxLength={150}
                      placeholder="e.g., Chase Sapphire Preferred or Primary Mortgage"
                      value={debtForm.name}
                      onChange={(e) => setDebtForm({ ...debtForm, name: e.target.value })}
                      className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="debt-last4"
                      className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                    >
                      Last 4 Digits
                    </label>
                    <input
                      id="debt-last4"
                      type="text"
                      inputMode="numeric"
                      maxLength={4}
                      pattern="[0-9]{4}"
                      title="Enter exactly 4 numeric digits (0-9)"
                      placeholder="1234"
                      value={debtForm.account_last4}
                      onChange={(e) =>
                        setDebtForm({
                          ...debtForm,
                          account_last4: e.target.value.replace(/\D/g, "").slice(0, 4),
                        })
                      }
                      className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 font-mono text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                    />
                  </div>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Category
                  </label>
                  <select
                    value={debtForm.category}
                    onChange={(e) =>
                      setDebtForm({ ...debtForm, category: e.target.value as DebtCategory })
                    }
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  >
                    {DEBT_CATEGORIES.map((cat) => (
                      <option key={cat} value={cat}>
                        {DEBT_CATEGORY_LABELS[cat]}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Current Balance ($)
                  </label>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    required
                    value={debtForm.balance}
                    onChange={(e) => setDebtForm({ ...debtForm, balance: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    APR (%)
                  </label>
                  <input
                    type="number"
                    step="0.001"
                    min="0"
                    max="999.999"
                    required
                    placeholder="21.99"
                    value={debtForm.apr}
                    onChange={(e) => setDebtForm({ ...debtForm, apr: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Min Monthly Payment ($)
                  </label>
                  <input
                    type="number"
                    step="0.01"
                    min="0"
                    required
                    value={debtForm.min_payment}
                    onChange={(e) => setDebtForm({ ...debtForm, min_payment: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Monthly Due Day (1–31)
                  </label>
                  <input
                    type="number"
                    min="1"
                    max="31"
                    required
                    value={debtForm.due_day}
                    onChange={(e) => setDebtForm({ ...debtForm, due_day: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                {debtForm.category === "mortgage" ? (
                  <div>
                    <label
                      htmlFor="debt-original-balance"
                      className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                    >
                      Original Balance (Optional $)
                    </label>
                    <input
                      id="debt-original-balance"
                      type="number"
                      step="0.01"
                      min="0"
                      placeholder="e.g., 350000"
                      value={debtForm.original_balance}
                      onChange={(e) =>
                        setDebtForm({ ...debtForm, original_balance: e.target.value })
                      }
                      className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                    />
                  </div>
                ) : (
                  <div>
                    <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                      Credit Limit (Optional $)
                    </label>
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      placeholder="e.g., 10000"
                      value={debtForm.credit_limit}
                      onChange={(e) => setDebtForm({ ...debtForm, credit_limit: e.target.value })}
                      className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                    />
                  </div>
                )}

                <div className="sm:col-span-2">
                  <div className="mb-1 flex items-center justify-between">
                    <label
                      htmlFor="debt-notes"
                      className="block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                    >
                      Notes (Optional)
                    </label>
                    {debtForm.notes.length > 0 && (
                      <span className="text-[11px] text-slate-400 tabular-nums">
                        {debtForm.notes.length}/1000
                      </span>
                    )}
                  </div>
                  <textarea
                    id="debt-notes"
                    rows={2}
                    maxLength={1000}
                    placeholder="e.g., 0% promo APR ends Nov 2026, autopay enabled"
                    value={debtForm.notes}
                    onChange={(e) => setDebtForm({ ...debtForm, notes: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>
              </div>

              {editingDebt && (
                <label className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-300">
                  <input
                    type="checkbox"
                    checked={debtForm.is_active}
                    onChange={(e) => setDebtForm({ ...debtForm, is_active: e.target.checked })}
                    className="h-4 w-4 rounded accent-emerald-600"
                  />
                  Account is active
                </label>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setDebtModalOpen(false)}
                  className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingDebt}
                  className="rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                >
                  {savingDebt ? "Saving..." : editingDebt ? "Save Changes" : "Create Debt"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Log Payment Modal */}
      {logPaymentDebt && (
        <LogPaymentModal
          debt={logPaymentDebt}
          onClose={() => setLogPaymentDebt(null)}
          onSuccess={(payment) => {
            setStatusMsg(
              `Logged ${formatCurrency(payment.amount)} payment toward ${formatAccountLabel(logPaymentDebt)}.`
            );
            setLogPaymentDebt(null);
            void loadDebts();
          }}
        />
      )}

      {/* Log Interest / Charge / Adjustment Modal */}
      {logChargeDebt && (
        <LogChargeModal
          debt={logChargeDebt}
          onClose={() => setLogChargeDebt(null)}
          onSuccess={(entry) => {
            const label = DEBT_ENTRY_TYPE_LABELS[entry.entry_type] ?? "Charge";
            setStatusMsg(
              `Logged ${label.toLowerCase()} of ${formatCurrency(Math.abs(entry.amount))} on ${formatAccountLabel(logChargeDebt)}.`
            );
            setLogChargeDebt(null);
            void loadDebts();
          }}
        />
      )}

      {/* Reconcile Statement Balance Modal */}
      {reconcileDebt && (
        <ReconcileBalanceModal
          debt={reconcileDebt}
          onClose={() => setReconcileDebt(null)}
          onSuccess={(entry) => {
            const label = DEBT_ENTRY_TYPE_LABELS[entry.entry_type] ?? "Entry";
            setStatusMsg(
              `Reconciled ${formatAccountLabel(reconcileDebt)} with a ${label.toLowerCase()} of ${formatCurrency(Math.abs(entry.amount))}.`
            );
            setReconcileDebt(null);
            void loadDebts();
          }}
        />
      )}

      {/* Payment & Balance History Modal (Edit & Delete Entries) */}
      {historyDebt && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="payment-history-title"
        >
          <div className="flex max-h-[85vh] w-full max-w-2xl flex-col rounded-2xl border border-slate-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4 dark:border-slate-800">
              <div>
                <h2
                  id="payment-history-title"
                  className="text-lg font-semibold text-slate-900 dark:text-white"
                >
                  Payment &amp; Balance History — {formatAccountLabel(historyDebt)}
                </h2>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Current balance {formatCurrency(historyDebt.balance)} · Edit or delete entries to
                  reconcile automatically
                </p>
              </div>
              <button
                type="button"
                onClick={() => setHistoryDebt(null)}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-6">
              {loadingPayments ? (
                <p className="py-8 text-center text-sm text-slate-500 dark:text-slate-400">
                  Loading history...
                </p>
              ) : payments.length === 0 ? (
                <p className="py-8 text-center text-sm text-slate-500 dark:text-slate-400">
                  No payments, charges, or adjustments logged for this account yet.
                </p>
              ) : (
                <ul className="divide-y divide-slate-200 dark:divide-slate-800">
                  {payments.map((payment) => {
                    const isEditing = editingPaymentId === payment.id;
                    const isBusy = savingPaymentId === payment.id;
                    const entryType: DebtEntryType = payment.entry_type ?? "payment";
                    const isPaymentEntry = entryType === "payment";
                    const isMortgageHistory = historyDebt.category === "mortgage";
                    const hasBreakdown =
                      isPaymentEntry &&
                      (payment.principal_amount != null ||
                        payment.interest_amount != null ||
                        payment.escrow_amount != null);
                    const showEscrowBadge =
                      isMortgageHistory || (payment.escrow_amount ?? 0) > 0;

                    const badgeStyle =
                      entryType === "payment"
                        ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                        : entryType === "interest_charge"
                          ? "bg-amber-500/15 text-amber-800 dark:text-amber-300"
                          : entryType === "fee"
                            ? "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                            : "bg-sky-500/15 text-sky-700 dark:text-sky-300";

                    const amountColor =
                      entryType === "payment"
                        ? "text-emerald-600 dark:text-emerald-400"
                        : entryType === "adjustment" && payment.amount < 0
                          ? "text-sky-600 dark:text-sky-400"
                          : "text-rose-600 dark:text-rose-400";

                    const formattedSignedAmount =
                      entryType === "payment"
                        ? `−${formatCurrency(payment.amount)}`
                        : payment.amount >= 0
                          ? `+${formatCurrency(payment.amount)}`
                          : `−${formatCurrency(Math.abs(payment.amount))}`;

                    return (
                      <li key={payment.id} className="py-3 first:pt-0 last:pb-0">
                        {isEditing ? (
                          <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-950/60">
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div className="flex items-center gap-2">
                                <label className="text-[11px] font-medium uppercase text-slate-500">
                                  Type
                                </label>
                                <select
                                  value={editPayEntryType}
                                  onChange={(e) => {
                                    const nextType = e.target.value as DebtEntryType;
                                    setEditPayEntryType(nextType);
                                    if (nextType !== "payment") {
                                      setEditPayHasBreakdown(false);
                                    } else if (isMortgageHistory) {
                                      setEditPayHasBreakdown(true);
                                    }
                                  }}
                                  className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs font-medium text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                                >
                                  {DEBT_ENTRY_TYPES.map((t) => (
                                    <option key={t} value={t}>
                                      {DEBT_ENTRY_TYPE_LABELS[t]}
                                    </option>
                                  ))}
                                </select>
                              </div>

                              <div className="flex items-center gap-2">
                                {editPayEntryType === "payment" && (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      if (editPayHasBreakdown) {
                                        const total =
                                          (Number.parseFloat(editPayPrincipal) || 0) +
                                          (Number.parseFloat(editPayInterest) || 0) +
                                          (isMortgageHistory
                                            ? Number.parseFloat(editPayEscrow) || 0
                                            : 0);
                                        if (total > 0) setEditPayAmount(total.toFixed(2));
                                        setEditPayHasBreakdown(false);
                                      } else {
                                        const amt =
                                          Number.parseFloat(editPayAmount) || payment.amount;
                                        if (!editPayPrincipal && !editPayInterest) {
                                          setEditPayPrincipal(amt.toFixed(2));
                                          setEditPayInterest("0.00");
                                          setEditPayEscrow("0.00");
                                        }
                                        setEditPayHasBreakdown(true);
                                      }
                                    }}
                                    className="text-xs font-medium text-sky-600 hover:underline dark:text-sky-400"
                                  >
                                    {editPayHasBreakdown ? "Clear P/I Split" : "Add P/I Split"}
                                  </button>
                                )}
                                {(editPayEntryType === "payment" ||
                                  editPayEntryType === "interest_charge") &&
                                  historyDebt.apr > 0 && (
                                    <button
                                      type="button"
                                      onClick={() => handleEstimateEditFromApr(payment)}
                                      className="inline-flex items-center gap-1 text-xs font-medium text-emerald-600 hover:underline dark:text-emerald-400"
                                    >
                                      <Calculator className="h-3 w-3" />
                                      Estimate from APR
                                    </button>
                                  )}
                              </div>
                            </div>

                            {editPayEntryType === "payment" && editPayHasBreakdown ? (
                              <div className="space-y-2.5">
                                <div
                                  className={`grid gap-3 ${
                                    isMortgageHistory ? "sm:grid-cols-3" : "sm:grid-cols-2"
                                  }`}
                                >
                                  <div>
                                    <label className="mb-1 block text-[11px] font-medium uppercase text-slate-500">
                                      Principal ($)
                                    </label>
                                    <input
                                      type="number"
                                      step="0.01"
                                      min="0"
                                      value={editPayPrincipal}
                                      onChange={(e) => setEditPayPrincipal(e.target.value)}
                                      className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm tabular-nums text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                                    />
                                  </div>
                                  <div>
                                    <label className="mb-1 block text-[11px] font-medium uppercase text-slate-500">
                                      Interest ($)
                                    </label>
                                    <input
                                      type="number"
                                      step="0.01"
                                      min="0"
                                      value={editPayInterest}
                                      onChange={(e) => setEditPayInterest(e.target.value)}
                                      className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm tabular-nums text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                                    />
                                  </div>
                                  {isMortgageHistory && (
                                    <div>
                                      <label className="mb-1 block text-[11px] font-medium uppercase text-slate-500">
                                        Escrow ($)
                                      </label>
                                      <input
                                        type="number"
                                        step="0.01"
                                        min="0"
                                        value={editPayEscrow}
                                        onChange={(e) => setEditPayEscrow(e.target.value)}
                                        className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm tabular-nums text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                                      />
                                    </div>
                                  )}
                                </div>
                                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                                  <span className="text-slate-500 dark:text-slate-400">
                                    Only Principal adjusts the debt balance.
                                  </span>
                                  <span className="font-semibold tabular-nums text-slate-900 dark:text-white">
                                    Total:{" "}
                                    {formatCurrency(
                                      (Number.parseFloat(editPayPrincipal) || 0) +
                                        (Number.parseFloat(editPayInterest) || 0) +
                                        (isMortgageHistory
                                          ? Number.parseFloat(editPayEscrow) || 0
                                          : 0)
                                    )}
                                  </span>
                                </div>
                                <div>
                                  <label className="mb-1 block text-[11px] font-medium uppercase text-slate-500">
                                    Date
                                  </label>
                                  <input
                                    type="date"
                                    value={editPayDate}
                                    onChange={(e) => setEditPayDate(e.target.value)}
                                    className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                                  />
                                </div>
                              </div>
                            ) : (
                              <div className="grid gap-3 sm:grid-cols-2">
                                <div>
                                  <label className="mb-1 block text-[11px] font-medium uppercase text-slate-500">
                                    Amount ($)
                                  </label>
                                  <input
                                    type="number"
                                    step="0.01"
                                    min={editPayEntryType === "adjustment" ? undefined : "0.01"}
                                    value={editPayAmount}
                                    onChange={(e) => setEditPayAmount(e.target.value)}
                                    className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm tabular-nums text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                                  />
                                </div>
                                <div>
                                  <label className="mb-1 block text-[11px] font-medium uppercase text-slate-500">
                                    Date
                                  </label>
                                  <input
                                    type="date"
                                    value={editPayDate}
                                    onChange={(e) => setEditPayDate(e.target.value)}
                                    className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                                  />
                                </div>
                              </div>
                            )}
                            <div>
                              <label className="mb-1 block text-[11px] font-medium uppercase text-slate-500">
                                Note
                              </label>
                              <input
                                type="text"
                                value={editPayNote}
                                onChange={(e) => setEditPayNote(e.target.value)}
                                className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                              />
                            </div>
                            <div className="flex justify-end gap-2">
                              <button
                                type="button"
                                onClick={() => setEditingPaymentId(null)}
                                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                              >
                                Cancel
                              </button>
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => void handleSavePaymentEdit(payment.id)}
                                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                              >
                                <Check className="h-3.5 w-3.5" />
                                {isBusy ? "Saving..." : "Save"}
                              </button>
                            </div>
                          </div>
                        ) : (
                          <div className="flex items-center justify-between gap-3">
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-2">
                                <span
                                  className={`text-sm font-semibold tabular-nums ${amountColor}`}
                                >
                                  {formattedSignedAmount}
                                </span>
                                <span
                                  className={`rounded-md px-1.5 py-0.5 text-[10px] font-semibold ${badgeStyle}`}
                                >
                                  {DEBT_ENTRY_TYPE_LABELS[entryType]}
                                </span>
                                <span className="text-xs text-slate-500 dark:text-slate-400">
                                  on {formatDate(payment.payment_date)}
                                </span>
                              </div>
                              {hasBreakdown && (
                                <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] font-medium tabular-nums">
                                  <span className="rounded-md bg-emerald-500/10 px-1.5 py-0.5 text-emerald-700 dark:text-emerald-300">
                                    Principal {formatCurrency(payment.principal_amount ?? 0)}
                                  </span>
                                  <span className="rounded-md bg-amber-500/10 px-1.5 py-0.5 text-amber-700 dark:text-amber-300">
                                    Interest {formatCurrency(payment.interest_amount ?? 0)}
                                  </span>
                                  {showEscrowBadge && (
                                    <span className="rounded-md bg-sky-500/10 px-1.5 py-0.5 text-sky-700 dark:text-sky-300">
                                      Escrow {formatCurrency(payment.escrow_amount ?? 0)}
                                    </span>
                                  )}
                                </div>
                              )}
                              {payment.note && (
                                <p className="mt-0.5 truncate text-xs text-slate-600 dark:text-slate-300">
                                  {payment.note}
                                </p>
                              )}
                            </div>

                            <div className="flex shrink-0 items-center gap-1.5">
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => startEditPayment(payment)}
                                aria-label="Edit entry"
                                className="rounded-lg border border-slate-200 p-1.5 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                              >
                                <Edit3 className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => void handleDeletePayment(payment.id)}
                                aria-label="Delete entry"
                                className="rounded-lg border border-rose-200 p-1.5 text-rose-600 hover:bg-rose-50 dark:border-rose-500/30 dark:text-rose-400 dark:hover:bg-rose-950/60"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </div>
                        )}
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
