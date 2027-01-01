import { useEffect, useMemo, useState, type FormEvent } from "react";
import { CalendarClock, Edit3, Plus, Power, Trash2 } from "lucide-react";
import { ApiError, api } from "../api/client";
import { useCanWrite } from "../contexts/AuthRoleContext";
import { ConfirmDialog } from "./ConfirmDialog";
import type {
  CashflowFrequency,
  DebtAccountResponse,
  ScheduledDebtChargeCreate,
  ScheduledDebtChargeResponse,
  ScheduledDebtChargeUpdate,
} from "../types/api";
import {
  CASHFLOW_FREQUENCIES,
  CASHFLOW_FREQUENCY_LABELS,
  daysUntilDate,
  formatAccountLabel,
  formatCurrency,
  formatDate,
  getDefaultNextPaymentDate,
} from "../utils/format";

interface ScheduledDebtChargesPanelProps {
  debt: DebtAccountResponse;
  existingCharges: ScheduledDebtChargeResponse[];
  onChanged: (statusMessage: string) => Promise<void>;
  onClose: () => void;
}

interface ChargeFormState {
  title: string;
  estimated_amount: string;
  frequency: CashflowFrequency;
  next_date: string;
  end_date: string;
  note: string;
  is_active: boolean;
}

function buildDefaultChargeTitle(debtName: string): string {
  const base = `${debtName.trim()} Estimated Spend`;
  return base.length <= 150 ? base : base.slice(0, 150).trimEnd();
}

