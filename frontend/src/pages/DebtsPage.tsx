import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Calculator,
  Calendar,
  CalendarClock,
  CalendarSync,
  Check,
  CreditCard,
  DollarSign,
  Edit3,
  History,
  Landmark,
  LayoutGrid,
  Plus,
  Power,
  Scale,
  Table,
  Target,
  Trash2,
  TrendingUp,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type { NavSection } from "../components/Layout";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { LogChargeModal } from "../components/LogChargeModal";
import { useCanWrite } from "../contexts/AuthRoleContext";
import { useModalBehavior } from "../hooks/useModalBehavior";
import { LogPaymentModal } from "../components/LogPaymentModal";
import { ReconcileBalanceModal } from "../components/ReconcileBalanceModal";
import {
  ScheduleDebtPaymentModal,
  type DebtScheduleModalTab,
} from "../components/ScheduleDebtPaymentModal";
import type {
  AssetAccountResponse,
  DebtAccountCreate,
  DebtAccountResponse,
  DebtCategory,
  DebtEntryType,
  DebtPaymentResponse,
  DebtSummaryResponse,
  ScheduledCashflowResponse,
  ScheduledDebtChargeResponse,
} from "../types/api";
import {
  DEBT_SORT_DEFAULT_DIRECTIONS,
  DEBT_TABLE_SORT_STORAGE_KEY,
  DEFAULT_DEBT_TABLE_SORT,
  getNextDebtSort,
  parseStoredDebtSort,
  sortDebts,
  type DebtSortKey,
  type DebtSortState,
} from "../utils/debtSort";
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
import {
  MAX_APR,
  MAX_MONETARY_AMOUNT,
  MAX_NOTE_LENGTH,
  MAX_TITLE_LENGTH,
  isValidIsoDate,
  roundMoney,
  toCents,
} from "../utils/validation";

interface DebtsPageProps {
  onNavigate?: (section: NavSection) => void;
}

type DebtsViewMode = "cards" | "table";

const DEBTS_VIEW_MODE_STORAGE_KEY = "dct-debts-view";

function getInitialDebtsViewMode(): DebtsViewMode {
  if (typeof window === "undefined") {
    return "cards";
  }
  try {
    const stored = window.localStorage.getItem(DEBTS_VIEW_MODE_STORAGE_KEY);
    return stored === "table" ? "table" : "cards";
  } catch {
    return "cards";
  }
}

function getInitialDebtTableSort(): DebtSortState {
  if (typeof window === "undefined") {
    return DEFAULT_DEBT_TABLE_SORT;
  }
  try {
    return parseStoredDebtSort(window.localStorage.getItem(DEBT_TABLE_SORT_STORAGE_KEY));
  } catch {
    return DEFAULT_DEBT_TABLE_SORT;
  }
}

