import { useMemo, useState, type FormEvent } from "react";
import {
  ArrowDownLeft,
  ArrowLeftRight,
  ArrowRight,
  ArrowUpRight,
  BookOpen,
  CalendarSync,
  Edit3,
  Link2,
  Play,
  Plus,
  Power,
  Repeat,
  RotateCcw,
  Trash2,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { useCanWrite } from "../contexts/AuthRoleContext";
import { useModalBehavior } from "../hooks/useModalBehavior";
import { ConfirmDialog } from "./ConfirmDialog";
import { EditLedgerEntryModal } from "./EditLedgerEntryModal";
import { PostTransactionModal } from "./PostTransactionModal";
import type {
  AssetAccountResponse,
  CashflowFrequency,
  CashflowLedgerResponse,
  CashflowType,
  DebtAccountResponse,
  ScheduledCashflowCreate,
  ScheduledCashflowResponse,
} from "../types/api";
import {
  ASSET_TYPE_LABELS,
  CASHFLOW_FREQUENCIES,
  CASHFLOW_FREQUENCY_LABELS,
  CASHFLOW_TYPE_LABELS,
  DEBT_CATEGORY_LABELS,
  daysUntilDate,
  formatAccountLabel,
  formatCurrency,
  formatDate,
  toIsoDate,
} from "../utils/format";
import {
  MAX_MONETARY_AMOUNT,
  MAX_TITLE_LENGTH,
  isValidIsoDate,
  roundMoney,
} from "../utils/validation";

interface CashflowSchedulerProps {
  assets: AssetAccountResponse[];
  debts: DebtAccountResponse[];
  cashflows: ScheduledCashflowResponse[];
  ledger: CashflowLedgerResponse[];
  includeInactive: boolean;
  onToggleIncludeInactive: (next: boolean) => void;
  ledgerAccountFilter: number | null;
  onLedgerAccountFilterChange: (accountId: number | null) => void;
  onChanged: (statusMessage?: string) => Promise<void>;
}

type SchedulerTab = "schedules" | "ledger";
type ModalMode = "transfer" | "deposit_expense";

interface CashflowFormState {
  title: string;
  flow_type: "deposit" | "debit";
  amount: string;
  asset_account_id: string;
  destination_key: string; // "" | "asset:<id>" | "debt:<id>"
  legacy_linked_debt_id: string;
  frequency: CashflowFrequency;
  next_date: string;
  end_date: string;
  is_active: boolean;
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

export function CashflowScheduler({
  assets,
  debts,
  cashflows,
  ledger,
  includeInactive,
  onToggleIncludeInactive,
  ledgerAccountFilter,
  onLedgerAccountFilterChange,
  onChanged,
}: CashflowSchedulerProps) {
  const [subTab, setSubTab] = useState<SchedulerTab>("schedules");
  const [flowFilter, setFlowFilter] = useState<"all" | CashflowType>("all");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Create / Edit schedule modal state
  const [modalOpen, setModalOpen] = useState(false);
  const [modalMode, setModalMode] = useState<ModalMode>("deposit_expense");
  const [editing, setEditing] = useState<ScheduledCashflowResponse | null>(null);
  const [saving, setSaving] = useState(false);
  const [form, setForm] = useState<CashflowFormState>({
    title: "",
    flow_type: "debit",
    amount: "",
    asset_account_id: "",
    destination_key: "",
    legacy_linked_debt_id: "",
    frequency: "monthly",
    next_date: toIsoDate(),
    end_date: "",
    is_active: true,
  });

  // Confirm-before-post modal state
  const [postTarget, setPostTarget] = useState<ScheduledCashflowResponse | null>(null);

  // Ledger History edit / reverse / delete modal state
  const [editingLedgerEntry, setEditingLedgerEntry] = useState<CashflowLedgerResponse | null>(null);
  const [reverseTarget, setReverseTarget] = useState<CashflowLedgerResponse | null>(null);
  const [reverseDate, setReverseDate] = useState<string>(toIsoDate());
  const [reverseError, setReverseError] = useState<string | null>(null);
  const [reversing, setReversing] = useState(false);
  const canWrite = useCanWrite();
  const [deleteLedgerTarget, setDeleteLedgerTarget] = useState<CashflowLedgerResponse | null>(null);
  const [deletingLedger, setDeletingLedger] = useState(false);
  const [pendingDeleteCashflow, setPendingDeleteCashflow] = useState<ScheduledCashflowResponse | null>(null);
  const [deletingCashflow, setDeletingCashflow] = useState(false);

  useModalBehavior(modalOpen, () => setModalOpen(false), saving);
  useModalBehavior(
    reverseTarget !== null,
    () => {
      setReverseTarget(null);
      setReverseError(null);
    },
    reversing
  );
  useModalBehavior(
    deleteLedgerTarget !== null,
    () => setDeleteLedgerTarget(null),
    deletingLedger
  );

  const assetsById = useMemo(() => new Map(assets.map((a) => [a.id, a])), [assets]);
  const debtsById = useMemo(() => new Map(debts.map((d) => [d.id, d])), [debts]);
  const activeDebts = useMemo(() => debts.filter((d) => d.is_active), [debts]);

  const filteredCashflows = useMemo(() => {
    const list =
      flowFilter === "all"
        ? cashflows
        : cashflows.filter((cf) => cf.flow_type === flowFilter);
    return [...list].sort((a, b) => a.next_date.localeCompare(b.next_date));
  }, [cashflows, flowFilter]);

  const defaultFromAsset = useMemo(
    () => assets.find((a) => a.account_type === "checking") ?? assets[0] ?? null,
    [assets]
  );

  function pickDefaultDestination(fromAssetIdStr: string): string {
    const fromId = Number.parseInt(fromAssetIdStr, 10);
    const otherAsset = assets.find((a) => a.id !== fromId);
    if (otherAsset) return `asset:${otherAsset.id}`;
    if (activeDebts.length > 0) return `debt:${activeDebts[0].id}`;
    return "";
  }

  function openCreateModal(mode: ModalMode) {
    setEditing(null);
    setModalMode(mode);
    setErrorMsg(null);
    const fromIdStr = defaultFromAsset ? String(defaultFromAsset.id) : "";
    setForm({
      title: "",
      flow_type: mode === "deposit_expense" ? "deposit" : "debit",
      amount: "",
      asset_account_id: fromIdStr,
      destination_key: mode === "transfer" ? pickDefaultDestination(fromIdStr) : "",
      legacy_linked_debt_id: "",
      frequency: "monthly",
      next_date: toIsoDate(),
      end_date: "",
      is_active: true,
    });
    setModalOpen(true);
  }

  function openEditModal(cf: ScheduledCashflowResponse) {
    setEditing(cf);
    setErrorMsg(null);
    const isTransfer = cf.flow_type === "transfer";
    setModalMode(isTransfer ? "transfer" : "deposit_expense");
    const destinationKey =
      cf.to_asset_account_id != null
        ? `asset:${cf.to_asset_account_id}`
        : cf.linked_debt_id != null
          ? `debt:${cf.linked_debt_id}`
          : "";
    setForm({
      title: cf.title,
      flow_type: cf.flow_type === "deposit" ? "deposit" : "debit",
      amount: cf.amount.toFixed(2),
      asset_account_id: String(cf.asset_account_id),
      destination_key: isTransfer ? destinationKey : "",
      legacy_linked_debt_id: !isTransfer && cf.linked_debt_id != null ? String(cf.linked_debt_id) : "",
      frequency: cf.frequency,
      next_date: cf.next_date.slice(0, 10),
      end_date: cf.end_date ? cf.end_date.slice(0, 10) : "",
      is_active: cf.is_active,
    });
    setModalOpen(true);
  }

  function handleModalModeSwitch(nextMode: ModalMode) {
    setModalMode(nextMode);
    setErrorMsg(null);
    if (nextMode === "transfer" && !form.destination_key) {
      setForm((prev) => ({
        ...prev,
        destination_key: pickDefaultDestination(prev.asset_account_id),
      }));
    }
  }

  function handleFromAccountChange(nextAssetIdStr: string) {
    setForm((prev) => {
      let nextDest = prev.destination_key;
      if (nextDest === `asset:${nextAssetIdStr}`) {
        nextDest = pickDefaultDestination(nextAssetIdStr);
      }
      return {
        ...prev,
        asset_account_id: nextAssetIdStr,
        destination_key: nextDest,
      };
    });
  }

  async function handleSaveCashflow(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);

    const cleanedTitle = form.title.trim();
    const amount = Number.parseFloat(form.amount);
    const assetId = Number.parseInt(form.asset_account_id, 10);

    if (!cleanedTitle) {
      setErrorMsg("Title is required.");
      return;
    }
    if (cleanedTitle.length > MAX_TITLE_LENGTH) {
      setErrorMsg(`Title must be ${MAX_TITLE_LENGTH} characters or fewer.`);
      return;
    }
    if (!Number.isFinite(amount) || amount <= 0 || amount > MAX_MONETARY_AMOUNT) {
      setErrorMsg("Amount must be between $0.01 and $999,999,999.99.");
      return;
    }
    const roundedAmount = roundMoney(amount);
    if (roundedAmount < 0.01 || roundedAmount > MAX_MONETARY_AMOUNT) {
      setErrorMsg("Amount must be between $0.01 and $999,999,999.99.");
      return;
    }
    if (!Number.isInteger(assetId)) {
      setErrorMsg("Please select an account first.");
      return;
    }
    if (!isValidIsoDate(form.next_date)) {
      setErrorMsg("Please select a valid next scheduled date.");
      return;
    }
    if (form.end_date) {
      if (!isValidIsoDate(form.end_date)) {
        setErrorMsg("Please select a valid end date.");
        return;
      }
      if (form.end_date < form.next_date) {
        setErrorMsg("End date cannot be earlier than the next scheduled date.");
        return;
      }
    }

    let payload: ScheduledCashflowCreate;

    if (modalMode === "transfer") {
      const { to_asset_account_id, linked_debt_id } = parseDestinationKey(form.destination_key);
      if (to_asset_account_id == null && linked_debt_id == null) {
        setErrorMsg("Please choose a destination account or debt/mortgage for the transfer.");
        return;
      }
      if (to_asset_account_id === assetId) {
        setErrorMsg("Destination account must be different from the source account.");
        return;
      }

      payload = {
        asset_account_id: assetId,
        to_asset_account_id,
        linked_debt_id,
        title: cleanedTitle,
        flow_type: "transfer",
        amount: roundedAmount,
        frequency: form.frequency,
        next_date: form.next_date,
        end_date: form.end_date ? form.end_date : null,
        is_active: form.is_active,
      };
    } else {
      const legacyDebtId =
        form.flow_type === "debit" && form.legacy_linked_debt_id
          ? Number.parseInt(form.legacy_linked_debt_id, 10)
          : null;
      payload = {
        asset_account_id: assetId,
        to_asset_account_id: null,
        linked_debt_id: legacyDebtId,
        title: cleanedTitle,
        flow_type: form.flow_type,
        amount: roundedAmount,
        frequency: form.frequency,
        next_date: form.next_date,
        end_date: form.end_date ? form.end_date : null,
        is_active: form.is_active,
      };
    }

    setSaving(true);
    try {
      if (editing) {
        await api.updateCashflow(editing.id, payload);
        setModalOpen(false);
        await onChanged(`Updated scheduled ${payload.flow_type} "${payload.title}".`);
      } else {
        await api.createCashflow(payload);
        setModalOpen(false);
        await onChanged(`Scheduled "${payload.title}".`);
      }
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to save scheduled cashflow.");
    } finally {
      setSaving(false);
    }
  }

  async function handleConfirmReverse() {
    if (!reverseTarget) return;
    setReverseError(null);
    if (!isValidIsoDate(reverseDate)) {
      setReverseError("Please select a valid reversal date (YYYY-MM-DD).");
      return;
    }
    setReversing(true);
    setErrorMsg(null);
    try {
      const result = await api.reverseLedgerEntry(reverseTarget.id, {
        posted_date: reverseDate,
      });
      const title = result.original_entry.title;
      setReverseTarget(null);
      setReverseError(null);
      await onChanged(`Reversed "${title}" and restored affected balances.`);
    } catch (err) {
      setReverseError(
        err instanceof ApiError ? err.message : "Failed to reverse ledger transaction."
      );
    } finally {
      setReversing(false);
    }
  }

  async function handleConfirmDeleteLedger() {
    if (!deleteLedgerTarget) return;
    setDeletingLedger(true);
    setErrorMsg(null);
    try {
      const target = deleteLedgerTarget;
      await api.deleteLedgerEntry(target.id);
      setDeleteLedgerTarget(null);
      await onChanged(
        target.is_reversed || target.reversed_entry_id != null
          ? `Deleted ledger entry "${target.title}".`
          : `Deleted "${target.title}" and rolled back affected balances.`
      );
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to delete ledger transaction.");
    } finally {
      setDeletingLedger(false);
    }
  }

  async function handleToggleActive(cf: ScheduledCashflowResponse) {
    setErrorMsg(null);
    try {
      await api.updateCashflow(cf.id, { is_active: !cf.is_active });
      await onChanged(cf.is_active ? `Paused "${cf.title}".` : `Resumed "${cf.title}".`);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to update cashflow status.");
    }
  }

  async function confirmDeleteCashflow() {
    if (!pendingDeleteCashflow || !canWrite) return;
    const cf = pendingDeleteCashflow;
    setDeletingCashflow(true);
    setErrorMsg(null);
    try {
      await api.deleteCashflow(cf.id);
      setPendingDeleteCashflow(null);
      await onChanged(`Deleted schedule "${cf.title}".`);
    } catch (err) {
      setPendingDeleteCashflow(null);
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to delete scheduled cashflow.");
    } finally {
      setDeletingCashflow(false);
    }
  }

  const fromAssetIdNum = Number.parseInt(form.asset_account_id, 10);
  const transferDestinationAssets = assets.filter((a) => a.id !== fromAssetIdNum);
  const transferDestinationDebts = useMemo(() => {
    const list = [...activeDebts];
    if (
      editing?.linked_debt_id != null &&
      !list.some((d) => d.id === editing.linked_debt_id)
    ) {
      const existing = debtsById.get(editing.linked_debt_id);
      if (existing) list.push(existing);
    }
    return list;
  }, [activeDebts, debtsById, editing]);

  const hasTransferDestinations =
    transferDestinationAssets.length > 0 || transferDestinationDebts.length > 0;

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
      {/* Header */}
      <div className="mb-5 flex flex-col justify-between gap-4 lg:flex-row lg:items-center">
        <div>
          <div className="flex items-center gap-2">
            <CalendarSync className="h-5 w-5 text-emerald-500" />
            <h2 className="text-lg font-semibold text-slate-900 dark:text-white">
              Cashflow Scheduler &amp; Ledger
            </h2>
          </div>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Schedule account-to-account or debt/mortgage transfers alongside recurring deposits and
            expenses
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            role="tablist"
            className="inline-flex rounded-xl bg-slate-100 p-1 dark:bg-slate-950"
          >
            <button
              type="button"
              role="tab"
              aria-selected={subTab === "schedules"}
              onClick={() => setSubTab("schedules")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                subTab === "schedules"
                  ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                  : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"
              }`}
            >
              <CalendarSync className="h-3.5 w-3.5" />
              Action Feed ({cashflows.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={subTab === "ledger"}
              onClick={() => setSubTab("ledger")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                subTab === "ledger"
                  ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                  : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"
              }`}
            >
              <BookOpen className="h-3.5 w-3.5" />
              Ledger History ({ledger.length})
            </button>
          </div>

          {canWrite && (
            <>
              <button
                type="button"
                disabled={assets.length === 0}
                onClick={() => openCreateModal("transfer")}
                title={
                  assets.length === 0
                    ? "Create an asset account first"
                    : "Schedule a transfer to another account or debt/mortgage"
                }
                className="inline-flex items-center gap-1.5 rounded-xl border border-sky-500/40 bg-sky-500/10 px-3.5 py-2 text-xs font-semibold text-sky-700 transition hover:bg-sky-500/20 disabled:cursor-not-allowed disabled:opacity-50 dark:text-sky-300"
              >
                <ArrowLeftRight className="h-3.5 w-3.5" />
                Schedule Transfer
              </button>

              <button
                type="button"
                disabled={assets.length === 0}
                onClick={() => openCreateModal("deposit_expense")}
                title={
                  assets.length === 0
                    ? "Create an asset account first"
                    : "Schedule a recurring deposit or expense"
                }
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                <Plus className="h-3.5 w-3.5" />
                Schedule Deposit / Expense
              </button>
            </>
          )}
        </div>
      </div>

      {errorMsg && (
        <div
          role="alert"
          aria-live="assertive"
          className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
        >
          {errorMsg}
        </div>
      )}

      {subTab === "schedules" ? (
        <div className="space-y-4">
          {/* Filter Controls */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-1.5">
              {(
                [
                  { id: "all", label: "All Flows" },
                  { id: "transfer", label: "Transfers" },
                  { id: "deposit", label: "Deposits" },
                  { id: "debit", label: "Expenses" },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setFlowFilter(tab.id)}
                  className={`rounded-full px-3 py-1 text-xs font-semibold transition ${
                    flowFilter === tab.id
                      ? "bg-slate-900 text-white dark:bg-white dark:text-slate-950"
                      : "border border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300 dark:hover:bg-slate-800"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
              <input
                type="checkbox"
                checked={includeInactive}
                onChange={(e) => onToggleIncludeInactive(e.target.checked)}
                className="h-4 w-4 rounded accent-emerald-600"
              />
              Show paused / inactive schedules
            </label>
          </div>

          {filteredCashflows.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center dark:border-slate-700">
              <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
                {assets.length === 0
                  ? "Add a checking or savings account above to schedule transfers, deposits, or expenses."
                  : "No scheduled cashflows match this filter."}
              </p>
            </div>
          ) : (
            <div className="divide-y divide-slate-200 dark:divide-slate-800">
              {filteredCashflows.map((cf) => {
                const account = assetsById.get(cf.asset_account_id);
                const toAccount =
                  cf.to_asset_account_id != null
                    ? assetsById.get(cf.to_asset_account_id)
                    : undefined;
                const linkedDebt =
                  cf.linked_debt_id != null ? debtsById.get(cf.linked_debt_id) : undefined;
                const daysDiff = daysUntilDate(cf.next_date);
                const isDeposit = cf.flow_type === "deposit";
                const isTransfer = cf.flow_type === "transfer";

                return (
                  <div
                    key={cf.id}
                    className={`flex flex-col justify-between gap-3 py-3.5 first:pt-0 last:pb-0 sm:flex-row sm:items-center ${
                      cf.is_active ? "" : "opacity-60"
                    }`}
                  >
                    <div className="flex min-w-0 items-start gap-3">
                      <div
                        className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${
                          isTransfer
                            ? "bg-sky-500/15 text-sky-600 dark:text-sky-400"
                            : isDeposit
                              ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                              : "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                        }`}
                      >
                        {isTransfer ? (
                          <ArrowLeftRight className="h-4 w-4" />
                        ) : isDeposit ? (
                          <ArrowDownLeft className="h-4 w-4" />
                        ) : (
                          <ArrowUpRight className="h-4 w-4" />
                        )}
                      </div>

                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="truncate text-sm font-semibold text-slate-900 dark:text-white">
                            {cf.title}
                          </p>
                          <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                            {CASHFLOW_FREQUENCY_LABELS[cf.frequency]}
                          </span>
                          {!cf.is_active && (
                            <span className="rounded-md bg-slate-200 px-2 py-0.5 text-[11px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-400">
                              Paused
                            </span>
                          )}
                        </div>

                        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500 dark:text-slate-400">
                          <span
                            className={
                              daysDiff < 0
                                ? "font-medium text-rose-600 dark:text-rose-400"
                                : daysDiff === 0
                                  ? "font-medium text-amber-600 dark:text-amber-400"
                                  : ""
                            }
                          >
                            Next: {formatDate(cf.next_date)}
                            {daysDiff < 0
                              ? ` (${Math.abs(daysDiff)}d overdue)`
                              : daysDiff === 0
                                ? " (Today)"
                                : ""}
                          </span>

                          {isTransfer ? (
                            <span className="inline-flex items-center gap-1 rounded-md bg-sky-500/10 px-2 py-0.5 text-[11px] font-semibold text-sky-700 dark:text-sky-300">
                              <span>
                                {account ? formatAccountLabel(account) : `Account #${cf.asset_account_id}`}
                              </span>
                              <ArrowRight className="h-3 w-3 shrink-0" />
                              <span>
                                {toAccount
                                  ? formatAccountLabel(toAccount)
                                  : linkedDebt
                                    ? `${formatAccountLabel(linkedDebt)} (${DEBT_CATEGORY_LABELS[linkedDebt.category]})`
                                    : "Missing destination"}
                              </span>
                            </span>
                          ) : (
                            <>
                              {account && (
                                <>
                                  <span>•</span>
                                  <span>{formatAccountLabel(account)}</span>
                                </>
                              )}
                              {linkedDebt && (
                                <span className="inline-flex items-center gap-1 rounded bg-sky-500/10 px-1.5 py-0.5 text-[11px] font-medium text-sky-700 dark:text-sky-300">
                                  <Link2 className="h-3 w-3" />
                                  {formatAccountLabel(linkedDebt)}
                                </span>
                              )}
                            </>
                          )}

                          {cf.end_date && (
                            <>
                              <span>•</span>
                              <span>Ends {formatDate(cf.end_date)}</span>
                            </>
                          )}
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-2 sm:justify-end">
                      <span
                        className={`text-sm font-bold tabular-nums ${
                          isTransfer
                            ? "text-sky-600 dark:text-sky-400"
                            : isDeposit
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-slate-900 dark:text-white"
                        }`}
                      >
                        {isTransfer ? "⇄ " : isDeposit ? "+" : "-"}
                        {formatCurrency(cf.amount)}
                      </span>

                      {canWrite && (
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={!cf.is_active}
                            onClick={() => {
                              setErrorMsg(null);
                              setPostTarget(cf);
                            }}
                            className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1.5 text-xs font-semibold text-emerald-700 transition hover:bg-emerald-500/20 disabled:cursor-not-allowed disabled:opacity-45 dark:text-emerald-300"
                          >
                            <Play className="h-3 w-3" />
                            Post Now
                          </button>

                          <button
                            type="button"
                            onClick={() => openEditModal(cf)}
                            aria-label={`Edit ${cf.title}`}
                            title="Edit schedule"
                            className="rounded-lg border border-slate-200 p-1.5 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                          </button>

                          <button
                            type="button"
                            onClick={() => void handleToggleActive(cf)}
                            aria-label={cf.is_active ? `Pause ${cf.title}` : `Resume ${cf.title}`}
                            title={cf.is_active ? "Pause" : "Resume"}
                            className="rounded-lg border border-slate-200 p-1.5 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                          >
                            <Power className="h-3.5 w-3.5" />
                          </button>

                          <button
                            type="button"
                            onClick={() => setPendingDeleteCashflow(cf)}
                            aria-label={`Delete ${cf.title}`}
                            title="Delete schedule"
                            className="rounded-lg border border-rose-200 p-1.5 text-rose-600 hover:bg-rose-50 dark:border-rose-500/30 dark:text-rose-400 dark:hover:bg-rose-950/60"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Recorded transfers, deposits, and expenses — edit, reverse, or delete to reconcile
              balances
            </p>
            <select
              aria-label="Filter ledger by account"
              value={ledgerAccountFilter ?? ""}
              onChange={(e) =>
                onLedgerAccountFilterChange(e.target.value ? Number(e.target.value) : null)
              }
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200"
            >
              <option value="">All Accounts</option>
              {assets.map((acc) => (
                <option key={acc.id} value={acc.id}>
                  {formatAccountLabel(acc)}
                </option>
              ))}
            </select>
          </div>

          {ledger.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-300 p-8 text-center dark:border-slate-700">
              <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
                No ledger entries yet
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                Click &ldquo;Post Now&rdquo; on any scheduled transfer, deposit, or expense to
                record a transaction.
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-800 dark:text-slate-400">
                    <th className="pb-2.5 pr-4">Posted Date</th>
                    <th className="pb-2.5 pr-4">Title</th>
                    <th className="pb-2.5 pr-4">Account / Flow</th>
                    <th className="pb-2.5 pr-4">Type</th>
                    <th className="pb-2.5 pr-4 text-right">Amount</th>
                    <th className="pb-2.5 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {ledger.map((entry) => {
                    const account = assetsById.get(entry.asset_account_id);
                    const toAccount =
                      entry.to_asset_account_id != null
                        ? assetsById.get(entry.to_asset_account_id)
                        : undefined;
                    const linkedDebt =
                      entry.linked_debt_id != null
                        ? debtsById.get(entry.linked_debt_id)
                        : undefined;
                    const isDeposit = entry.flow_type === "deposit";
                    const isTransfer = entry.flow_type === "transfer";
                    const isReversalEntry = entry.reversed_entry_id != null;
                    const isEditOrReverseDisabled = entry.is_reversed || isReversalEntry;
                    const srcLabel = account
                      ? formatAccountLabel(account)
                      : `Account #${entry.asset_account_id}`;
                    const dstLabel = toAccount
                      ? formatAccountLabel(toAccount)
                      : linkedDebt
                        ? formatAccountLabel(linkedDebt)
                        : entry.to_asset_account_id != null
                          ? `Account #${entry.to_asset_account_id}`
                          : entry.linked_debt_id != null
                            ? `Debt #${entry.linked_debt_id}`
                            : null;

                    return (
                      <tr key={entry.id} className={entry.is_reversed ? "opacity-65" : ""}>
                        <td className="py-3 pr-4 whitespace-nowrap text-xs text-slate-600 dark:text-slate-300">
                          {formatDate(entry.posted_date)}
                        </td>
                        <td className="py-3 pr-4 font-medium text-slate-900 dark:text-white">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className={entry.is_reversed ? "line-through" : ""}>
                              {entry.title}
                            </span>
                            {entry.is_recurring ? (
                              <span className="inline-flex items-center gap-1 rounded-md bg-indigo-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700 dark:text-indigo-300">
                                <Repeat className="h-2.5 w-2.5" />
                                Recurring
                              </span>
                            ) : !isReversalEntry ? (
                              <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                                One-Time
                              </span>
                            ) : null}
                            {entry.is_reversed && (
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
                        </td>
                        <td className="py-3 pr-4 text-xs text-slate-600 dark:text-slate-300">
                          {dstLabel ? (
                            <span className="inline-flex items-center gap-1 rounded-md bg-sky-500/10 px-2 py-0.5 text-[11px] font-semibold text-sky-700 dark:text-sky-300">
                              <span>{srcLabel}</span>
                              <ArrowRight className="h-3 w-3 shrink-0" />
                              <span>{dstLabel}</span>
                            </span>
                          ) : (
                            srcLabel
                          )}
                        </td>
                        <td className="py-3 pr-4">
                          <span
                            className={`inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-semibold ${
                              isTransfer
                                ? "bg-sky-500/15 text-sky-700 dark:text-sky-300"
                                : isDeposit
                                  ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                  : "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                            }`}
                          >
                            {CASHFLOW_TYPE_LABELS[entry.flow_type]}
                          </span>
                        </td>
                        <td
                          className={`py-3 pr-4 text-right font-semibold tabular-nums whitespace-nowrap ${
                            entry.is_reversed
                              ? "text-slate-400 line-through dark:text-slate-500"
                              : isTransfer
                                ? "text-sky-600 dark:text-sky-400"
                                : isDeposit
                                  ? "text-emerald-600 dark:text-emerald-400"
                                  : "text-slate-900 dark:text-white"
                          }`}
                        >
                          {isTransfer ? "⇄ " : isDeposit ? "+" : "-"}
                          {formatCurrency(entry.amount)}
                        </td>
                        <td className="py-3 text-right whitespace-nowrap">
                          {canWrite && (
                            <div className="inline-flex items-center justify-end gap-1.5">
                              <button
                                type="button"
                                disabled={isEditOrReverseDisabled}
                                onClick={() => {
                                  setErrorMsg(null);
                                  setEditingLedgerEntry(entry);
                                }}
                                aria-label={`Edit ${entry.title}`}
                                title={
                                  entry.is_reversed
                                    ? "Cannot edit a reversed entry"
                                    : isReversalEntry
                                      ? "Cannot edit a reversal entry"
                                      : "Edit transaction"
                                }
                                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 text-xs font-medium text-slate-600 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                              >
                                <Edit3 className="h-3 w-3" />
                                Edit
                              </button>
                              <button
                                type="button"
                                disabled={isEditOrReverseDisabled}
                                onClick={() => {
                                  setErrorMsg(null);
                                  setReverseError(null);
                                  setReverseTarget(entry);
                                  setReverseDate(toIsoDate());
                                }}
                                aria-label={`Reverse ${entry.title}`}
                                title={
                                  entry.is_reversed
                                    ? "Already reversed"
                                    : isReversalEntry
                                      ? "Cannot reverse a reversal entry"
                                      : "Reverse transaction"
                                }
                                className="inline-flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-xs font-medium text-amber-700 transition hover:bg-amber-500/20 disabled:cursor-not-allowed disabled:opacity-40 dark:text-amber-300"
                              >
                                <RotateCcw className="h-3 w-3" />
                                Reverse
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  setErrorMsg(null);
                                  setDeleteLedgerTarget(entry);
                                }}
                                aria-label={`Delete ${entry.title}`}
                                title="Delete transaction"
                                className="inline-flex items-center gap-1 rounded-lg border border-rose-200 px-2 py-1 text-xs font-medium text-rose-600 transition hover:bg-rose-50 dark:border-rose-500/30 dark:text-rose-400 dark:hover:bg-rose-950/60"
                              >
                                <Trash2 className="h-3 w-3" />
                                Delete
                              </button>
                            </div>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Split Modal: Schedule Transfer vs Schedule Deposit / Expense */}
      {modalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="cashflow-modal-title"
        >
          <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-4 flex items-center justify-between">
              <h3
                id="cashflow-modal-title"
                className="text-lg font-semibold text-slate-900 dark:text-white"
              >
                {editing
                  ? modalMode === "transfer"
                    ? "Edit Scheduled Transfer"
                    : "Edit Deposit / Expense"
                  : modalMode === "transfer"
                    ? "Schedule Transfer"
                    : "Schedule Deposit / Expense"}
              </h3>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Mode Switcher Tabs */}
            <div
              role="tablist"
              aria-label="Schedule mode"
              className="mb-5 grid grid-cols-2 gap-1 rounded-xl bg-slate-100 p-1 dark:bg-slate-950"
            >
              <button
                type="button"
                role="tab"
                aria-selected={modalMode === "transfer"}
                onClick={() => handleModalModeSwitch("transfer")}
                className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold transition ${
                  modalMode === "transfer"
                    ? "bg-white text-sky-700 shadow-xs dark:bg-slate-800 dark:text-sky-300"
                    : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                }`}
              >
                <ArrowLeftRight className="h-3.5 w-3.5" />
                Schedule Transfer
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={modalMode === "deposit_expense"}
                onClick={() => handleModalModeSwitch("deposit_expense")}
                className={`inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-xs font-semibold transition ${
                  modalMode === "deposit_expense"
                    ? "bg-white text-emerald-700 shadow-xs dark:bg-slate-800 dark:text-emerald-300"
                    : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                }`}
              >
                <CalendarSync className="h-3.5 w-3.5" />
                Deposit / Expense
              </button>
            </div>

            {errorMsg && (
              <div
                role="alert"
                aria-live="assertive"
                className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
              >
                {errorMsg}
              </div>
            )}

            <form onSubmit={handleSaveCashflow} className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="sm:col-span-2">
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Title
                  </label>
                  <input
                    type="text"
                    required
                    maxLength={150}
                    placeholder={
                      modalMode === "transfer"
                        ? "e.g., Monthly Mortgage Payment or HYSA Auto-Save"
                        : "e.g., Paycheck Direct Deposit or Utility Bill"
                    }
                    value={form.title}
                    onChange={(e) => setForm({ ...form, title: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                {modalMode === "transfer" ? (
                  <>
                    <div>
                      <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                        From Account
                      </label>
                      <select
                        required
                        value={form.asset_account_id}
                        onChange={(e) => handleFromAccountChange(e.target.value)}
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

                    <div>
                      <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                        To Account or Debt / Mortgage
                      </label>
                      <select
                        required
                        value={form.destination_key}
                        onChange={(e) => setForm({ ...form, destination_key: e.target.value })}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      >
                        <option value="">Select destination...</option>
                        {transferDestinationAssets.length > 0 && (
                          <optgroup label="Asset Accounts">
                            {transferDestinationAssets.map((acc) => (
                              <option key={`asset-${acc.id}`} value={`asset:${acc.id}`}>
                                {formatAccountLabel(acc)} ({ASSET_TYPE_LABELS[acc.account_type]} •{" "}
                                {formatCurrency(acc.balance)})
                              </option>
                            ))}
                          </optgroup>
                        )}
                        {transferDestinationDebts.length > 0 && (
                          <optgroup label="Debts & Mortgages">
                            {transferDestinationDebts.map((debt) => (
                              <option key={`debt-${debt.id}`} value={`debt:${debt.id}`}>
                                {formatAccountLabel(debt)} ({DEBT_CATEGORY_LABELS[debt.category]} •{" "}
                                {formatCurrency(debt.balance)} bal)
                              </option>
                            ))}
                          </optgroup>
                        )}
                      </select>
                    </div>

                    <div className="sm:col-span-2">
                      {!hasTransferDestinations ? (
                        <p className="rounded-lg border border-amber-500/30 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:bg-amber-950/40 dark:text-amber-300">
                          Add a second asset account (e.g., Savings or Investment) or a Debt /
                          Mortgage account to create a transfer destination.
                        </p>
                      ) : (
                        <p className="text-[11px] text-slate-500 dark:text-slate-400">
                          Posting a transfer deducts the source account and atomically credits the
                          destination account or logs a payment against the linked debt/mortgage.
                          Transfers between Checking &amp; Savings are net-zero on total liquid
                          cash.
                        </p>
                      )}
                    </div>
                  </>
                ) : (
                  <>
                    <div>
                      <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                        Type
                      </label>
                      <select
                        value={form.flow_type}
                        onChange={(e) =>
                          setForm({ ...form, flow_type: e.target.value as "deposit" | "debit" })
                        }
                        className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      >
                        <option value="deposit">Deposit (Income +)</option>
                        <option value="debit">Debit (Expense −)</option>
                      </select>
                    </div>

                    <div>
                      <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                        Account
                      </label>
                      <select
                        required
                        value={form.asset_account_id}
                        onChange={(e) => setForm({ ...form, asset_account_id: e.target.value })}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      >
                        {assets.map((acc) => (
                          <option key={acc.id} value={acc.id}>
                            {formatAccountLabel(acc)} ({formatCurrency(acc.balance)})
                          </option>
                        ))}
                      </select>
                    </div>
                  </>
                )}

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Amount ($)
                  </label>
                  <input
                    type="number"
                    step="0.01"
                    min="0.01"
                    max={MAX_MONETARY_AMOUNT}
                    required
                    value={form.amount}
                    onChange={(e) => setForm({ ...form, amount: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Frequency
                  </label>
                  <select
                    value={form.frequency}
                    onChange={(e) =>
                      setForm({ ...form, frequency: e.target.value as CashflowFrequency })
                    }
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  >
                    {CASHFLOW_FREQUENCIES.map((freq) => (
                      <option key={freq} value={freq}>
                        {CASHFLOW_FREQUENCY_LABELS[freq]}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Next Scheduled Date
                  </label>
                  <input
                    type="date"
                    required
                    value={form.next_date}
                    onChange={(e) => setForm({ ...form, next_date: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    End Date (Optional)
                  </label>
                  <input
                    type="date"
                    value={form.end_date}
                    min={form.next_date}
                    onChange={(e) => setForm({ ...form, end_date: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={saving || (modalMode === "transfer" && !hasTransferDestinations)}
                  className="rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                >
                  {saving
                    ? "Saving..."
                    : editing
                      ? "Save Changes"
                      : modalMode === "transfer"
                        ? "Create Transfer"
                        : "Create Schedule"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Confirm-Before-Post Modal */}
      {postTarget && (
        <PostTransactionModal
          cashflow={postTarget}
          assets={assets}
          debts={debts}
          onClose={() => setPostTarget(null)}
          onSuccess={(result) => {
            const entry = result.ledger_entry;
            setPostTarget(null);
            const prefix =
              entry.flow_type === "transfer" ? "⇄ " : entry.flow_type === "deposit" ? "+" : "-";
            void onChanged(
              `Posted "${entry.title}" (${prefix}${formatCurrency(entry.amount)}) to ledger.`
            );
          }}
        />
      )}

      {/* Edit Recorded Ledger Transaction Modal */}
      {editingLedgerEntry && (
        <EditLedgerEntryModal
          entry={editingLedgerEntry}
          assets={assets}
          debts={debts}
          onClose={() => setEditingLedgerEntry(null)}
          onSuccess={(updated) => {
            setEditingLedgerEntry(null);
            void onChanged(
              `Updated ledger entry "${updated.title}" (${formatCurrency(updated.amount)}) and reconciled balances.`
            );
          }}
        />
      )}

      {/* Reverse Ledger Transaction Confirmation Modal */}
      {reverseTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="reverse-ledger-title"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-4 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-500/15 text-amber-600 dark:text-amber-400">
                  <RotateCcw className="h-4 w-4" />
                </div>
                <h3
                  id="reverse-ledger-title"
                  className="text-lg font-semibold text-slate-900 dark:text-white"
                >
                  Reverse Transaction
                </h3>
              </div>
              <button
                type="button"
                onClick={() => {
                  setReverseTarget(null);
                  setReverseError(null);
                }}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {reverseError && (
              <div
                role="alert"
                aria-live="assertive"
                className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
              >
                {reverseError}
              </div>
            )}

            <div className="mb-4 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm dark:border-slate-800 dark:bg-slate-950/60">
              <p className="font-semibold text-slate-900 dark:text-white">{reverseTarget.title}</p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                {CASHFLOW_TYPE_LABELS[reverseTarget.flow_type]} •{" "}
                {formatCurrency(reverseTarget.amount)} • Posted{" "}
                {formatDate(reverseTarget.posted_date)}
              </p>
            </div>

            <p className="mb-4 text-xs text-slate-600 dark:text-slate-300">
              Reversing this entry marks it as <strong>Reversed</strong>, inserts a compensating
              reversal entry in the ledger, and atomically restores affected account and debt
              balances.
            </p>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                void handleConfirmReverse();
              }}
            >
              <div className="mb-5">
                <label
                  htmlFor="reverse-posted-date"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Reversal Date
                </label>
                <input
                  id="reverse-posted-date"
                  type="date"
                  required
                  value={reverseDate}
                  onChange={(e) => {
                    setReverseDate(e.target.value);
                    setReverseError(null);
                  }}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>

              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setReverseTarget(null);
                    setReverseError(null);
                  }}
                  className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={reversing}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-amber-600 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-500 disabled:opacity-60 dark:bg-amber-500 dark:text-slate-950 dark:hover:bg-amber-400"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  {reversing ? "Reversing..." : "Confirm Reversal"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Delete Ledger Transaction Confirmation Modal */}
      {deleteLedgerTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-ledger-title"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-4 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-rose-500/15 text-rose-600 dark:text-rose-400">
                  <Trash2 className="h-4 w-4" />
                </div>
                <h3
                  id="delete-ledger-title"
                  className="text-lg font-semibold text-slate-900 dark:text-white"
                >
                  Delete Ledger Transaction
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setDeleteLedgerTarget(null)}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mb-4 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm dark:border-slate-800 dark:bg-slate-950/60">
              <p className="font-semibold text-slate-900 dark:text-white">
                {deleteLedgerTarget.title}
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                {CASHFLOW_TYPE_LABELS[deleteLedgerTarget.flow_type]} •{" "}
                {formatCurrency(deleteLedgerTarget.amount)} • Posted{" "}
                {formatDate(deleteLedgerTarget.posted_date)}
              </p>
            </div>

            <p className="mb-5 text-xs text-slate-600 dark:text-slate-300">
              {deleteLedgerTarget.is_reversed || deleteLedgerTarget.reversed_entry_id != null
                ? "This entry's balance impact was already reversed. Deleting it removes the ledger record without altering current balances."
                : "Deleting this entry permanently removes it from the ledger and atomically rolls back its effect on account and linked debt balances."}
            </p>

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeleteLedgerTarget(null)}
                className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deletingLedger}
                onClick={() => void handleConfirmDeleteLedger()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-500 disabled:opacity-60"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {deletingLedger ? "Deleting..." : "Delete Entry"}
              </button>
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog
        open={pendingDeleteCashflow !== null}
        title="Delete Scheduled Cashflow"
        description={
          pendingDeleteCashflow
            ? `Delete scheduled cashflow "${pendingDeleteCashflow.title}"? Past ledger entries are kept.`
            : ""
        }
        confirmLabel="Delete Schedule"
        busyLabel="Deleting..."
        tone="danger"
        busy={deletingCashflow}
        onConfirm={confirmDeleteCashflow}
        onCancel={() => setPendingDeleteCashflow(null)}
      />
    </section>
  );
}