export function ScheduledDebtChargesPanel({
  debt,
  existingCharges,
  onChanged,
  onClose,
}: ScheduledDebtChargesPanelProps) {
  const [editingCharge, setEditingCharge] = useState<ScheduledDebtChargeResponse | null>(null);
  const [showAddForm, setShowAddForm] = useState<boolean>(existingCharges.length === 0);
  const canWrite = useCanWrite();
  const [saving, setSaving] = useState(false);
  const [busyChargeId, setBusyChargeId] = useState<number | null>(null);
  const [pendingDeleteCharge, setPendingDeleteCharge] = useState<ScheduledDebtChargeResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const buildFreshForm = (): ChargeFormState => ({
    title: buildDefaultChargeTitle(debt.name),
    estimated_amount: "",
    frequency: "monthly",
    next_date: getDefaultNextPaymentDate(debt.due_day),
    end_date: "",
    note: "",
    is_active: true,
  });

  const [form, setForm] = useState<ChargeFormState>(() => buildFreshForm());

  const sortedCharges = useMemo(() => {
    return [...existingCharges].sort((a, b) => {
      if (a.is_active !== b.is_active) {
        return a.is_active ? -1 : 1;
      }
      const dateCmp = a.next_date.localeCompare(b.next_date);
      return dateCmp !== 0 ? dateCmp : a.id - b.id;
    });
  }, [existingCharges]);

  useEffect(() => {
    if (existingCharges.length === 0 && editingCharge === null && !showAddForm) {
      setForm({
        title: buildDefaultChargeTitle(debt.name),
        estimated_amount: "",
        frequency: "monthly",
        next_date: getDefaultNextPaymentDate(debt.due_day),
        end_date: "",
        note: "",
        is_active: true,
      });
      setShowAddForm(true);
    }
  }, [debt.due_day, debt.name, editingCharge, existingCharges.length, showAddForm]);

  const formVisible = canWrite && (editingCharge !== null || showAddForm || sortedCharges.length === 0);

  function openNewChargeForm() {
    setEditingCharge(null);
    setErrorMsg(null);
    setStatusMsg(null);
    setForm(buildFreshForm());
    setShowAddForm(true);
  }

  function startEditCharge(charge: ScheduledDebtChargeResponse) {
    setEditingCharge(charge);
    setShowAddForm(false);
    setErrorMsg(null);
    setStatusMsg(null);
    setForm({
      title: charge.title,
      estimated_amount: charge.estimated_amount.toFixed(2),
      frequency: charge.frequency,
      next_date: charge.next_date.slice(0, 10),
      end_date: charge.end_date ? charge.end_date.slice(0, 10) : "",
      note: charge.note ?? "",
      is_active: charge.is_active,
    });
  }

  function handleCancelForm() {
    setErrorMsg(null);
    if (sortedCharges.length === 0) {
      onClose();
      return;
    }
    setEditingCharge(null);
    setShowAddForm(false);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);
    setStatusMsg(null);

    const trimmedTitle = form.title.trim();
    const amount = Number.parseFloat(form.estimated_amount);

    if (!trimmedTitle) {
      setErrorMsg("Description is required.");
      return;
    }
    if (!Number.isFinite(amount) || amount <= 0) {
      setErrorMsg("Estimated charge amount must be greater than $0.00.");
      return;
    }
    if (!form.next_date) {
      setErrorMsg("Please select a next estimated charge date.");
      return;
    }
    if (form.end_date && form.end_date < form.next_date) {
      setErrorMsg("End date cannot be earlier than the next date.");
      return;
    }

    setSaving(true);
    try {
      if (editingCharge) {
        const updatePayload: ScheduledDebtChargeUpdate = {
          title: trimmedTitle,
          estimated_amount: Number(amount.toFixed(2)),
          frequency: form.frequency,
          next_date: form.next_date,
          end_date: form.end_date ? form.end_date : null,
          note: form.note.trim() ? form.note.trim() : null,
          is_active: form.is_active,
        };
        await api.updateDebtCharge(editingCharge.id, updatePayload);
        const msg = `Updated estimated charge "${trimmedTitle}" for ${formatAccountLabel(debt)}.`;
        setEditingCharge(null);
        setShowAddForm(false);
        await onChanged(msg);
        setStatusMsg(msg);
      } else {
        const createPayload: ScheduledDebtChargeCreate = {
          title: trimmedTitle,
          estimated_amount: Number(amount.toFixed(2)),
          frequency: form.frequency,
          next_date: form.next_date,
          end_date: form.end_date ? form.end_date : null,
          note: form.note.trim() ? form.note.trim() : null,
          is_active: true,
        };
        await api.createDebtCharge(debt.id, createPayload);
        const msg = `Scheduled ${CASHFLOW_FREQUENCY_LABELS[form.frequency].toLowerCase()} estimated charge of ${formatCurrency(
          createPayload.estimated_amount
        )} for ${formatAccountLabel(debt)}.`;
        setShowAddForm(false);
        await onChanged(msg);
        setStatusMsg(msg);
      }
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError ? err.message : "Failed to save estimated debt charge."
      );
    } finally {
      setSaving(false);
    }
  }

  async function handleToggleActive(charge: ScheduledDebtChargeResponse) {
    setErrorMsg(null);
    setStatusMsg(null);
    setBusyChargeId(charge.id);
    try {
      await api.updateDebtCharge(charge.id, { is_active: !charge.is_active });
      const msg = charge.is_active
        ? `Paused estimated charge "${charge.title}".`
        : `Resumed estimated charge "${charge.title}".`;
      if (editingCharge?.id === charge.id) {
        setForm((prev) => ({ ...prev, is_active: !charge.is_active }));
        setEditingCharge({ ...charge, is_active: !charge.is_active });
      }
      await onChanged(msg);
      setStatusMsg(msg);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError ? err.message : "Failed to update estimated charge status."
      );
    } finally {
      setBusyChargeId(null);
    }
  }

  async function confirmDeleteCharge() {
    if (!pendingDeleteCharge) return;
    const charge = pendingDeleteCharge;
    setErrorMsg(null);
    setStatusMsg(null);
    setBusyChargeId(charge.id);
    try {
      await api.deleteDebtCharge(charge.id);
      if (editingCharge?.id === charge.id) {
        setEditingCharge(null);
        setShowAddForm(false);
      }
      setPendingDeleteCharge(null);
      const msg = `Deleted estimated charge "${charge.title}".`;
      await onChanged(msg);
      setStatusMsg(msg);
    } catch (err) {
      setPendingDeleteCharge(null);
      setErrorMsg(
        err instanceof ApiError ? err.message : "Failed to delete estimated debt charge."
      );
    } finally {
      setBusyChargeId(null);
    }
  }

  return (
    <div>
      {errorMsg && (
        <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          {errorMsg}
        </div>
      )}

      {statusMsg && (
        <div className="mb-4 rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-2.5 text-xs font-medium text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
          {statusMsg}
        </div>
      )}

      {sortedCharges.length > 0 && (
        <div className="mb-5 space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Scheduled Estimated Charges ({sortedCharges.length})
            </h3>
            {canWrite && !showAddForm && (
              <button
                type="button"
                disabled={saving || busyChargeId !== null}
                onClick={openNewChargeForm}
                className="inline-flex items-center gap-1 rounded-lg bg-violet-500/10 px-2.5 py-1 text-xs font-semibold text-violet-700 transition hover:bg-violet-500/20 disabled:opacity-50 dark:text-violet-300"
              >
                <Plus className="h-3.5 w-3.5" />
                Add Estimated Charge
              </button>
            )}
          </div>

          <ul className="space-y-2">
            {sortedCharges.map((charge) => {
              const daysDiff = daysUntilDate(charge.next_date);
              const isBusy = busyChargeId === charge.id;
              const isEditingThis = editingCharge?.id === charge.id;

              return (
                <li
                  key={charge.id}
                  className={`rounded-xl border p-3 transition ${
                    isEditingThis
                      ? "border-violet-500 bg-violet-50/50 dark:border-violet-500/60 dark:bg-violet-950/20"
                      : charge.is_active
                        ? "border-slate-200 bg-slate-50/70 dark:border-slate-800 dark:bg-slate-950/50"
                        : "border-slate-200/80 bg-slate-50/40 opacity-75 dark:border-slate-800/70 dark:bg-slate-950/30"
                  }`}
                >
                  <div className="flex flex-col justify-between gap-2.5 sm:flex-row sm:items-start">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate text-sm font-semibold text-slate-900 dark:text-white">
                          {charge.title}
                        </span>
                        <span className="rounded-md bg-slate-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                          {CASHFLOW_FREQUENCY_LABELS[charge.frequency]}
                        </span>
                        <span
                          className={`rounded-md px-1.5 py-0.5 text-[10px] font-semibold ${
                            charge.is_active
                              ? "bg-violet-500/15 text-violet-700 dark:text-violet-300"
                              : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                          }`}
                        >
                          {charge.is_active ? "Active" : "Paused"}
                        </span>
                      </div>

                      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-slate-500 dark:text-slate-400">
                        <span
                          className={
                            charge.is_active && daysDiff < 0
                              ? "font-medium text-amber-600 dark:text-amber-400"
                              : charge.is_active && daysDiff === 0
                                ? "font-medium text-violet-600 dark:text-violet-400"
                                : ""
                          }
                        >
                          Next: {formatDate(charge.next_date)}
                          {charge.is_active && daysDiff < 0
                            ? ` (ready to reconcile)`
                            : charge.is_active && daysDiff === 0
                              ? " (Today)"
                              : ""}
                        </span>
                        {charge.last_reconciled_date && (
                          <>
                            <span>•</span>
                            <span>Last reconciled {formatDate(charge.last_reconciled_date)}</span>
                          </>
                        )}
                        {charge.end_date && (
                          <>
                            <span>•</span>
                            <span>Ends {formatDate(charge.end_date)}</span>
                          </>
                        )}
                      </div>
                      {charge.note && (
                        <p className="mt-1 truncate text-[11px] text-slate-500 dark:text-slate-400">
                          {charge.note}
                        </p>
                      )}
                    </div>

                    <div className="flex items-center justify-between gap-2 sm:flex-col sm:items-end">
                      <span className="text-sm font-bold tabular-nums text-violet-700 dark:text-violet-300">
                        ~{formatCurrency(charge.estimated_amount)}
                      </span>

                      {canWrite && (
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            disabled={saving || isBusy}
                            onClick={() => startEditCharge(charge)}
                            aria-label={`Edit ${charge.title}`}
                            title="Edit estimated charge"
                            className="rounded-lg border border-slate-200 bg-white p-1.5 text-slate-600 transition hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
                          >
                            <Edit3 className="h-3.5 w-3.5" />
                          </button>

                          <button
                            type="button"
                            disabled={saving || isBusy}
                            onClick={() => void handleToggleActive(charge)}
                            aria-label={
                              charge.is_active ? `Pause ${charge.title}` : `Resume ${charge.title}`
                            }
                            title={charge.is_active ? "Pause schedule" : "Resume schedule"}
                            className={`rounded-lg border p-1.5 transition disabled:opacity-50 ${
                              charge.is_active
                                ? "border-slate-200 bg-white text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
                                : "border-violet-500/30 bg-violet-500/10 text-violet-700 hover:bg-violet-500/20 dark:text-violet-300"
                            }`}
                          >
                            <Power className="h-3.5 w-3.5" />
                          </button>

                          <button
                            type="button"
                            disabled={saving || isBusy}
                            onClick={() => setPendingDeleteCharge(charge)}
                            aria-label={`Delete ${charge.title}`}
                            title="Delete estimated charge"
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

      {formVisible ? (
        <form
          onSubmit={handleSubmit}
          className={`space-y-4 ${
            sortedCharges.length > 0
              ? "border-t border-slate-200 pt-4 dark:border-slate-800"
              : ""
          }`}
        >
          {sortedCharges.length > 0 && (
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">
                {editingCharge ? `Editing "${editingCharge.title}"` : "New Estimated Charge"}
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

          <div className="grid gap-4 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <label
                htmlFor="debt-charge-title"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Description
              </label>
              <input
                id="debt-charge-title"
                type="text"
                required
                maxLength={150}
                disabled={saving}
                placeholder={`e.g., ${debt.name} Monthly Spend`}
                value={form.title}
                onChange={(e) => setForm({ ...form, title: e.target.value })}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div>
              <label
                htmlFor="debt-charge-amount"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Estimated Amount ($)
              </label>
              <input
                id="debt-charge-amount"
                type="number"
                step="0.01"
                min="0.01"
                required
                disabled={saving}
                placeholder="0.00"
                value={form.estimated_amount}
                onChange={(e) => setForm({ ...form, estimated_amount: e.target.value })}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div>
              <label
                htmlFor="debt-charge-frequency"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Frequency
              </label>
              <select
                id="debt-charge-frequency"
                disabled={saving}
                value={form.frequency}
                onChange={(e) =>
                  setForm({ ...form, frequency: e.target.value as CashflowFrequency })
                }
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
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
                htmlFor="debt-charge-next-date"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Next / Cycle Date
              </label>
              <input
                id="debt-charge-next-date"
                type="date"
                required
                disabled={saving}
                value={form.next_date}
                onChange={(e) => setForm({ ...form, next_date: e.target.value })}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div>
              <label
                htmlFor="debt-charge-end-date"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                End Date (Optional)
              </label>
              <input
                id="debt-charge-end-date"
                type="date"
                min={form.next_date || undefined}
                disabled={saving}
                value={form.end_date}
                onChange={(e) => setForm({ ...form, end_date: e.target.value })}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div className="sm:col-span-2">
              <label
                htmlFor="debt-charge-note"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Note (Optional)
              </label>
              <input
                id="debt-charge-note"
                type="text"
                maxLength={1000}
                disabled={saving}
                placeholder="e.g., Groceries, dining, and subscriptions billed to this card"
                value={form.note}
                onChange={(e) => setForm({ ...form, note: e.target.value })}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-violet-500 focus:ring-2 focus:ring-violet-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>
          </div>

          <p className="text-[11px] leading-relaxed text-slate-500 dark:text-slate-400">
            Forecast-only estimate for{" "}
            <span className="font-semibold text-slate-700 dark:text-slate-200">
              {formatAccountLabel(debt)}
            </span>
            . It improves long-term spending and payoff projections without changing your live
            balance until you click <strong>Reconcile</strong> to record exact new spend and
            interest.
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
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-xl bg-violet-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-violet-500 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-violet-500 dark:text-slate-950 dark:hover:bg-violet-400"
            >
              <CalendarClock className="h-4 w-4" />
              {saving
                ? "Saving..."
                : editingCharge
                  ? "Save Changes"
                  : "Schedule Estimated Charge"}
            </button>
          </div>
        </form>
      ) : (
        <>
          {!canWrite && sortedCharges.length === 0 && (
            <p className="mb-4 text-sm text-slate-500 dark:text-slate-400">
              No scheduled estimated charges configured for this debt.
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

      <ConfirmDialog
        open={pendingDeleteCharge !== null}
        title="Delete Estimated Charge"
        description={
          pendingDeleteCharge
            ? `Delete scheduled estimated charge "${pendingDeleteCharge.title}"? Recorded statement history is kept.`
            : ""
        }
        confirmLabel="Delete Charge"
        busyLabel="Deleting..."
        tone="danger"
        busy={busyChargeId !== null}
        onConfirm={confirmDeleteCharge}
        onCancel={() => setPendingDeleteCharge(null)}
      />
    </div>
  );
}
