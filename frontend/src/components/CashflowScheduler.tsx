import { useMemo, useState, type FormEvent } from "react";
import {
  ArrowDownLeft,
  ArrowUpRight,
  BookOpen,
  CalendarSync,
  Edit3,
  Link2,
  Play,
  Plus,
  Power,
  Trash2,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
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
  CASHFLOW_FREQUENCIES,
  CASHFLOW_FREQUENCY_LABELS,
  daysUntilDate,
  formatCurrency,
  formatDate,
  toIsoDate,
} from "../utils/format";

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

interface CashflowFormState {
  title: string;
  flow_type: CashflowType;
  amount: string;
  asset_account_id: string;
  linked_debt_id: string;
  frequency: CashflowFrequency;
  next_date: string;
  end_date: string;
  is_active: boolean;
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
  const [executingId, setExecutingId] = useState<number | null>(null);

  // Create / Edit modal state
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<ScheduledCashflowResponse | null>(null);
  const [saving, setSaving] = useState(false);
  const [form, setForm] = useState<CashflowFormState>({
    title: "",
    flow_type: "debit",
    amount: "",
    asset_account_id: "",
    linked_debt_id: "",
    frequency: "monthly",
    next_date: toIsoDate(),
    end_date: "",
    is_active: true,
  });

  // Execute Now custom date modal
  const [executeTarget, setExecuteTarget] = useState<ScheduledCashflowResponse | null>(null);
  const [executeDate, setExecuteDate] = useState<string>(toIsoDate());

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