const DEBT_TABLE_COLUMNS: ReadonlyArray<{
  key: DebtSortKey;
  label: string;
  align: "left" | "right";
  thClassName: string;
}> = [
  {
    key: "account",
    label: "Account",
    align: "left",
    thClassName: "w-full min-w-[140px] lg:min-w-0 px-2.5 py-1.5",
  },
  {
    key: "balance",
    label: "Balance",
    align: "right",
    thClassName: "w-px whitespace-nowrap px-2 py-1.5 text-right",
  },
  {
    key: "apr",
    label: "APR",
    align: "right",
    thClassName: "w-px whitespace-nowrap px-2 py-1.5 text-right",
  },
  {
    key: "min_payment",
    label: "Min $",
    align: "right",
    thClassName: "w-px whitespace-nowrap px-2 py-1.5 text-right",
  },
  {
    key: "due_day",
    label: "Due",
    align: "left",
    thClassName: "w-px whitespace-nowrap px-2 py-1.5",
  },
  {
    key: "last_transaction_date",
    label: "Last Update",
    align: "left",
    thClassName: "w-px whitespace-nowrap px-2 py-1.5",
  },
];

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
  const [assets, setAssets] = useState<AssetAccountResponse[]>([]);
  const [cashflows, setCashflows] = useState<ScheduledCashflowResponse[]>([]);
  const [debtCharges, setDebtCharges] = useState<ScheduledDebtChargeResponse[]>([]);
  const [summary, setSummary] = useState<DebtSummaryResponse | null>(null);
  const [includeInactive, setIncludeInactive] = useState(false);
  const [categoryFilter, setCategoryFilter] = useState<DebtCategory | "all">("all");
  const [viewMode, setViewMode] = useState<DebtsViewMode>(getInitialDebtsViewMode);
  const [tableSort, setTableSort] = useState<DebtSortState>(getInitialDebtTableSort);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [auxLoadFailed, setAuxLoadFailed] = useState<{
    summary: boolean;
    cashflows: boolean;
    charges: boolean;
    assets: boolean;
  }>({ summary: false, cashflows: false, charges: false, assets: false });

  // Debt Add/Edit modal state
  const [debtModalOpen, setDebtModalOpen] = useState(false);
  const [editingDebt, setEditingDebt] = useState<DebtAccountResponse | null>(null);
  const [debtForm, setDebtForm] = useState<DebtFormState>(EMPTY_DEBT_FORM);
  const [debtModalError, setDebtModalError] = useState<string | null>(null);
  const canWrite = useCanWrite();
  const [savingDebt, setSavingDebt] = useState(false);
  const [deletingDebt, setDeletingDebt] = useState(false);
  const [pendingDeleteDebt, setPendingDeleteDebt] = useState<DebtAccountResponse | null>(null);

  // Log Payment, Charge, Reconcile, and Schedule Payment modal state
  const [logPaymentDebt, setLogPaymentDebt] = useState<DebtAccountResponse | null>(null);
  const [logChargeDebt, setLogChargeDebt] = useState<DebtAccountResponse | null>(null);
  const [reconcileDebt, setReconcileDebt] = useState<DebtAccountResponse | null>(null);
  const [scheduleDebt, setScheduleDebt] = useState<DebtAccountResponse | null>(null);
  const [scheduleModalTab, setScheduleModalTab] = useState<DebtScheduleModalTab>("payments");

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
  const [historyModalError, setHistoryModalError] = useState<string | null>(null);
  const [savingPaymentId, setSavingPaymentId] = useState<number | null>(null);
  const [pendingDeletePayment, setPendingDeletePayment] = useState<DebtPaymentResponse | null>(null);

  useModalBehavior(
    debtModalOpen,
    () => {
      setDebtModalOpen(false);
      setDebtModalError(null);
    },
    savingDebt || deletingDebt || pendingDeleteDebt !== null
  );

  useModalBehavior(
    historyDebt !== null,
    () => {
      setHistoryDebt(null);
      setHistoryModalError(null);
      setEditingPaymentId(null);
    },
    savingPaymentId !== null || pendingDeletePayment !== null
  );

  const loadDebts = useCallback(async (silent = false) => {
    if (!silent) {
      setLoading(true);
    }
    setErrorMsg(null);
    try {
      const [listRes, sumRes, cashflowsRes, chargesRes, assetsRes] = await Promise.allSettled([
        api.listDebts(includeInactive),
        api.getDebtSummary(),
        api.listCashflows(true),
        api.listDebtCharges(true),
        api.listAssets(),
      ]);

      const settled = [listRes, sumRes, cashflowsRes, chargesRes, assetsRes];
      for (const result of settled) {
        if (
          result.status === "rejected" &&
          result.reason instanceof ApiError &&
          (result.reason.status === 401 || result.reason.status === 403)
        ) {
          throw result.reason;
        }
      }

      if (listRes.status === "rejected") {
        throw listRes.reason;
      }

      const list = listRes.value;
      const nextAuxFailed = {
        summary: sumRes.status === "rejected",
        cashflows: cashflowsRes.status === "rejected",
        charges: chargesRes.status === "rejected",
        assets: assetsRes.status === "rejected",
      };

      setDebts(list);
      setSummary(sumRes.status === "fulfilled" ? sumRes.value : null);
      setCashflows(cashflowsRes.status === "fulfilled" ? cashflowsRes.value : []);
      setDebtCharges(chargesRes.status === "fulfilled" ? chargesRes.value : []);
      setAssets(assetsRes.status === "fulfilled" ? assetsRes.value : []);
      setAuxLoadFailed(nextAuxFailed);

      setHistoryDebt((prev) =>
        prev ? (list.find((d) => d.id === prev.id) ?? prev) : null
      );
      setScheduleDebt((prev) =>
        prev ? (list.find((d) => d.id === prev.id) ?? prev) : null
      );
      setReconcileDebt((prev) =>
        prev ? (list.find((d) => d.id === prev.id) ?? prev) : null
      );
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to load debt accounts.");
    } finally {
      if (!silent) {
        setLoading(false);
      }
    }
  }, [includeInactive]);

  useEffect(() => {
    void loadDebts();
  }, [loadDebts]);

  const assetsById = useMemo(() => new Map(assets.map((a) => [a.id, a])), [assets]);

  const allScheduledPaymentsByDebt = useMemo(() => {
    const map = new Map<number, ScheduledCashflowResponse[]>();
    for (const cf of cashflows) {
      if (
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
  }, [cashflows]);

  const scheduledPaymentsByDebt = useMemo(() => {
    const map = new Map<number, ScheduledCashflowResponse[]>();
    for (const [debtId, list] of allScheduledPaymentsByDebt.entries()) {
      const activeOnly = list.filter((cf) => cf.is_active);
      if (activeOnly.length > 0) {
        map.set(debtId, activeOnly);
      }
    }
    return map;
  }, [allScheduledPaymentsByDebt]);

  const allScheduledChargesByDebt = useMemo(() => {
    const map = new Map<number, ScheduledDebtChargeResponse[]>();
    for (const charge of debtCharges) {
      const existing = map.get(charge.debt_account_id);
      if (existing) {
        existing.push(charge);
      } else {
        map.set(charge.debt_account_id, [charge]);
      }
    }
    return map;
  }, [debtCharges]);

  const activeScheduledChargesByDebt = useMemo(() => {
    const map = new Map<number, ScheduledDebtChargeResponse[]>();
    for (const [debtId, list] of allScheduledChargesByDebt.entries()) {
      const activeOnly = list.filter((c) => c.is_active);
      if (activeOnly.length > 0) {
        map.set(debtId, activeOnly);
      }
    }
    return map;
  }, [allScheduledChargesByDebt]);

  const activeDebts = useMemo(() => debts.filter((d) => d.is_active), [debts]);

  const filteredDebts = useMemo(() => {
    if (categoryFilter === "all") return debts;
    return debts.filter((d) => d.category === categoryFilter);
  }, [debts, categoryFilter]);

  const sortedTableDebts = useMemo(
    () => sortDebts(filteredDebts, tableSort),
    [filteredDebts, tableSort]
  );

  const computedStats = useMemo(() => {
    const totalBalance = activeDebts.reduce((s, d) => s + d.balance, 0);
    const totalMinPayment = activeDebts.reduce(
      (s, d) => s + (d.balance > 0 ? d.min_payment : 0),
      0
    );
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

    const totalEstimatedMonthlyCharges = activeDebts.reduce(
      (s, d) => s + (d.estimated_monthly_charge ?? 0),
      0
    );

    return {
      totalBalance: summary?.total_debt ?? totalBalance,
      totalMinPayment:
        summary?.total_monthly_minimums ?? summary?.total_min_monthly_payment ?? totalMinPayment,
      weightedApr: summary?.weighted_avg_apr ?? weightedApr,
      activeCount: summary?.active_debt_count ?? activeDebts.length,
      utilization: summary?.credit_utilization_pct ?? utilization,
      estimatedMonthlyCharges:
        summary?.estimated_monthly_debt_charges ?? totalEstimatedMonthlyCharges,
    };
  }, [activeDebts, summary]);

  function handleChangeViewMode(nextMode: DebtsViewMode) {
    setViewMode(nextMode);
    try {
      if (typeof window !== "undefined") {
        window.localStorage.setItem(DEBTS_VIEW_MODE_STORAGE_KEY, nextMode);
      }
    } catch {
      // Ignore storage access or quota errors.
    }
  }

  function handleSortTable(clickedKey: DebtSortKey) {
    setTableSort((prev) => {
      const nextSort = getNextDebtSort(prev, clickedKey);
      try {
        if (typeof window !== "undefined") {
          window.localStorage.setItem(DEBT_TABLE_SORT_STORAGE_KEY, JSON.stringify(nextSort));
        }
      } catch {
        // Ignore storage access or quota errors.
      }
      return nextSort;
    });
  }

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
    const cleanedName = debtForm.name.trim();
    const cleanedLast4 = debtForm.account_last4.trim();
    const cleanedNotes = debtForm.notes.trim();

    if (!cleanedName) {
      setDebtModalError("Account name is required.");
      setSavingDebt(false);
      return;
    }
    if (cleanedName.length > MAX_TITLE_LENGTH) {
      setDebtModalError(`Account name must be ${MAX_TITLE_LENGTH} characters or fewer.`);
      setSavingDebt(false);
      return;
    }
    if (cleanedNotes.length > MAX_NOTE_LENGTH) {
      setDebtModalError(`Notes must be ${MAX_NOTE_LENGTH} characters or fewer.`);
      setSavingDebt(false);
      return;
    }

    if (cleanedLast4 && !ACCOUNT_LAST4_REGEX.test(cleanedLast4)) {
      setDebtModalError("Last 4 digits must be exactly 4 numeric digits (0-9).");
      setSavingDebt(false);
      return;
    }

    if (
      originalBalance !== null &&
      (!Number.isFinite(originalBalance) ||
        originalBalance < 0 ||
        originalBalance > MAX_MONETARY_AMOUNT)
    ) {
      setDebtModalError(
        "Original balance must be a valid amount between $0.00 and $999,999,999.99."
      );
      setSavingDebt(false);
      return;
    }

    if (
      creditLimit !== null &&
      (!Number.isFinite(creditLimit) || creditLimit < 0 || creditLimit > MAX_MONETARY_AMOUNT)
    ) {
      setDebtModalError(
        "Credit limit must be a valid amount between $0.00 and $999,999,999.99."
      );
      setSavingDebt(false);
      return;
    }

    if (
      !Number.isFinite(balance) ||
      balance < 0 ||
      balance > MAX_MONETARY_AMOUNT ||
      !Number.isFinite(minPayment) ||
      minPayment < 0 ||
      minPayment > MAX_MONETARY_AMOUNT
    ) {
      setDebtModalError(
        "Balance and minimum payment must be valid amounts between $0.00 and $999,999,999.99."
      );
      setSavingDebt(false);
      return;
    }

    if (!Number.isFinite(apr) || apr < 0 || apr > MAX_APR) {
      setDebtModalError(`APR must be between 0% and ${MAX_APR}%.`);
      setSavingDebt(false);
      return;
    }

    if (!Number.isInteger(dueDay) || dueDay < 1 || dueDay > 31) {
      setDebtModalError("Monthly due day must be a whole number between 1 and 31.");
      setSavingDebt(false);
      return;
    }

    const payload: DebtAccountCreate = {
      name: cleanedName,
      category: debtForm.category,
      account_last4: cleanedLast4 || null,
      notes: cleanedNotes || null,
      balance: roundMoney(balance),
      original_balance: originalBalance !== null ? roundMoney(originalBalance) : null,
      apr: Number(apr.toFixed(3)),
      min_payment: roundMoney(minPayment),
      due_day: dueDay,
      credit_limit: creditLimit !== null ? roundMoney(creditLimit) : null,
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
      setStatusMsg(
        editingDebt
          ? editingDebt.is_active !== saved.is_active
            ? saved.is_active
              ? `Enabled "${label}" and saved changes.`
              : `Disabled "${label}" and saved changes.`
            : `Updated "${label}".`
          : `Added "${label}".`
      );
      setEditingDebt(null);
      setDebtModalOpen(false);
      await loadDebts();
    } catch (err) {
      setDebtModalError(err instanceof ApiError ? err.message : "Failed to save debt account.");
    } finally {
      setSavingDebt(false);
    }
  }

  async function confirmDeleteDebt() {
    if (!pendingDeleteDebt || !canWrite) return;
    const debt = pendingDeleteDebt;
    const label = formatAccountLabel(debt);
    setDeletingDebt(true);
    setDebtModalError(null);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await api.deleteDebt(debt.id);
      setPendingDeleteDebt(null);
      setDebtModalOpen(false);
      setEditingDebt(null);
      setHistoryDebt((prev) => (prev?.id === debt.id ? null : prev));
      setScheduleDebt((prev) => (prev?.id === debt.id ? null : prev));
      setStatusMsg(`Deleted "${label}".`);
      await loadDebts();
    } catch (err) {
      setPendingDeleteDebt(null);
      setDebtModalError(
        err instanceof ApiError ? err.message : "Failed to delete debt account."
      );
    } finally {
      setDeletingDebt(false);
    }
  }

  async function openHistoryModal(debt: DebtAccountResponse) {
    setHistoryDebt(debt);
    setEditingPaymentId(null);
    setHistoryModalError(null);
    setLoadingPayments(true);
    try {
      const list = await api.listDebtPayments(debt.id);
      setPayments(list);
    } catch (err) {
      setHistoryModalError(
        err instanceof ApiError ? err.message : "Failed to load payment history."
      );
      setPayments([]);
    } finally {
      setLoadingPayments(false);
    }
  }

  function startEditPayment(payment: DebtPaymentResponse) {
    setHistoryModalError(null);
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
    setHistoryModalError(null);

    if (!isValidIsoDate(editPayDate)) {
      setHistoryModalError("Please select a valid date (YYYY-MM-DD).");
      return;
    }

    const cleanedNote = editPayNote.trim();
    if (cleanedNote.length > MAX_NOTE_LENGTH) {
      setHistoryModalError(`Note must be ${MAX_NOTE_LENGTH} characters or fewer.`);
      return;
    }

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
        e < 0 ||
        p > MAX_MONETARY_AMOUNT ||
        i > MAX_MONETARY_AMOUNT ||
        e > MAX_MONETARY_AMOUNT
      ) {
        setHistoryModalError(
          isMortgage
            ? "Principal, Interest, and Escrow must be valid amounts between $0.00 and $999,999,999.99."
            : "Principal and Interest must be valid amounts between $0.00 and $999,999,999.99."
        );
        return;
      }
      const pRounded = roundMoney(p);
      const iRounded = roundMoney(i);
      const eRounded = isMortgage ? roundMoney(e) : 0;
      const totalCents = toCents(pRounded) + toCents(iRounded) + toCents(eRounded);
      const totalRounded = totalCents / 100;
      if (totalRounded <= 0) {
        setHistoryModalError("Total payment must be at least $0.01.");
        return;
      }
      if (totalRounded > MAX_MONETARY_AMOUNT) {
        setHistoryModalError("Total payment cannot exceed $999,999,999.99.");
        return;
      }
      amountToSave = totalRounded;
      breakdownPayload = isMortgage
        ? {
            principal_amount: pRounded,
            interest_amount: iRounded,
            escrow_amount: eRounded,
          }
        : {
            principal_amount: pRounded,
            interest_amount: iRounded,
            escrow_amount: 0,
          };
    } else {
      const parsedAmount = Number.parseFloat(editPayAmount);
      if (!Number.isFinite(parsedAmount) || Math.abs(parsedAmount) > MAX_MONETARY_AMOUNT) {
        setHistoryModalError("Enter a valid dollar amount up to $999,999,999.99.");
        return;
      }
      const roundedAmount = roundMoney(parsedAmount);
      if (Math.abs(roundedAmount) > MAX_MONETARY_AMOUNT) {
        setHistoryModalError("Enter a valid dollar amount up to $999,999,999.99.");
        return;
      }
      if (editPayEntryType === "adjustment") {
        if (roundedAmount === 0) {
          setHistoryModalError("Adjustment amount must be non-zero (at least ±$0.01).");
          return;
        }
      } else if (roundedAmount <= 0) {
        setHistoryModalError("Amount must be at least $0.01.");
        return;
      }
      amountToSave = roundedAmount;
      if (editPayHadInitialBreakdown) {
        breakdownPayload = {
          principal_amount: null,
          interest_amount: null,
          escrow_amount: null,
        };
      }
    }

    setSavingPaymentId(paymentId);
    setHistoryModalError(null);
    setErrorMsg(null);
    try {
      await api.updatePayment(paymentId, {
        entry_type: editPayEntryType,
        amount: amountToSave,
        ...breakdownPayload,
        payment_date: editPayDate,
        note: cleanedNote ? cleanedNote : null,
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
      setHistoryModalError(err instanceof ApiError ? err.message : "Failed to update entry.");
    } finally {
      setSavingPaymentId(null);
    }
  }

  async function confirmDeletePayment() {
    if (!pendingDeletePayment || !canWrite) return;
    const payment = pendingDeletePayment;
    const hasLinkedBank = payment.source_asset_id != null;
    setSavingPaymentId(payment.id);
    setHistoryModalError(null);
    setErrorMsg(null);
    try {
      await api.deletePayment(payment.id);
      setPendingDeletePayment(null);
      if (historyDebt) {
        const [updatedPayments] = await Promise.all([
          api.listDebtPayments(historyDebt.id),
          loadDebts(),
        ]);
        setPayments(updatedPayments);
      }
      setStatusMsg(
        hasLinkedBank
          ? "Entry deleted and debt & bank balances adjusted."
          : "Entry deleted and balance adjusted."
      );
    } catch (err) {
      setPendingDeletePayment(null);
      setHistoryModalError(err instanceof ApiError ? err.message : "Failed to delete entry.");
    } finally {
      setSavingPaymentId(null);
    }
  }

  const auxFailureLabels = useMemo(() => {
    const labels: string[] = [];
    if (auxLoadFailed.summary) labels.push("summary totals");
    if (auxLoadFailed.cashflows) labels.push("scheduled payments");
    if (auxLoadFailed.charges) labels.push("estimated charges");
    if (auxLoadFailed.assets) labels.push("bank accounts");
    return labels;
  }, [auxLoadFailed]);

  const schedulesActionBlocked =
    auxLoadFailed.cashflows || auxLoadFailed.charges || auxLoadFailed.assets;
  const reconcileActionBlocked = auxLoadFailed.charges;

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

          {canWrite && (
            <button
              type="button"
              onClick={openCreateModal}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
            >
              <Plus className="h-4 w-4" />
              Add Debt
            </button>
          )}
        </div>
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
      {auxFailureLabels.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/40 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/50 dark:text-amber-200">
          <span>
            Some supporting data could not be loaded ({auxFailureLabels.join(", ")}). Scheduling
            and reconciliation actions tied to incomplete data are paused until reload.
          </span>
          <button
            type="button"
            onClick={() => void loadDebts()}
            className="shrink-0 rounded-lg border border-amber-500/40 bg-white px-3 py-1 text-xs font-semibold text-amber-900 transition hover:bg-amber-100 dark:bg-slate-900 dark:text-amber-200 dark:hover:bg-amber-950/60"
          >
            Retry
          </button>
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

      {/* Summary Strip */}
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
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
            Est. Debt Spend
          </p>
          <p className="mt-1.5 text-xl font-bold text-violet-600 tabular-nums dark:text-violet-400">
            {formatCurrency(computedStats.estimatedMonthlyCharges)}
            <span className="text-xs font-medium text-slate-400 dark:text-slate-500">/mo</span>
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            {formatCurrency(computedStats.estimatedMonthlyCharges * 12)} / 12 mo projected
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

            <div className="flex flex-wrap items-center gap-3">
              <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
                <input
                  type="checkbox"
                  checked={includeInactive}
                  onChange={(e) => setIncludeInactive(e.target.checked)}
                  className="h-4 w-4 rounded border-slate-300 accent-emerald-600 dark:border-slate-700"
                />
                Show deactivated accounts
              </label>

              <div
                role="group"
                aria-label="Debt display view"
                className="inline-flex items-center rounded-xl border border-slate-200 bg-slate-100 p-0.5 dark:border-slate-800 dark:bg-slate-950"
              >
                <button
                  type="button"
                  aria-pressed={viewMode === "cards"}
                  aria-label="Cards view"
                  onClick={() => handleChangeViewMode("cards")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-semibold transition ${
                    viewMode === "cards"
                      ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                      : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  <LayoutGrid className="h-3.5 w-3.5" />
                  Cards
                </button>
                <button
                  type="button"
                  aria-pressed={viewMode === "table"}
                  aria-label="Table view"
                  onClick={() => handleChangeViewMode("table")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-semibold transition ${
                    viewMode === "table"
                      ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                      : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  <Table className="h-3.5 w-3.5" />
                  Table
                </button>
              </div>
            </div>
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
              {canWrite && (
                <button
                  type="button"
                  onClick={openCreateModal}
                  className="mt-4 inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950"
                >
                  <Plus className="h-4 w-4" />
                  Add First Debt
                </button>
              )}
            </div>
          ) : viewMode === "cards" ? (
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
                const activeChargeSchedules = activeScheduledChargesByDebt.get(debt.id) ?? [];
                const hasScheduledPayment =
                  Boolean(debt.has_scheduled_payment) || linkedSchedules.length > 0;
                const hasScheduledCharge =
                  Boolean(debt.has_scheduled_charge) || activeChargeSchedules.length > 0;
                const scheduledTooltip =
                  linkedSchedules.length > 0
                    ? linkedSchedules
                        .map(
                          (cf) =>
                            `${cf.title}: ${formatCurrency(cf.amount)} (${CASHFLOW_FREQUENCY_LABELS[cf.frequency]}) · Next ${formatDate(cf.next_date)}`
                        )
                        .join(" | ")
                    : "Active scheduled payment configured";
                const chargeTooltip =
                  activeChargeSchedules.length > 0
                    ? activeChargeSchedules
                        .map(
                          (c) =>
                            `${c.title}: ~${formatCurrency(c.estimated_amount)} (${CASHFLOW_FREQUENCY_LABELS[c.frequency]}) · Next ${formatDate(c.next_date)}`
                        )
                        .join(" | ")
                    : "Scheduled estimated debt charges configured";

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
                            {hasScheduledPayment &&
                              (canWrite ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setScheduleModalTab("payments");
                                    setScheduleDebt(debt);
                                  }}
                                  aria-label={`Manage scheduled payment for ${formatAccountLabel(debt)}`}
                                  title={`${scheduledTooltip} — Click to manage`}
                                  className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 transition hover:bg-emerald-500/20 dark:text-emerald-300"
                                >
                                  <CalendarSync className="h-3 w-3" />
                                  Scheduled Payment
                                </button>
                              ) : (
                                <span
                                  title={scheduledTooltip}
                                  className="inline-flex items-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300"
                                >
                                  <CalendarSync className="h-3 w-3" />
                                  Scheduled Payment
                                </span>
                              ))}
                            {hasScheduledCharge &&
                              (canWrite ? (
                                <button
                                  type="button"
                                  onClick={() => {
                                    setScheduleModalTab("charges");
                                    setScheduleDebt(debt);
                                  }}
                                  aria-label={`Manage estimated charges for ${formatAccountLabel(debt)}`}
                                  title={`${chargeTooltip} — Click to manage`}
                                  className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-violet-500/30 bg-violet-500/10 px-2 py-0.5 text-[11px] font-semibold text-violet-700 transition hover:bg-violet-500/20 dark:text-violet-300"
                                >
                                  <CalendarClock className="h-3 w-3" />
                                  {debt.estimated_monthly_charge > 0
                                    ? `Est. ${formatCurrency(debt.estimated_monthly_charge)}/mo`
                                    : "Est. Charge"}
                                </button>
                              ) : (
                                <span
                                  title={chargeTooltip}
                                  className="inline-flex items-center gap-1 rounded-md border border-violet-500/30 bg-violet-500/10 px-2 py-0.5 text-[11px] font-semibold text-violet-700 dark:text-violet-300"
                                >
                                  <CalendarClock className="h-3 w-3" />
                                  {debt.estimated_monthly_charge > 0
                                    ? `Est. ${formatCurrency(debt.estimated_monthly_charge)}/mo`
                                    : "Est. Charge"}
                                </span>
                              ))}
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

                      <div className="mt-3 space-y-1.5 text-xs text-slate-500 dark:text-slate-400">
                        <div className="flex items-center justify-between">
                          <span>Min Payment</span>
                          <span className="font-semibold tabular-nums text-slate-800 dark:text-slate-200">
                            {formatCurrency(debt.min_payment)} / mo
                          </span>
                        </div>
                        <div className="flex items-center justify-between">
                          <span>Last Transaction</span>
                          <span
                            className={
                              debt.last_transaction_date
                                ? "font-medium tabular-nums text-slate-700 dark:text-slate-300"
                                : "text-slate-400 dark:text-slate-500"
                            }
                          >
                            {formatDate(debt.last_transaction_date)}
                          </span>
                        </div>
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
                      {canWrite && (
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            disabled={!debt.is_active || debt.balance <= 0}
                            onClick={() => setLogPaymentDebt(debt)}
                            title={
                              !debt.is_active
                                ? "Reactivate account to log payments"
                                : debt.balance <= 0
                                  ? "Balance is already $0.00"
                                  : "Log payment"
                            }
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
                            disabled={reconcileActionBlocked}
                            onClick={() => setReconcileDebt(debt)}
                            title={
                              reconcileActionBlocked
                                ? "Reload debt accounts before reconciling (estimated charges failed to load)"
                                : "Reconcile against statement balance"
                            }
                            className="inline-flex items-center justify-center gap-1 rounded-xl border border-sky-500/40 bg-sky-50 px-2.5 py-2 text-xs font-semibold text-sky-800 transition hover:bg-sky-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-sky-500/30 dark:bg-sky-950/40 dark:text-sky-200 dark:hover:bg-sky-950/70"
                          >
                            <Scale className="h-3.5 w-3.5" />
                            Reconcile
                          </button>
                        </div>
                      )}

                      <div className="flex items-center gap-2">
                        {canWrite && (
                          <button
                            type="button"
                            disabled={schedulesActionBlocked}
                            onClick={() => {
                              setScheduleModalTab("payments");
                              setScheduleDebt(debt);
                            }}
                            aria-label={`Schedule payments or estimated charges for ${formatAccountLabel(debt)}`}
                            title={
                              schedulesActionBlocked
                                ? "Reload debt accounts before managing schedules (schedule data failed to load)"
                                : hasScheduledPayment || hasScheduledCharge
                                  ? "Manage scheduled payments & estimated charges"
                                  : "Schedule recurring payment or estimated charge"
                            }
                            className={`inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border px-2.5 py-1.5 text-xs font-medium transition disabled:cursor-not-allowed disabled:opacity-50 ${
                              hasScheduledPayment || hasScheduledCharge
                                ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-700 hover:bg-emerald-500/20 dark:border-emerald-500/30 dark:text-emerald-300"
                                : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                            }`}
                          >
                            <CalendarClock className="h-3.5 w-3.5" />
                            Schedule
                          </button>
                        )}

                        <button
                          type="button"
                          onClick={() => void openHistoryModal(debt)}
                          title="Payment & balance history"
                          className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                        >
                          <History className="h-3.5 w-3.5" />
                          History
                        </button>

                        {canWrite && (
                          <button
                            type="button"
                            onClick={() => openEditModal(debt)}
                            aria-label={`Edit ${formatAccountLabel(debt)}`}
                            title="Edit debt, status, or delete"
                            className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                            Edit
                          </button>
                        )}
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          ) : (
            <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-sm">
                  <thead>
                    <tr className="border-b border-slate-200 bg-slate-50/90 text-[11px] font-semibold uppercase tracking-normal text-slate-500 dark:border-slate-800 dark:bg-slate-950/70 dark:text-slate-400">
                      {DEBT_TABLE_COLUMNS.map((col) => {
                        const isSorted = tableSort.key === col.key;
                        const ariaSort = isSorted
                          ? tableSort.direction === "asc"
                            ? "ascending"
                            : "descending"
                          : "none";
                        const nextDirectionLabel = isSorted
                          ? tableSort.direction === "asc"
                            ? "descending"
                            : "ascending"
                          : DEBT_SORT_DEFAULT_DIRECTIONS[col.key] === "asc"
                            ? "ascending"
                            : "descending";

                        return (
                          <th
                            key={col.key}
                            scope="col"
                            aria-sort={ariaSort}
                            className={col.thClassName}
                          >
                            <button
                              type="button"
                              onClick={() => handleSortTable(col.key)}
                              aria-label={`Sort by ${col.label} (${nextDirectionLabel})`}
                              className={`group -mx-0.5 inline-flex cursor-pointer items-center gap-0.5 rounded px-0.5 py-0.25 uppercase tracking-normal transition hover:text-slate-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/50 dark:hover:text-white ${
                                col.align === "right" ? "ml-auto justify-end" : ""
                              } ${
                                isSorted
                                  ? "text-slate-900 dark:text-white"
                                  : "text-slate-500 dark:text-slate-400"
                              }`}
                            >
                              <span>{col.label}</span>
                              {isSorted ? (
                                tableSort.direction === "asc" ? (
                                  <ArrowUp
                                    aria-hidden="true"
                                    className="h-3 w-3 shrink-0 text-emerald-600 dark:text-emerald-400"
                                  />
                                ) : (
                                  <ArrowDown
                                    aria-hidden="true"
                                    className="h-3 w-3 shrink-0 text-emerald-600 dark:text-emerald-400"
                                  />
                                )
                              ) : (
                                <ArrowUpDown
                                  aria-hidden="true"
                                  className="h-3 w-3 shrink-0 opacity-50 transition-opacity group-hover:opacity-100"
                                />
                              )}
                            </button>
                          </th>
                        );
                      })}
                      <th scope="col" className="w-px whitespace-nowrap px-2.5 py-1.5 text-right">
                        Actions
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
                    {sortedTableDebts.map((debt) => {
                      const hasLimit = debt.credit_limit != null && debt.credit_limit > 0;
                      const utilPct = hasLimit ? (debt.balance / debt.credit_limit!) * 100 : null;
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
                      const activeChargeSchedules = activeScheduledChargesByDebt.get(debt.id) ?? [];
                      const hasScheduledPayment =
                        Boolean(debt.has_scheduled_payment) || linkedSchedules.length > 0;
                      const hasScheduledCharge =
                        Boolean(debt.has_scheduled_charge) || activeChargeSchedules.length > 0;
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
                        <tr
                          key={debt.id}
                          className={`transition hover:bg-slate-50/90 dark:hover:bg-slate-800/40 ${
                            debt.is_active ? "" : "opacity-70"
                          }`}
                        >
                          <td className="w-full max-w-0 px-2.5 py-1.75">
                            <div className="min-w-0">
                              <div className="flex min-w-0 items-center gap-1">
                                <span
                                  title={formatAccountLabel(debt)}
                                  className="truncate font-semibold text-slate-900 dark:text-white"
                                >
                                  {debt.name}
                                </span>
                                {formatAccountLast4(debt.account_last4) && (
                                  <span className="shrink-0 font-mono text-[11px] font-medium text-slate-500 dark:text-slate-400">
                                    {formatAccountLast4(debt.account_last4)}
                                  </span>
                                )}
                              </div>
                              <div className="mt-0.5 flex min-w-0 items-center gap-1">
                                <span className="shrink-0 rounded bg-slate-100 px-1 py-0.25 text-[10px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                                  {DEBT_CATEGORY_LABELS[debt.category]}
                                </span>
                                {!debt.is_active && (
                                  <span className="shrink-0 rounded bg-slate-200 px-0.75 py-0.25 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-400">
                                    Inactive
                                  </span>
                                )}
                                {hasScheduledCharge &&
                                  (canWrite ? (
                                    <button
                                      type="button"
                                      onClick={() => {
                                        setScheduleModalTab("charges");
                                        setScheduleDebt(debt);
                                      }}
                                      title="Manage estimated debt charges"
                                      className="shrink-0 cursor-pointer rounded bg-violet-500/15 px-1 py-0.25 text-[10px] font-semibold text-violet-700 transition hover:bg-violet-500/25 dark:text-violet-300"
                                    >
                                      {debt.estimated_monthly_charge > 0
                                        ? `Est. ${formatCurrency(debt.estimated_monthly_charge)}/mo`
                                        : "Est. Charge"}
                                    </button>
                                  ) : (
                                    <span className="shrink-0 rounded bg-violet-500/15 px-1 py-0.25 text-[10px] font-semibold text-violet-700 dark:text-violet-300">
                                      {debt.estimated_monthly_charge > 0
                                        ? `Est. ${formatCurrency(debt.estimated_monthly_charge)}/mo`
                                        : "Est. Charge"}
                                    </span>
                                  ))}
                                {(utilPct !== null || paidOffPct !== null || debt.notes) && (
                                  <span
                                    title={
                                      utilPct !== null
                                        ? `${formatPercent(utilPct, 1)} of ${formatCurrency(debt.credit_limit!)} limit`
                                        : paidOffPct !== null
                                          ? `${formatPercent(paidOffPct, 1)} paid off of ${formatCurrency(debt.original_balance!)}`
                                          : (debt.notes ?? undefined)
                                    }
                                    className="min-w-0 truncate text-[11px] text-slate-500 dark:text-slate-400"
                                  >
                                    {utilPct !== null
                                      ? `${formatPercent(utilPct, 1)} of ${formatCurrency(debt.credit_limit!)} limit`
                                      : paidOffPct !== null
                                        ? `${formatPercent(paidOffPct, 1)} paid off of ${formatCurrency(debt.original_balance!)}`
                                        : debt.notes}
                                  </span>
                                )}
                              </div>
                            </div>
                          </td>

                          <td className="w-px whitespace-nowrap px-2 py-1.75 text-right font-bold tabular-nums text-slate-900 dark:text-white">
                            {formatCurrency(debt.balance)}
                          </td>

                          <td className="w-px whitespace-nowrap px-2 py-1.75 text-right">
                            <span className="rounded-md bg-rose-500/10 px-1 py-0.25 text-xs font-semibold tabular-nums text-rose-700 dark:text-rose-300">
                              {formatPercent(debt.apr, 2)}
                            </span>
                          </td>

                          <td className="w-px whitespace-nowrap px-2 py-1.75 text-right text-xs font-semibold tabular-nums text-slate-700 dark:text-slate-200">
                            {formatCurrency(debt.min_payment)}
                            <span className="font-normal text-slate-400 dark:text-slate-500">
                              /mo
                            </span>
                          </td>

                          <td className="w-px whitespace-nowrap px-2 py-1.75">
                            <span
                              title={`Due on the ${ordinalDay(debt.due_day)} of each month`}
                              className="inline-flex items-center gap-0.5 rounded-md border border-amber-500/30 bg-amber-500/10 px-1 py-0.25 text-[11px] font-semibold text-amber-700 dark:text-amber-300"
                            >
                              <Calendar className="h-3 w-3" />
                              {ordinalDay(debt.due_day)}
                            </span>
                          </td>

                          <td className="w-px whitespace-nowrap px-2 py-1.75 text-xs tabular-nums">
                            <span
                              className={
                                debt.last_transaction_date
                                  ? "font-medium text-slate-700 dark:text-slate-200"
                                  : "text-slate-400 dark:text-slate-500"
                              }
                            >
                              {formatDate(debt.last_transaction_date)}
                            </span>
                          </td>

                          <td className="w-px whitespace-nowrap px-2.5 py-1.75 text-right">
                            <div className="inline-flex items-center justify-end gap-1">
                              {canWrite && (
                                <>
                                  <button
                                    type="button"
                                    disabled={!debt.is_active || debt.balance <= 0}
                                    onClick={() => setLogPaymentDebt(debt)}
                                    aria-label={`Pay ${formatAccountLabel(debt)}`}
                                    title={
                                      !debt.is_active
                                        ? "Reactivate account to log payments"
                                        : debt.balance <= 0
                                          ? "Balance is already $0.00"
                                          : "Log payment"
                                    }
                                    className="inline-flex min-h-8 min-w-8 items-center justify-center gap-0.5 rounded-md bg-emerald-600 px-2 py-1 text-[11px] font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-45 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                                  >
                                    <DollarSign className="h-3 w-3" />
                                    Pay
                                  </button>

                                  <button
                                    type="button"
                                    onClick={() => setLogChargeDebt(debt)}
                                    aria-label={`Log charge on ${formatAccountLabel(debt)}`}
                                    title="Log interest charge, fee, or adjustment"
                                    className="inline-flex min-h-8 min-w-8 items-center justify-center rounded-md border border-amber-500/40 bg-amber-50 text-amber-800 transition hover:bg-amber-100 dark:border-amber-500/30 dark:bg-amber-950/40 dark:text-amber-200 dark:hover:bg-amber-950/70"
                                  >
                                    <TrendingUp className="h-3 w-3" />
                                  </button>

                                  <button
                                    type="button"
                                    disabled={reconcileActionBlocked}
                                    onClick={() => setReconcileDebt(debt)}
                                    aria-label={`Reconcile ${formatAccountLabel(debt)}`}
                                    title={
                                      reconcileActionBlocked
                                        ? "Reload debt accounts before reconciling (estimated charges failed to load)"
                                        : "Reconcile against statement balance"
                                    }
                                    className="inline-flex min-h-8 min-w-8 items-center justify-center gap-0.5 rounded-md border border-sky-500/40 bg-sky-50 px-1.5 py-1 text-[11px] font-semibold text-sky-800 transition hover:bg-sky-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-sky-500/30 dark:bg-sky-950/40 dark:text-sky-200 dark:hover:bg-sky-950/70"
                                  >
                                    <Scale className="h-3 w-3" />
                                    <span className="hidden xl:inline">Reconcile</span>
                                  </button>

                                  <button
                                    type="button"
                                    disabled={schedulesActionBlocked}
                                    onClick={() => {
                                      setScheduleModalTab("payments");
                                      setScheduleDebt(debt);
                                    }}
                                    aria-label={`Schedule payments or estimated charges for ${formatAccountLabel(debt)}`}
                                    title={
                                      schedulesActionBlocked
                                        ? "Reload debt accounts before managing schedules (schedule data failed to load)"
                                        : hasScheduledPayment
                                          ? `${scheduledTooltip} — Click to manage`
                                          : "Schedule recurring payment or estimated charge"
                                    }
                                    className={`inline-flex min-h-8 min-w-8 items-center justify-center gap-0.5 rounded-md border px-1.5 py-1 text-[11px] font-medium transition disabled:cursor-not-allowed disabled:opacity-50 ${
                                      hasScheduledPayment || hasScheduledCharge
                                        ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-700 hover:bg-emerald-500/20 dark:border-emerald-500/30 dark:text-emerald-300"
                                        : "border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                                    }`}
                                  >
                                    <CalendarClock className="h-3 w-3" />
                                    <span className="hidden xl:inline">Schedule</span>
                                  </button>
                                </>
                              )}

                              <button
                                type="button"
                                onClick={() => void openHistoryModal(debt)}
                                aria-label={`History for ${formatAccountLabel(debt)}`}
                                title="Payment & balance history"
                                className="inline-flex min-h-8 min-w-8 items-center justify-center rounded-md border border-slate-200 bg-slate-50 text-slate-600 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                              >
                                <History className="h-3 w-3" />
                              </button>

                              {canWrite && (
                                <button
                                  type="button"
                                  onClick={() => openEditModal(debt)}
                                  aria-label={`Edit ${formatAccountLabel(debt)}`}
                                  title="Edit debt, status, or delete"
                                  className="inline-flex min-h-8 min-w-8 items-center justify-center gap-0.5 rounded-md border border-slate-200 bg-slate-50 px-1.5 py-1 text-[11px] font-medium text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                                >
                                  <Edit3 className="h-3 w-3" />
                                  <span className="hidden xl:inline">Edit</span>
                                </button>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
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
              <div
                role="alert"
                aria-live="assertive"
                className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
              >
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
                    max={MAX_MONETARY_AMOUNT}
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
                    max={MAX_MONETARY_AMOUNT}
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
                      max={MAX_MONETARY_AMOUNT}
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
                      max={MAX_MONETARY_AMOUNT}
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
                <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5 dark:border-slate-800 dark:bg-slate-950/60">
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <Power className="h-3.5 w-3.5 text-slate-500 dark:text-slate-400" />
                        <span
                          id="debt-active-status-label"
                          className="text-xs font-semibold uppercase tracking-wide text-slate-700 dark:text-slate-200"
                        >
                          Account Status
                        </span>
                        <span
                          className={`rounded-md px-2 py-0.5 text-[11px] font-semibold ${
                            debtForm.is_active
                              ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                              : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                          }`}
                        >
                          {debtForm.is_active ? "Enabled (Active)" : "Disabled (Inactive)"}
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                        {debtForm.is_active
                          ? "Included in active debt totals, payoff simulations, and default list."
                          : "Excluded from active debt totals and hidden unless deactivated accounts are shown."}
                      </p>
                    </div>

                    <button
                      type="button"
                      role="switch"
                      aria-checked={debtForm.is_active}
                      aria-labelledby="debt-active-status-label"
                      disabled={savingDebt || deletingDebt}
                      onClick={() =>
                        setDebtForm({ ...debtForm, is_active: !debtForm.is_active })
                      }
                      className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full transition-colors focus:outline-none focus:ring-2 focus:ring-emerald-500/40 disabled:opacity-50 ${
                        debtForm.is_active
                          ? "bg-emerald-600 dark:bg-emerald-500"
                          : "bg-slate-300 dark:bg-slate-700"
                      }`}
                    >
                      <span
                        className={`inline-block h-4 w-4 transform rounded-full bg-white shadow-xs transition-transform ${
                          debtForm.is_active ? "translate-x-6" : "translate-x-1"
                        }`}
                      />
                    </button>
                  </div>
                </div>
              )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  disabled={savingDebt || deletingDebt}
                  onClick={() => setDebtModalOpen(false)}
                  className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={savingDebt || deletingDebt}
                  className="rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                >
                  {savingDebt ? "Saving..." : editingDebt ? "Save Changes" : "Create Debt"}
                </button>
              </div>
            </form>

            {editingDebt && (
              <div className="mt-5 border-t border-slate-200 pt-4 dark:border-slate-800">
                <div className="flex flex-col justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50/70 p-3.5 sm:flex-row sm:items-center dark:border-rose-500/30 dark:bg-rose-950/30">
                  <div className="min-w-0">
                    <p className="text-xs font-semibold uppercase tracking-wide text-rose-700 dark:text-rose-300">
                      Danger Zone
                    </p>
                    <p className="mt-0.5 text-xs text-rose-700/90 dark:text-rose-200/80">
                      Permanently delete this debt account and all of its payment history.
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={savingDebt || deletingDebt}
                    onClick={() => setPendingDeleteDebt(editingDebt)}
                    className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-xl border border-rose-300 bg-rose-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-rose-500 disabled:opacity-60 dark:border-rose-500/40"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    {deletingDebt ? "Deleting..." : "Delete Debt"}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Log Payment Modal */}
      {logPaymentDebt && (
        <LogPaymentModal
          debt={logPaymentDebt}
          assets={assets}
          defaultSourceAssetId={
            scheduledPaymentsByDebt.get(logPaymentDebt.id)?.[0]?.asset_account_id ?? null
          }
          onClose={() => setLogPaymentDebt(null)}
          onSuccess={(payment) => {
            const sourceAsset =
              payment.source_asset_id != null ? assetsById.get(payment.source_asset_id) : undefined;
            setStatusMsg(
              `Logged ${formatCurrency(payment.amount)} payment toward ${formatAccountLabel(logPaymentDebt)}${
                sourceAsset ? ` from ${formatAccountLabel(sourceAsset)}` : ""
              }.`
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
          scheduledCharges={allScheduledChargesByDebt.get(reconcileDebt.id) ?? []}
          chargesLoadError={auxLoadFailed.charges}
          onClose={() => setReconcileDebt(null)}
          onSuccess={(result) => {
            const parts: string[] = [];
            for (const entry of result.entries) {
              const label = DEBT_ENTRY_TYPE_LABELS[entry.entry_type] ?? "Entry";
              parts.push(`${label.toLowerCase()} ${formatCurrency(Math.abs(entry.amount))}`);
            }
            if (result.updated_scheduled_charges.length > 0) {
              parts.push(
                `updated ${result.updated_scheduled_charges.length} estimated charge schedule${
                  result.updated_scheduled_charges.length === 1 ? "" : "s"
                }`
              );
            }
            setStatusMsg(
              `Reconciled ${formatAccountLabel(reconcileDebt)} to ${formatCurrency(result.new_balance)}${
                parts.length > 0 ? ` (${parts.join(", ")})` : ""
              }.`
            );
            setReconcileDebt(null);
            void loadDebts();
          }}
        />
      )}

      {/* Schedule Recurring Payment & Estimated Charges Modal */}
      {scheduleDebt && (
        <ScheduleDebtPaymentModal
          debt={scheduleDebt}
          assets={assets}
          existingSchedules={allScheduledPaymentsByDebt.get(scheduleDebt.id) ?? []}
          existingCharges={allScheduledChargesByDebt.get(scheduleDebt.id) ?? []}
          schedulesLoadError={auxLoadFailed.cashflows || auxLoadFailed.assets}
          chargesLoadError={auxLoadFailed.charges}
          initialTab={scheduleModalTab}
          onClose={() => setScheduleDebt(null)}
          onNavigate={onNavigate}
          onChanged={async (msg) => {
            setStatusMsg(msg);
            await loadDebts(true);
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
                  Current balance {formatCurrency(historyDebt.balance)}
                  {canWrite ? " · Edit or delete entries to reconcile automatically" : ""}
                </p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setHistoryDebt(null);
                  setHistoryModalError(null);
                }}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-6">
              {historyModalError && (
                <div
                  role="alert"
                  aria-live="assertive"
                  className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
                >
                  {historyModalError}
                </div>
              )}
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
                    const sourceAsset =
                      payment.source_asset_id != null
                        ? assetsById.get(payment.source_asset_id)
                        : undefined;

                    const badgeStyle =
                      entryType === "payment"
                        ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                        : entryType === "charge"
                          ? "bg-violet-500/15 text-violet-800 dark:text-violet-300"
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
                          <form
                            onSubmit={(e) => {
                              e.preventDefault();
                              void handleSavePaymentEdit(payment.id);
                            }}
                            className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-3 dark:border-slate-700 dark:bg-slate-950/60"
                          >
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
                                      max={MAX_MONETARY_AMOUNT}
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
                                      max={MAX_MONETARY_AMOUNT}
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
                                        max={MAX_MONETARY_AMOUNT}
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
                                    required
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
                                    min={editPayEntryType === "adjustment" ? -MAX_MONETARY_AMOUNT : "0.01"}
                                    max={MAX_MONETARY_AMOUNT}
                                    required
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
                                    required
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
                                maxLength={MAX_NOTE_LENGTH}
                                value={editPayNote}
                                onChange={(e) => setEditPayNote(e.target.value)}
                                className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 dark:border-slate-700 dark:bg-slate-900 dark:text-white"
                              />
                            </div>
                            {payment.source_asset_id != null && (
                              <p className="text-[11px] text-sky-700 dark:text-sky-300">
                                Linked to{" "}
                                {sourceAsset
                                  ? formatAccountLabel(sourceAsset)
                                  : `Account #${payment.source_asset_id}`}
                                . Saving changes also updates its Bank Register entry.
                              </p>
                            )}
                            <div className="flex justify-end gap-2">
                              <button
                                type="button"
                                onClick={() => {
                                  setEditingPaymentId(null);
                                  setHistoryModalError(null);
                                }}
                                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                              >
                                Cancel
                              </button>
                              <button
                                type="submit"
                                disabled={isBusy}
                                className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                              >
                                <Check className="h-3.5 w-3.5" />
                                {isBusy ? "Saving..." : "Save"}
                              </button>
                            </div>
                          </form>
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
                                {payment.source_asset_id != null && (
                                  <span className="inline-flex items-center gap-1 rounded-md border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-sky-700 dark:text-sky-300">
                                    <Landmark className="h-2.5 w-2.5" />
                                    Paid from{" "}
                                    {sourceAsset
                                      ? formatAccountLabel(sourceAsset)
                                      : `Account #${payment.source_asset_id}`}
                                  </span>
                                )}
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

                            {canWrite && (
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
                                  onClick={() => setPendingDeletePayment(payment)}
                                  aria-label="Delete entry"
                                  className="rounded-lg border border-rose-200 p-1.5 text-rose-600 hover:bg-rose-50 dark:border-rose-500/30 dark:text-rose-400 dark:hover:bg-rose-950/60"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            )}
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

      <ConfirmDialog
        open={pendingDeleteDebt !== null}
        title="Delete Debt Account"
        description={
          pendingDeleteDebt
            ? `Permanently delete "${formatAccountLabel(pendingDeleteDebt)}" and its payment history? This cannot be undone.`
            : ""
        }
        confirmLabel="Delete Debt"
        busyLabel="Deleting..."
        tone="danger"
        busy={deletingDebt}
        onConfirm={confirmDeleteDebt}
        onCancel={() => setPendingDeleteDebt(null)}
      />

      <ConfirmDialog
        open={pendingDeletePayment !== null}
        title="Delete History Entry"
        description={
          pendingDeletePayment
            ? pendingDeletePayment.source_asset_id != null
              ? "Delete this entry and reverse its effect on both the debt balance and linked bank account?"
              : "Delete this entry and reverse its effect on the balance?"
            : ""
        }
        confirmLabel="Delete Entry"
        busyLabel="Deleting..."
        tone="danger"
        busy={savingPaymentId !== null}
        onConfirm={confirmDeletePayment}
        onCancel={() => setPendingDeletePayment(null)}
      />
    </div>
  );
}
