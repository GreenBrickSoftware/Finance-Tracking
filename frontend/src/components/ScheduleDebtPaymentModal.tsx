import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  Calendar,
  CalendarClock,
  Edit3,
  Landmark,
  Plus,
  Power,
  Trash2,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { useCanWrite } from "../contexts/AuthRoleContext";
import { useModalBehavior } from "../hooks/useModalBehavior";
import { ConfirmDialog } from "./ConfirmDialog";
import type { NavSection } from "./Layout";
import { ScheduledDebtChargesPanel } from "./ScheduledDebtChargesPanel";
import type {
  AssetAccountResponse,
  CashflowFrequency,
  DebtAccountResponse,
  ScheduledCashflowCreate,
  ScheduledCashflowResponse,
  ScheduledCashflowUpdate,
  ScheduledDebtChargeResponse,
} from "../types/api";
import {
  ASSET_TYPE_LABELS,
  CASHFLOW_FREQUENCIES,
  CASHFLOW_FREQUENCY_LABELS,
  DEBT_CATEGORY_LABELS,
  daysUntilDate,
  formatAccountLabel,
  formatCurrency,
  formatDate,
  getDefaultNextPaymentDate,
  ordinalDay,
} from "../utils/format";
import {
  MAX_MONETARY_AMOUNT,
  MAX_TITLE_LENGTH,
  isValidIsoDate,
  roundMoney,
} from "../utils/validation";

export type DebtScheduleModalTab = "payments" | "charges";

interface ScheduleDebtPaymentModalProps {
  debt: DebtAccountResponse;
  assets: AssetAccountResponse[];
  existingSchedules: ScheduledCashflowResponse[];
  existingCharges: ScheduledDebtChargeResponse[];
  schedulesLoadError?: boolean;
  chargesLoadError?: boolean;
  initialTab?: DebtScheduleModalTab;
  onClose: () => void;
  onChanged: (statusMessage: string) => Promise<void>;
  onNavigate?: (section: NavSection) => void;
}

interface ScheduleFormState {
  asset_account_id: string;
  title: string;
  amount: string;
  frequency: CashflowFrequency;
  next_date: string;
  end_date: string;
  is_active: boolean;
}

function buildDefaultTitle(debtName: string): string {
  const base = `${debtName.trim()} Payment`;
  return base.length <= 150 ? base : base.slice(0, 150).trimEnd();
}