  function openCreateModal() {
    setEditing(null);
    setErrorMsg(null);
    const defaultAsset =
      assets.find((a) => a.account_type === "checking") ?? assets[0] ?? null;
    setForm({
      title: "",
      flow_type: "debit",
      amount: "",
      asset_account_id: defaultAsset ? String(defaultAsset.id) : "",
      linked_debt_id: "",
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
    setForm({
      title: cf.title,
      flow_type: cf.flow_type,
      amount: cf.amount.toFixed(2),
      asset_account_id: String(cf.asset_account_id),
      linked_debt_id: cf.linked_debt_id != null ? String(cf.linked_debt_id) : "",
      frequency: cf.frequency,
      next_date: cf.next_date.slice(0, 10),
      end_date: cf.end_date ? cf.end_date.slice(0, 10) : "",
      is_active: cf.is_active,
    });
    setModalOpen(true);
  }

  async function handleSaveCashflow(event: FormEvent) {
    event.preventDefault();
    setErrorMsg(null);

    const amount = Number.parseFloat(form.amount);
    const assetId = Number.parseInt(form.asset_account_id, 10);
    const linkedDebtId = form.linked_debt_id ? Number.parseInt(form.linked_debt_id, 10) : null;

    if (!Number.isFinite(amount) || amount <= 0) {
      setErrorMsg("Amount must be greater than $0.00.");
      return;
    }
    if (!Number.isInteger(assetId)) {
      setErrorMsg("Please select an asset account first.");
      return;
    }
    if (form.end_date && form.end_date < form.next_date) {
      setErrorMsg("End date cannot be earlier than the next scheduled date.");
      return;
    }

    const payload: ScheduledCashflowCreate = {
      asset_account_id: assetId,
      linked_debt_id: linkedDebtId,
      title: form.title.trim(),
      flow_type: form.flow_type,
      amount: Number(amount.toFixed(2)),
      frequency: form.frequency,
      next_date: form.next_date,
      end_date: form.end_date ? form.end_date : null,
      is_active: form.is_active,
    };

    setSaving(true);
    try {
      if (editing) {
        await api.updateCashflow(editing.id, payload);
        setModalOpen(false);
        await onChanged(`Updated scheduled cashflow "${payload.title}".`);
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

  async function handleExecute(cf: ScheduledCashflowResponse, postedDate?: string) {
    setExecutingId(cf.id);
    setErrorMsg(null);
    try {
      const entry = await api.executeCashflow(
        cf.id,
        postedDate ? { posted_date: postedDate } : undefined
      );
      setExecuteTarget(null);
      await onChanged(
        `Posted "${entry.title}" (${entry.flow_type === "deposit" ? "+" : "-"}${formatCurrency(
          entry.amount
        )}) to ledger.`
      );
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to post cashflow.");
    } finally {
      setExecutingId(null);
    }
  }

  async function handleToggleActive(cf: ScheduledCashflowResponse) {
    setErrorMsg(null);
    try {
      await api.updateCashflow(cf.id, { is_active: !cf.is_active });
      await onChanged(
        cf.is_active ? `Paused "${cf.title}".` : `Resumed "${cf.title}".`
      );
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to update cashflow status.");
    }
  }

  async function handleDelete(cf: ScheduledCashflowResponse) {
    if (!window.confirm(`Delete scheduled cashflow "${cf.title}"? Past ledger entries are kept.`)) {
      return;
    }
    setErrorMsg(null);
    try {
      await api.deleteCashflow(cf.id);
      await onChanged(`Deleted schedule "${cf.title}".`);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to delete scheduled cashflow.");
    }
  }

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
      {/* Header */}
      <div className="mb-5 flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <div className="flex items-center gap-2">
            <CalendarSync className="h-5 w-5 text-emerald-500" />
            <h2 className="text-lg font-semibold text-slate-900 dark:text-white">
              Cashflow Scheduler &amp; Ledger
            </h2>
          </div>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Schedule recurring deposits and debits, post executions to balances, and inspect ledger
            history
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

          <button
            type="button"
            disabled={assets.length === 0}
            onClick={openCreateModal}
            title={assets.length === 0 ? "Create an asset account first" : "Schedule cashflow"}
            className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
          >
            <Plus className="h-3.5 w-3.5" />
            Schedule Cashflow
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          {errorMsg}
        </div>
      )}

      {subTab === "schedules" ? (
        <div className="space-y-4">
          {/* Filter Controls */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex gap-1.5">
              {(["all", "deposit", "debit"] as const).map((type) => (
                <button
                  key={type}
                  type="button"
                  onClick={() => setFlowFilter(type)}
                  className={`rounded-full px-3 py-1 text-xs font-semibold capitalize transition ${
                    flowFilter === type
                      ? "bg-slate-900 text-white dark:bg-white dark:text-slate-950"
                      : "border border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300 dark:hover:bg-slate-800"
                  }`}
                >
                  {type === "all" ? "All Flows" : `${type}s`}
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
                  ? "Add a checking or savings account above to schedule recurring cashflows."
                  : "No scheduled cashflows match this filter."}
              </p>
            </div>
          ) : (
            <div className="divide-y divide-slate-200 dark:divide-slate-800">
              {filteredCashflows.map((cf) => {
                const account = assetsById.get(cf.asset_account_id);
                const linkedDebt =
                  cf.linked_debt_id != null ? debtsById.get(cf.linked_debt_id) : undefined;
                const daysDiff = daysUntilDate(cf.next_date);
                const isDeposit = cf.flow_type === "deposit";
                const isBusy = executingId === cf.id;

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
                          isDeposit
                            ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                            : "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                        }`}
                      >
                        {isDeposit ? (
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
                          {account && (
                            <>
                              <span>•</span>
                              <span>{account.name}</span>
                            </>
                          )}
                          {linkedDebt && (
                            <span className="inline-flex items-center gap-1 rounded bg-sky-500/10 px-1.5 py-0.5 text-[11px] font-medium text-sky-700 dark:text-sky-300">
                              <Link2 className="h-3 w-3" />
                              {linkedDebt.name}
                            </span>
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
                          isDeposit
                            ? "text-emerald-600 dark:text-emerald-400"
                            : "text-slate-900 dark:text-white"
                        }`}
                      >
                        {isDeposit ? "+" : "-"}
                        {formatCurrency(cf.amount)}
                      </span>

                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={isBusy || !cf.is_active}
                          onClick={() => {
                            setExecuteTarget(cf);
                            setExecuteDate(toIsoDate());
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1.5 text-xs font-semibold text-emerald-700 transition hover:bg-emerald-500/20 disabled:cursor-not-allowed disabled:opacity-45 dark:text-emerald-300"
                        >
                          <Play className="h-3 w-3" />
                          {isBusy ? "Posting..." : "Post Now"}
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
                          onClick={() => void handleDelete(cf)}
                          aria-label={`Delete ${cf.title}`}
                          title="Delete schedule"
                          className="rounded-lg border border-rose-200 p-1.5 text-rose-600 hover:bg-rose-50 dark:border-rose-500/30 dark:text-rose-400 dark:hover:bg-rose-950/60"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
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
              Immutable record of executed deposits and debits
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
                  {acc.name}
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
                Click &ldquo;Post Now&rdquo; on any scheduled cashflow to record a transaction.
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-800 dark:text-slate-400">
                    <th className="pb-2.5 pr-4">Posted Date</th>
                    <th className="pb-2.5 pr-4">Title</th>
                    <th className="pb-2.5 pr-4">Account</th>
                    <th className="pb-2.5 pr-4">Type</th>
                    <th className="pb-2.5 text-right">Amount</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {ledger.map((entry) => {
                    const account = assetsById.get(entry.asset_account_id);
                    const isDeposit = entry.flow_type === "deposit";
                    return (
                      <tr key={entry.id}>
                        <td className="py-3 pr-4 whitespace-nowrap text-xs text-slate-600 dark:text-slate-300">
                          {formatDate(entry.posted_date)}
                        </td>
                        <td className="py-3 pr-4 font-medium text-slate-900 dark:text-white">
                          {entry.title}
                        </td>
                        <td className="py-3 pr-4 text-xs text-slate-600 dark:text-slate-300">
                          {account ? account.name : `Account #${entry.asset_account_id}`}
                        </td>
                        <td className="py-3 pr-4">
                          <span
                            className={`inline-flex items-center rounded-md px-2 py-0.5 text-[11px] font-semibold capitalize ${
                              isDeposit
                                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                : "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                            }`}
                          >
                            {entry.flow_type}
                          </span>
                        </td>
                        <td
                          className={`py-3 text-right font-semibold tabular-nums ${
                            isDeposit
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-slate-900 dark:text-white"
                          }`}
                        >
                          {isDeposit ? "+" : "-"}
                          {formatCurrency(entry.amount)}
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

      {/* Add / Edit Scheduled Cashflow Modal */}
      {modalOpen && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="cashflow-modal-title"
        >
          <div className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-5 flex items-center justify-between">
              <h3
                id="cashflow-modal-title"
                className="text-lg font-semibold text-slate-900 dark:text-white"
              >
                {editing ? "Edit Scheduled Cashflow" : "Schedule Cashflow"}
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
                    placeholder="e.g., Paycheck Direct Deposit or Rent"
                    value={form.title}
                    onChange={(e) => setForm({ ...form, title: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Flow Type
                  </label>
                  <select
                    value={form.flow_type}
                    onChange={(e) =>
                      setForm({ ...form, flow_type: e.target.value as CashflowType })
                    }
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  >
                    <option value="deposit">Deposit (+)</option>
                    <option value="debit">Debit (−)</option>
                  </select>
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Amount ($)
                  </label>
                  <input
                    type="number"
                    step="0.01"
                    min="0.01"
                    required
                    value={form.amount}
                    onChange={(e) => setForm({ ...form, amount: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>

                <div>
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Asset Account
                  </label>
                  <select
                    required
                    value={form.asset_account_id}
                    onChange={(e) => setForm({ ...form, asset_account_id: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  >
                    {assets.map((acc) => (
                      <option key={acc.id} value={acc.id}>
                        {acc.name} ({formatCurrency(acc.balance)})
                      </option>
                    ))}
                  </select>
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

                <div className="sm:col-span-2">
                  <label className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Linked Debt Account (Optional)
                  </label>
                  <select
                    value={form.linked_debt_id}
                    onChange={(e) => setForm({ ...form, linked_debt_id: e.target.value })}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  >
                    <option value="">None (Standalone cashflow)</option>
                    {activeDebts.map((debt) => (
                      <option key={debt.id} value={debt.id}>
                        {debt.name} ({formatCurrency(debt.balance)} bal • {formatCurrency(debt.min_payment)} min)
                      </option>
                    ))}
                  </select>
                  <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                    Linking a debit to a debt account automatically logs a debt payment when posted.
                  </p>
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
                  disabled={saving}
                  className="rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                >
                  {saving ? "Saving..." : editing ? "Save Schedule" : "Create Schedule"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Post / Execute Now Confirmation Modal */}
      {executeTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="execute-cashflow-title"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-4 flex items-center justify-between">
              <h3
                id="execute-cashflow-title"
                className="text-lg font-semibold text-slate-900 dark:text-white"
              >
                Post Cashflow to Ledger
              </h3>
              <button
                type="button"
                onClick={() => setExecuteTarget(null)}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mb-4 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm dark:border-slate-800 dark:bg-slate-950/60">
              <p className="font-semibold text-slate-900 dark:text-white">
                {executeTarget.title}
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                {executeTarget.flow_type === "deposit" ? "Deposit +" : "Debit −"}
                {formatCurrency(executeTarget.amount)} •{" "}
                {assetsById.get(executeTarget.asset_account_id)?.name ?? "Asset Account"}
              </p>
            </div>

            <div className="mb-5">
              <label
                htmlFor="execute-posted-date"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Posted Date
              </label>
              <input
                id="execute-posted-date"
                type="date"
                value={executeDate}
                onChange={(e) => setExecuteDate(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setExecuteTarget(null)}
                className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={executingId === executeTarget.id}
                onClick={() => void handleExecute(executeTarget, executeDate)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-500 disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                <Play className="h-3.5 w-3.5" />
                {executingId === executeTarget.id ? "Posting..." : "Post & Update Balance"}
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