export function ScheduleDebtPaymentModal({
  debt,
  assets,
  existingSchedules,
  existingCharges,
  schedulesLoadError = false,
  chargesLoadError = false,
  initialTab = "payments",
  onClose,
  onChanged,
  onNavigate,
}: ScheduleDebtPaymentModalProps) {
  const [activeTab, setActiveTab] = useState<DebtScheduleModalTab>(initialTab);
  const [editingSchedule, setEditingSchedule] = useState<ScheduledCashflowResponse | null>(null);
  const [showAddForm, setShowAddForm] = useState<boolean>(
    !schedulesLoadError && existingSchedules.length === 0
  );
  const canWrite = useCanWrite();
  const [saving, setSaving] = useState(false);
  const [busyScheduleId, setBusyScheduleId] = useState<number | null>(null);
  const [pendingDeleteSchedule, setPendingDeleteSchedule] = useState<ScheduledCashflowResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [modalStatusMsg, setModalStatusMsg] = useState<string | null>(null);

  const assetsById = useMemo(() => new Map(assets.map((a) => [a.id, a])), [assets]);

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
          (editingSchedule != null && a.id === editingSchedule.asset_account_id))
    );
    return {
      bankAccounts: bank,
      otherSelectableAccounts: other,
      selectableAssets: [...bank, ...other],
    };
  }, [assets, editingSchedule]);

  const defaultBankAccountId = useMemo(
    () => (bankAccounts.length === 1 ? String(bankAccounts[0].id) : ""),
    [bankAccounts]
  );

  const buildFreshForm = (): ScheduleFormState => ({
    asset_account_id: defaultBankAccountId,
    title: buildDefaultTitle(debt.name),
    amount: debt.min_payment > 0 ? debt.min_payment.toFixed(2) : "",
    frequency: "monthly",
    next_date: getDefaultNextPaymentDate(debt.due_day),
    end_date: "",
    is_active: true,
  });

  const [form, setForm] = useState<ScheduleFormState>(() => buildFreshForm());

  const sortedSchedules = useMemo(() => {
    return [...existingSchedules].sort((a, b) => {
      if (a.is_active !== b.is_active) {
        return a.is_active ? -1 : 1;
      }
      const dateCmp = a.next_date.localeCompare(b.next_date);
      return dateCmp !== 0 ? dateCmp : a.id - b.id;
    });
  }, [existingSchedules]);

  // If all schedules were removed while the modal is open, show the create form automatically
  // unless existing schedule data failed to load.
  useEffect(() => {
    if (
      !schedulesLoadError &&
      existingSchedules.length === 0 &&
      editingSchedule === null &&
      !showAddForm
    ) {
      setForm({
        asset_account_id: defaultBankAccountId,
        title: buildDefaultTitle(debt.name),
        amount: debt.min_payment > 0 ? debt.min_payment.toFixed(2) : "",
        frequency: "monthly",
        next_date: getDefaultNextPaymentDate(debt.due_day),
        end_date: "",
        is_active: true,
      });
      setShowAddForm(true);
    }
  }, [
    debt.due_day,
    debt.min_payment,
    debt.name,
    defaultBankAccountId,
    editingSchedule,
    existingSchedules.length,
    schedulesLoadError,
    showAddForm,
  ]);

  useModalBehavior(
    true,
    onClose,
    saving || busyScheduleId !== null || pendingDeleteSchedule !== null
  );

  const formVisible =
    canWrite &&
    !schedulesLoadError &&
    (editingSchedule !== null || showAddForm || sortedSchedules.length === 0);
  const hasAnySelectableAccount = selectableAssets.length > 0;

  function openNewScheduleForm() {
    setEditingSchedule(null);
    setErrorMsg(null);
    setModalStatusMsg(null);
    setForm(buildFreshForm());
    setShowAddForm(true);
  }

  function startEditSchedule(schedule: ScheduledCashflowResponse) {
    setEditingSchedule(schedule);
    setShowAddForm(false);
    setErrorMsg(null);
    setModalStatusMsg(null);
    setForm({
      asset_account_id: String(schedule.asset_account_id),
      title: schedule.title,
      amount: schedule.amount.toFixed(2),
      frequency: schedule.frequency,
      next_date: schedule.next_date.slice(0, 10),
      end_date: schedule.end_date ? schedule.end_date.slice(0, 10) : "",
      is_active: schedule.is_active,
    });
  }

  function handleCancelForm() {
    setErrorMsg(null);
    if (sortedSchedules.length === 0) {
      onClose();
      return;
    }
    setEditingSchedule(null);
    setShowAddForm(false);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    setModalStatusMsg(null);

    if (schedulesLoadError) {
      setErrorMsg(
        "Existing schedules or bank accounts failed to load. Close and reload debt accounts before modifying schedules."
      );
      return;
    }

    const trimmedTitle = form.title.trim();
    const assetId = Number.parseInt(form.asset_account_id, 10);
    const amount = Number.parseFloat(form.amount);

    if (!trimmedTitle) {
      setErrorMsg("Description is required.");
      return;
    }
    if (trimmedTitle.length > MAX_TITLE_LENGTH) {
      setErrorMsg(`Description must be ${MAX_TITLE_LENGTH} characters or fewer.`);
      return;
    }
    if (!Number.isInteger(assetId) || !selectableAssets.some((a) => a.id === assetId)) {
      setErrorMsg("Please select a valid source bank account.");
      return;
    }
    if (!Number.isFinite(amount) || amount <= 0 || amount > MAX_MONETARY_AMOUNT) {
      setErrorMsg("Payment amount must be between $0.01 and $999,999,999.99.");
      return;
    }
    const roundedAmount = roundMoney(amount);
    if (roundedAmount < 0.01 || roundedAmount > MAX_MONETARY_AMOUNT) {
      setErrorMsg("Payment amount must be between $0.01 and $999,999,999.99.");
      return;
    }
    if (!isValidIsoDate(form.next_date)) {
      setErrorMsg("Please select a valid next payment date.");
      return;
    }
    if (form.end_date) {
      if (!isValidIsoDate(form.end_date)) {
        setErrorMsg("Please select a valid end date.");
        return;
      }
      if (form.end_date < form.next_date) {
        setErrorMsg("End date cannot be earlier than the next payment date.");
        return;
      }
    }

    setSaving(true);
    try {
      if (editingSchedule) {
        const updatePayload: ScheduledCashflowUpdate = {
          asset_account_id: assetId,
          to_asset_account_id: null,
          linked_debt_id: debt.id,
          title: trimmedTitle,
          flow_type: editingSchedule.flow_type === "transfer" ? "transfer" : "debit",
          amount: roundedAmount,
          frequency: form.frequency,
          next_date: form.next_date,
          end_date: form.end_date ? form.end_date : null,
          is_active: form.is_active,
        };
        await api.updateCashflow(editingSchedule.id, updatePayload);
        const msg = `Updated scheduled payment "${trimmedTitle}" for ${formatAccountLabel(debt)}.`;
        setEditingSchedule(null);
        setShowAddForm(false);
        await onChanged(msg);
        setModalStatusMsg(msg);
      } else {
        const createPayload: ScheduledCashflowCreate = {
          asset_account_id: assetId,
          to_asset_account_id: null,
          linked_debt_id: debt.id,
          title: trimmedTitle,
          flow_type: "debit",
          amount: roundedAmount,
          frequency: form.frequency,
          next_date: form.next_date,
          end_date: form.end_date ? form.end_date : null,
          is_active: true,
        };
        await api.createCashflow(createPayload);
        await onChanged(
          `Scheduled ${CASHFLOW_FREQUENCY_LABELS[form.frequency].toLowerCase()} payment of ${formatCurrency(
            createPayload.amount
          )} for ${formatAccountLabel(debt)}.`
        );
        onClose();
      }
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError ? err.message : "Failed to save scheduled payment."
      );
    } finally {
      setSaving(false);
    }
  }

  async function handleToggleActive(schedule: ScheduledCashflowResponse) {
    setErrorMsg(null);
    setModalStatusMsg(null);
    setBusyScheduleId(schedule.id);
    try {
      await api.updateCashflow(schedule.id, { is_active: !schedule.is_active });
      const msg = schedule.is_active
        ? `Paused scheduled payment "${schedule.title}".`
        : `Resumed scheduled payment "${schedule.title}".`;
      if (editingSchedule?.id === schedule.id) {
        setForm((prev) => ({ ...prev, is_active: !schedule.is_active }));
        setEditingSchedule({ ...schedule, is_active: !schedule.is_active });
      }
      await onChanged(msg);
      setModalStatusMsg(msg);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError ? err.message : "Failed to update schedule status."
      );
    } finally {
      setBusyScheduleId(null);
    }
  }

  async function confirmDeleteSchedule() {
    if (!pendingDeleteSchedule) return;
    const schedule = pendingDeleteSchedule;
    setErrorMsg(null);
    setModalStatusMsg(null);
    setBusyScheduleId(schedule.id);
    try {
      await api.deleteCashflow(schedule.id);
      if (editingSchedule?.id === schedule.id) {
        setEditingSchedule(null);
        setShowAddForm(false);
      }
      setPendingDeleteSchedule(null);
      const msg = `Deleted scheduled payment "${schedule.title}".`;
      await onChanged(msg);
      setModalStatusMsg(msg);
    } catch (err) {
      setPendingDeleteSchedule(null);
      setErrorMsg(
        err instanceof ApiError ? err.message : "Failed to delete scheduled payment."
      );
    } finally {
      setBusyScheduleId(null);
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="schedule-debt-payment-title"
    >
      <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        {/* Header */}
        <div className="mb-4 flex items-start justify-between gap-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
              <CalendarClock className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <h2
                id="schedule-debt-payment-title"
                className="text-lg font-semibold text-slate-900 dark:text-white"
              >
                {activeTab === "charges"
                  ? "Scheduled Estimated Charges"
                  : sortedSchedules.length > 0 && !editingSchedule && !showAddForm
                    ? "Scheduled Payments"
                    : editingSchedule
                      ? "Edit Scheduled Payment"
                      : "Schedule Recurring Payment"}
              </h2>
              <p className="truncate text-xs text-slate-500 dark:text-slate-400">
                {formatAccountLabel(debt)} · {DEBT_CATEGORY_LABELS[debt.category]}
              </p>
            </div>
          </div>

          <button
            type="button"
            disabled={saving || busyScheduleId !== null}
            onClick={onClose}
            aria-label="Close modal"
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Mode Tabs: Recurring Payments vs Estimated Charges */}
        <div
          role="tablist"
          aria-label="Debt schedule type"
          className="mb-4 grid grid-cols-2 rounded-xl bg-slate-100 p-1 dark:bg-slate-950"
        >
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "payments"}
            onClick={() => setActiveTab("payments")}
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              activeTab === "payments"
                ? "bg-white text-emerald-700 shadow-xs dark:bg-slate-800 dark:text-emerald-300"
                : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
            }`}
          >
            Recurring Payments ({existingSchedules.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "charges"}
            onClick={() => setActiveTab("charges")}
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
              activeTab === "charges"
                ? "bg-white text-violet-700 shadow-xs dark:bg-slate-800 dark:text-violet-300"
                : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
            }`}
          >
            Estimated Charges ({existingCharges.length})
          </button>
        </div>

        {/* Target Debt Summary Strip */}
        <div className="mb-4 grid grid-cols-3 gap-2.5 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs dark:border-slate-800 dark:bg-slate-950/60">
          <div>
            <p className="text-slate-500 dark:text-slate-400">Balance</p>
            <p className="mt-0.5 text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
              {formatCurrency(debt.balance)}
            </p>
          </div>
          <div>
            <p className="text-slate-500 dark:text-slate-400">Min Payment</p>
            <p className="mt-0.5 text-sm font-semibold tabular-nums text-slate-900 dark:text-white">
              {formatCurrency(debt.min_payment)}
              <span className="text-[11px] font-normal text-slate-500 dark:text-slate-400">
                {" "}
                / mo
              </span>
            </p>
          </div>
          <div>
            <p className="text-slate-500 dark:text-slate-400">Due Day</p>
            <p className="mt-0.5 inline-flex items-center gap-1 text-sm font-semibold text-amber-700 dark:text-amber-300">
              <Calendar className="h-3.5 w-3.5" />
              {ordinalDay(debt.due_day)}
            </p>
          </div>
        </div>

        {activeTab === "charges" ? (
          chargesLoadError ? (
            <div className="space-y-4">
              <div className="rounded-xl border border-amber-500/40 bg-amber-50 px-3.5 py-3 text-xs text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/50 dark:text-amber-200">
                Existing estimated debt charges failed to load. Close this dialog and reload debt
                accounts before adding or editing charges to avoid duplicates.
              </div>
              <div className="flex justify-end border-t border-slate-200 pt-4 dark:border-slate-800">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                >
                  Close
                </button>
              </div>
            </div>
          ) : (
            <ScheduledDebtChargesPanel
              debt={debt}
              existingCharges={existingCharges}
              onChanged={onChanged}
              onClose={onClose}
            />
          )
        ) : (
          <>

        {schedulesLoadError && (
          <div className="mb-4 rounded-xl border border-amber-500/40 bg-amber-50 px-3.5 py-3 text-xs text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/50 dark:text-amber-200">
            Existing scheduled payments or bank accounts failed to load. Close this dialog and
            reload debt accounts before creating or editing schedules to avoid duplicates.
          </div>
        )}

        {errorMsg && (
          <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
            {errorMsg}
          </div>
        )}

        {modalStatusMsg && (
          <div className="mb-4 rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
            {modalStatusMsg}
          </div>
        )}

        {/* Existing Linked Schedules */}
        {sortedSchedules.length > 0 && (
          <div className="mb-5 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                Existing Schedules ({sortedSchedules.length})
              </h3>
              {canWrite && !showAddForm && (
                <button
                  type="button"
                  disabled={saving || busyScheduleId !== null}
                  onClick={openNewScheduleForm}
                  className="inline-flex items-center gap-1 rounded-lg bg-emerald-500/10 px-2.5 py-1 text-xs font-semibold text-emerald-700 transition hover:bg-emerald-500/20 disabled:opacity-50 dark:text-emerald-300"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Add Another Schedule
                </button>
              )}
            </div>

            <ul className="space-y-2">
              {sortedSchedules.map((schedule) => {
                const sourceAsset = assetsById.get(schedule.asset_account_id);
                const daysDiff = daysUntilDate(schedule.next_date);
                const isBusy = busyScheduleId === schedule.id;
                const isEditingThis = editingSchedule?.id === schedule.id;

                return (
                  <li
                    key={schedule.id}
                    className={`rounded-xl border p-3 transition ${
                      isEditingThis
                        ? "border-emerald-500 bg-emerald-50/50 dark:border-emerald-500/60 dark:bg-emerald-950/20"
                        : schedule.is_active
                          ? "border-slate-200 bg-slate-50/70 dark:border-slate-800 dark:bg-slate-950/50"
                          : "border-slate-200/80 bg-slate-50/40 opacity-75 dark:border-slate-800/70 dark:bg-slate-950/30"
                    }`}
                  >
                    <div className="flex flex-col justify-between gap-2.5 sm:flex-row sm:items-start">
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="truncate text-sm font-semibold text-slate-900 dark:text-white">
                            {schedule.title}
                          </span>
                          <span className="rounded-md bg-slate-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                            {CASHFLOW_FREQUENCY_LABELS[schedule.frequency]}
                          </span>
                          <span
                            className={`rounded-md px-1.5 py-0.5 text-[10px] font-semibold ${
                              schedule.is_active
                                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                            }`}
                          >
                            {schedule.is_active ? "Active" : "Paused"}
                          </span>
                        </div>

                        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-slate-500 dark:text-slate-400">
                          <span className="inline-flex items-center gap-1">
                            <Landmark className="h-3 w-3 shrink-0 text-slate-400" />
                            {sourceAsset
                              ? formatAccountLabel(sourceAsset)
                              : `Account #${schedule.asset_account_id}`}
                          </span>
                          <span>•</span>
                          <span
                            className={
                              schedule.is_active && daysDiff < 0
                                ? "font-medium text-rose-600 dark:text-rose-400"
                                : schedule.is_active && daysDiff === 0
                                  ? "font-medium text-amber-600 dark:text-amber-400"
                                  : ""
                            }
                          >
                            Next: {formatDate(schedule.next_date)}
                            {schedule.is_active && daysDiff < 0
                              ? ` (${Math.abs(daysDiff)}d overdue)`
                              : schedule.is_active && daysDiff === 0
                                ? " (Today)"
                                : ""}
                          </span>
                          {schedule.end_date && (
                            <>
                              <span>•</span>
                              <span>Ends {formatDate(schedule.end_date)}</span>
                            </>
                          )}
                        </div>
                      </div>

                      <div className="flex items-center justify-between gap-2 sm:flex-col sm:items-end">
                        <span className="text-sm font-bold tabular-nums text-slate-900 dark:text-white">
                          {formatCurrency(schedule.amount)}
                        </span>

                        {canWrite && (
                          <div className="flex items-center gap-1">
                            <button
                              type="button"
                              disabled={saving || isBusy}
                              onClick={() => startEditSchedule(schedule)}
                              aria-label={`Edit ${schedule.title}`}
                              title="Edit schedule"
                              className="rounded-lg border border-slate-200 bg-white p-1.5 text-slate-600 transition hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
                            >
                              <Edit3 className="h-3.5 w-3.5" />
                            </button>

                            <button
                              type="button"
                              disabled={saving || isBusy}
                              onClick={() => void handleToggleActive(schedule)}
                              aria-label={
                                schedule.is_active
                                  ? `Pause ${schedule.title}`
                                  : `Resume ${schedule.title}`
                              }
                              title={schedule.is_active ? "Pause schedule" : "Resume schedule"}
                              className={`rounded-lg border p-1.5 transition disabled:opacity-50 ${
                                schedule.is_active
                                  ? "border-slate-200 bg-white text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
                                  : "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 hover:bg-emerald-500/20 dark:text-emerald-300"
                              }`}
                            >
                              <Power className="h-3.5 w-3.5" />
                            </button>

                            <button
                              type="button"
                              disabled={saving || isBusy}
                              onClick={() => setPendingDeleteSchedule(schedule)}
                              aria-label={`Delete ${schedule.title}`}
                              title="Delete schedule"
                              className="rounded-lg border border-rose-200 bg-white p-1.5 text-rose-600 transition hover:bg-rose-50 disabled:opacity-50 dark:border-rose-500/30 dark:bg-slate-900 dark:text-rose-400 dark:hover:bg-rose-950/60"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        )}
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        {/* Create / Edit Recurring Payment Form */}
        {formVisible ? (
          <form
            onSubmit={handleSubmit}
            className={`space-y-4 ${
              sortedSchedules.length > 0
                ? "border-t border-slate-200 pt-4 dark:border-slate-800"
                : ""
            }`}
          >
            {sortedSchedules.length > 0 && (
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
                  {editingSchedule ? `Editing "${editingSchedule.title}"` : "New Recurring Payment"}
                </h3>
                <button
                  type="button"
                  onClick={handleCancelForm}
                  className="text-xs font-medium text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
                >
                  Cancel
                </button>
              </div>
            )}

            {bankAccounts.length === 0 && (
              <div className="rounded-xl border border-amber-500/35 bg-amber-50/80 p-3 text-xs text-amber-900 dark:border-amber-500/30 dark:bg-amber-950/40 dark:text-amber-200">
                <p className="font-semibold">No bank accounts found yet</p>
                <p className="mt-0.5 text-amber-800/90 dark:text-amber-200/80">
                  Add a checking or savings account on the Banking page to schedule recurring debt
                  payments from your bank account.
                </p>
                {onNavigate && (
                  <button
                    type="button"
                    onClick={() => {
                      onClose();
                      onNavigate("banking");
                    }}
                    className="mt-2 inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-white px-2.5 py-1 text-xs font-semibold text-amber-800 transition hover:bg-amber-100 dark:bg-slate-900 dark:text-amber-200 dark:hover:bg-amber-950/60"
                  >
                    <Landmark className="h-3.5 w-3.5" />
                    Go to Banking
                  </button>
                )}
              </div>
            )}

            <div className="grid gap-4 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label
                  htmlFor="schedule-source-asset"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Source Bank Account
                </label>
                <select
                  id="schedule-source-asset"
                  required
                  disabled={!hasAnySelectableAccount || saving}
                  value={form.asset_account_id}
                  onChange={(e) => setForm({ ...form, asset_account_id: e.target.value })}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 disabled:cursor-not-allowed disabled:opacity-60 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                >
                  {!hasAnySelectableAccount ? (
                    <option value="">No bank accounts available</option>
                  ) : (
                    <>
                      <option value="">Select a bank account...</option>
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
                    </>
                  )}
                </select>
              </div>

              <div className="sm:col-span-2">
                <label
                  htmlFor="schedule-title"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Description
                </label>
                <input
                  id="schedule-title"
                  type="text"
                  required
                  maxLength={150}
                  disabled={saving}
                  placeholder={`e.g., ${debt.name} Payment`}
                  value={form.title}
                  onChange={(e) => setForm({ ...form, title: e.target.value })}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>

              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label
                    htmlFor="schedule-amount"
                    className="block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Amount ($)
                  </label>
                  {debt.min_payment > 0 && (
                    <button
                      type="button"
                      disabled={saving}
                      onClick={() => setForm({ ...form, amount: debt.min_payment.toFixed(2) })}
                      className="text-xs font-medium text-emerald-600 hover:underline dark:text-emerald-400"
                    >
                      Min ({formatCurrency(debt.min_payment)})
                    </button>
                  )}
                </div>
                <input
                  id="schedule-amount"
                  type="number"
                  step="0.01"
                  min="0.01"
                  max={MAX_MONETARY_AMOUNT}
                  required
                  disabled={saving}
                  placeholder="0.00"
                  value={form.amount}
                  onChange={(e) => setForm({ ...form, amount: e.target.value })}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>

              <div>
                <label
                  htmlFor="schedule-frequency"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Frequency
                </label>
                <select
                  id="schedule-frequency"
                  disabled={saving}
                  value={form.frequency}
                  onChange={(e) =>
                    setForm({ ...form, frequency: e.target.value as CashflowFrequency })
                  }
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                >
                  {CASHFLOW_FREQUENCIES.map((freq) => (
                    <option key={freq} value={freq}>
                      {CASHFLOW_FREQUENCY_LABELS[freq]}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label
                  htmlFor="schedule-next-date"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Next / Start Date
                </label>
                <input
                  id="schedule-next-date"
                  type="date"
                  required
                  disabled={saving}
                  value={form.next_date}
                  onChange={(e) => setForm({ ...form, next_date: e.target.value })}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>

              <div>
                <label
                  htmlFor="schedule-end-date"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  End Date (Optional)
                </label>
                <input
                  id="schedule-end-date"
                  type="date"
                  min={form.next_date || undefined}
                  disabled={saving}
                  value={form.end_date}
                  onChange={(e) => setForm({ ...form, end_date: e.target.value })}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>
            </div>

            <p className="text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">
              Linked to <span className="font-semibold text-slate-700 dark:text-slate-200">{formatAccountLabel(debt)}</span>.
              When posted in the Cashflow Scheduler, it debits the source bank account and records a
              payment toward this debt automatically.
            </p>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                disabled={saving}
                onClick={handleCancelForm}
                className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={saving || !hasAnySelectableAccount}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                <CalendarClock className="h-4 w-4" />
                {saving
                  ? "Saving..."
                  : editingSchedule
                    ? "Save Changes"
                    : "Schedule Payment"}
              </button>
            </div>
          </form>
        ) : (
          <>
            {!canWrite && sortedSchedules.length === 0 && !schedulesLoadError && (
              <p className="mb-4 text-sm text-slate-500 dark:text-slate-400">
                No scheduled payments configured for this debt.
              </p>
            )}
            <div className="flex justify-end border-t border-slate-200 pt-4 dark:border-slate-800">
              <button
                type="button"
                onClick={onClose}
                className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                Done
              </button>
            </div>
          </>
        )}
          </>
        )}
      </div>

      <ConfirmDialog
        open={pendingDeleteSchedule !== null}
        title="Delete Scheduled Payment"
        description={
          pendingDeleteSchedule
            ? `Delete scheduled payment "${pendingDeleteSchedule.title}"? Past ledger entries are kept.`
            : ""
        }
        confirmLabel="Delete Schedule"
        busyLabel="Deleting..."
        tone="danger"
        busy={busyScheduleId !== null}
        onConfirm={confirmDeleteSchedule}
        onCancel={() => setPendingDeleteSchedule(null)}
      />
    </div>
  );
}
