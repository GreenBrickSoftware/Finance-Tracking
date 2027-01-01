import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  Calculator,
  CheckCircle2,
  Target,
  Trash2,
  TrendingUp,
} from "lucide-react";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ApiError, api } from "../api/client";
import { useCanWrite } from "../contexts/AuthRoleContext";
import { ConfirmDialog } from "./ConfirmDialog";
import type {
  PayoffPlanComparisonResponse,
  PayoffPlanResponse,
  PlanStatus,
} from "../types/api";
import {
  formatCompactCurrency,
  formatCurrency,
  formatDate,
  formatMonthYear,
} from "../utils/format";

interface PlanVsActualPanelProps {
  activePlan: PayoffPlanResponse | null;
  onPlanCleared: () => void;
  onOpenPlanner: () => void;
  refreshKey?: number;
}

interface ComparisonChartPoint {
  month: string;
  label: string;
  planned_balance: number | null;
  actual_balance: number;
  planned_cumulative_paid: number | null;
  actual_cumulative_paid: number;
  actual_monthly_paid: number;
  planned_monthly_payment: number | null;
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: Array<{
    name?: string;
    value?: number | null;
    color?: string;
    payload?: ComparisonChartPoint;
  }>;
}

function formatYmLabel(ym: string): string {
  return formatMonthYear(`${ym}-01`);
}

function ComparisonTooltip({ active, payload }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const point = payload[0].payload;
  return (
    <div className="rounded-xl border border-slate-200 bg-white/95 p-3 text-xs shadow-xl backdrop-blur dark:border-slate-700 dark:bg-slate-900/95">
      <p className="mb-1.5 font-semibold text-slate-900 dark:text-white">
        {point ? point.label : ""}
      </p>
      <div className="space-y-1">
        {payload.map((entry) => (
          <div key={entry.name} className="flex items-center justify-between gap-4">
            <span className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300">
              <span
                className="h-2 w-2 rounded-full"
                style={{ backgroundColor: entry.color }}
              />
              {entry.name}
            </span>
            <span className="font-semibold tabular-nums text-slate-900 dark:text-white">
              {entry.value != null ? formatCurrency(entry.value) : "—"}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

function StatusBadge({ status }: { status: PlanStatus }) {
  if (status === "ahead") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/15 px-3 py-1 text-xs font-semibold text-emerald-700 dark:text-emerald-300">
        <TrendingUp className="h-3.5 w-3.5" />
        Ahead of Plan
      </span>
    );
  }
  if (status === "behind") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-rose-500/30 bg-rose-500/15 px-3 py-1 text-xs font-semibold text-rose-700 dark:text-rose-300">
        <AlertTriangle className="h-3.5 w-3.5" />
        Behind Plan
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/30 bg-sky-500/15 px-3 py-1 text-xs font-semibold text-sky-700 dark:text-sky-300">
      <CheckCircle2 className="h-3.5 w-3.5" />
      On Track
    </span>
  );
}

export function PlanVsActualPanel({
  activePlan,
  onPlanCleared,
  onOpenPlanner,
  refreshKey = 0,
}: PlanVsActualPanelProps) {
  const [comparison, setComparison] = useState<PayoffPlanComparisonResponse | null>(null);
  const canWrite = useCanWrite();
  const [loading, setLoading] = useState<boolean>(false);
  const [clearing, setClearing] = useState<boolean>(false);
  const [confirmClearOpen, setConfirmClearOpen] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!activePlan) {
      setComparison(null);
      setErrorMsg(null);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setErrorMsg(null);

    api
      .getPayoffPlanComparison()
      .then((data) => {
        if (!cancelled) {
          setComparison(data);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          if (err instanceof ApiError && err.status === 404) {
            setComparison(null);
          } else {
            setErrorMsg(
              err instanceof ApiError
                ? err.message
                : "Failed to load plan vs. actual analytics."
            );
          }
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [activePlan, refreshKey]);

  const chartData = useMemo<ComparisonChartPoint[]>(() => {
    if (!comparison) return [];
    return comparison.series.map((pt) => ({
      month: pt.month,
      label: formatYmLabel(pt.month),
      planned_balance: pt.planned_balance,
      actual_balance: pt.actual_balance,
      planned_cumulative_paid: pt.planned_cumulative_paid,
      actual_cumulative_paid: pt.actual_cumulative_paid,
      actual_monthly_paid: pt.actual_monthly_paid,
      planned_monthly_payment: pt.planned_monthly_payment,
    }));
  }, [comparison]);

  async function confirmClearPlan() {
    if (!canWrite) return;
    setClearing(true);
    setErrorMsg(null);
    try {
      await api.deletePayoffPlan();
      setConfirmClearOpen(false);
      setComparison(null);
      onPlanCleared();
    } catch (err) {
      setConfirmClearOpen(false);
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to clear active payoff plan.");
    } finally {
      setClearing(false);
    }
  }

  if (!activePlan) {
    return (
      <section className="rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center dark:border-slate-700 dark:bg-slate-900">
        <Target className="mx-auto h-10 w-10 text-slate-400" />
        <h2 className="mt-3 text-base font-semibold text-slate-900 dark:text-white">
          No Active Payoff Plan Saved
        </h2>
        <p className="mx-auto mt-1 max-w-md text-sm text-slate-500 dark:text-slate-400">
          Use the Payoff Planner to choose Avalanche or Snowball, set an extra monthly payment or
          target payoff date, and save your plan to track real payments against your schedule.
        </p>
        <button
          type="button"
          onClick={onOpenPlanner}
          className="mt-5 inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
        >
          <Calculator className="h-4 w-4" />
          Open Payoff Planner
        </button>
      </section>
    );
  }

  return (
    <div className="space-y-6">
      {/* Active Plan Header Card */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                Active Payoff Plan —{" "}
                {activePlan.strategy === "avalanche" ? "Avalanche" : "Snowball"}
              </h2>
              {comparison && <StatusBadge status={comparison.status} />}
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Started {formatDate(activePlan.plan_start_date)} • Target{" "}
              <span className="font-semibold text-slate-700 dark:text-slate-200">
                {formatCurrency(activePlan.target_monthly_payment)}/mo
              </span>{" "}
              (includes {formatCurrency(activePlan.extra_monthly_payment)} extra)
              {activePlan.goal_date
                ? ` • Goal Date: ${formatMonthYear(activePlan.goal_date)}`
                : activePlan.projected_debt_free_date
                  ? ` • Projected Debt-Free: ${formatMonthYear(activePlan.projected_debt_free_date)}`
                  : ""}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={onOpenPlanner}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              <Calculator className="h-3.5 w-3.5" />
              Adjust Plan
            </button>
            {canWrite && (
              <button
                type="button"
                disabled={clearing}
                onClick={() => setConfirmClearOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2 text-xs font-semibold text-rose-700 transition hover:bg-rose-100 disabled:opacity-50 dark:border-rose-500/30 dark:bg-rose-950/40 dark:text-rose-300 dark:hover:bg-rose-950/80"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {clearing ? "Clearing..." : "Clear Plan"}
              </button>
            )}
          </div>
        </div>
      </section>

      {errorMsg && (
        <div
          role="alert"
          aria-live="assertive"
          className="rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
        >
          {errorMsg}
        </div>
      )}

      {loading && !comparison && (
        <div className="rounded-2xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
          Calculating plan vs. actual progress...
        </div>
      )}

      {comparison && (
        <>
          {/* KPI Strip */}
          <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                Planned Paid to Date
              </p>
              <p className="mt-1.5 text-xl font-bold tabular-nums text-slate-900 dark:text-white">
                {formatCurrency(comparison.planned_paid_to_date)}
              </p>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                Target through {formatMonthYear(comparison.as_of_date)}
              </p>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                Actual Paid to Date
              </p>
              <p className="mt-1.5 text-xl font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
                {formatCurrency(comparison.actual_paid_to_date)}
              </p>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                Logged debt payments since plan start
              </p>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                Payment Variance
              </p>
              <p
                className={`mt-1.5 text-xl font-bold tabular-nums ${
                  comparison.payment_variance > 0
                    ? "text-emerald-600 dark:text-emerald-400"
                    : comparison.payment_variance < 0
                      ? "text-rose-600 dark:text-rose-400"
                      : "text-sky-600 dark:text-sky-400"
                }`}
              >
                {comparison.payment_variance > 0 ? "+" : ""}
                {formatCurrency(comparison.payment_variance)}
              </p>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                {comparison.payment_variance > 1
                  ? "Ahead of cumulative payment target"
                  : comparison.payment_variance < -1
                    ? "Behind cumulative payment target"
                    : "Matching scheduled payments"}
              </p>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                Remaining Balance
              </p>
              <p className="mt-1.5 text-xl font-bold tabular-nums text-slate-900 dark:text-white">
                {formatCurrency(comparison.actual_remaining_balance)}
              </p>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                Planned: {formatCurrency(comparison.planned_remaining_balance)} (
                {comparison.balance_variance >= 0
                  ? `${formatCurrency(comparison.balance_variance)} lower`
                  : `${formatCurrency(Math.abs(comparison.balance_variance))} higher`}
                )
              </p>
            </div>
          </section>

          {/* Charts Grid */}
          <div className="grid gap-6 xl:grid-cols-2">
            {/* Planned vs Actual Remaining Balance */}
            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
              <div className="mb-4">
                <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                  Planned vs. Actual Remaining Balance
                </h3>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Historical debt paydown curve compared to your saved plan baseline
                </p>
              </div>
              <div className="h-72 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={chartData} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
                    <CartesianGrid
                      strokeDasharray="3 3"
                      stroke="currentColor"
                      className="text-slate-200 dark:text-slate-800"
                    />
                    <XAxis
                      dataKey="label"
                      tick={{ fontSize: 11, fill: "#94a3b8" }}
                      tickLine={false}
                      axisLine={false}
                    />
                    <YAxis
                      tickFormatter={(v: number) => formatCompactCurrency(v)}
                      tick={{ fontSize: 11, fill: "#94a3b8" }}
                      tickLine={false}
                      axisLine={false}
                      width={62}
                    />
                    <Tooltip content={<ComparisonTooltip />} />
                    <Legend wrapperStyle={{ fontSize: "12px" }} />
                    <Line
                      type="monotone"
                      dataKey="planned_balance"
                      name="Planned Balance"
                      stroke="#64748b"
                      strokeWidth={2}
                      strokeDasharray="6 3"
                      dot={{ r: 3 }}
                      connectNulls
                    />
                    <Line
                      type="monotone"
                      dataKey="actual_balance"
                      name="Actual Balance"
                      stroke="#10b981"
                      strokeWidth={2.5}
                      dot={{ r: 3.5 }}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </section>

            {/* Monthly & Cumulative Payments */}
            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
              <div className="mb-4">
                <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                  Cumulative &amp; Monthly Payments
                </h3>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  Logged monthly payments (bars) vs. planned &amp; actual cumulative totals
                </p>
              </div>
              <div className="h-72 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={chartData} margin={{ top: 8, right: 16, left: 0, bottom: 0 }}>
                    <CartesianGrid
                      strokeDasharray="3 3"
                      stroke="currentColor"
                      className="text-slate-200 dark:text-slate-800"
                    />
                    <XAxis
                      dataKey="label"
                      tick={{ fontSize: 11, fill: "#94a3b8" }}
                      tickLine={false}
                      axisLine={false}
                    />
                    <YAxis
                      tickFormatter={(v: number) => formatCompactCurrency(v)}
                      tick={{ fontSize: 11, fill: "#94a3b8" }}
                      tickLine={false}
                      axisLine={false}
                      width={62}
                    />
                    <Tooltip content={<ComparisonTooltip />} />
                    <Legend wrapperStyle={{ fontSize: "12px" }} />
                    <Bar
                      dataKey="actual_monthly_paid"
                      name="Actual Monthly Paid"
                      fill="#0ea5e9"
                      fillOpacity={0.35}
                      radius={[6, 6, 0, 0]}
                      maxBarSize={36}
                    />
                    <Line
                      type="monotone"
                      dataKey="planned_cumulative_paid"
                      name="Planned Cumulative"
                      stroke="#64748b"
                      strokeWidth={2}
                      strokeDasharray="6 3"
                      dot={{ r: 3 }}
                      connectNulls
                    />
                    <Line
                      type="monotone"
                      dataKey="actual_cumulative_paid"
                      name="Actual Cumulative"
                      stroke="#10b981"
                      strokeWidth={2.5}
                      dot={{ r: 3.5 }}
                    />
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </section>
          </div>

          {/* Month-by-Month Ledger Table */}
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
            <div className="mb-4 flex items-center gap-2">
              <BarChart3 className="h-4 w-4 text-emerald-500" />
              <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                Monthly Plan vs. Actual Breakdown
              </h3>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-slate-200 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-800 dark:text-slate-400">
                    <th className="pb-2.5 pr-4">Month</th>
                    <th className="pb-2.5 pr-4 text-right">Actual Monthly</th>
                    <th className="pb-2.5 pr-4 text-right">Planned Cumulative</th>
                    <th className="pb-2.5 pr-4 text-right">Actual Cumulative</th>
                    <th className="pb-2.5 pr-4 text-right">Planned Balance</th>
                    <th className="pb-2.5 text-right">Actual Balance</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                  {comparison.series.map((row) => (
                    <tr key={row.month}>
                      <td className="py-3 pr-4 font-medium text-slate-900 dark:text-white">
                        {formatYmLabel(row.month)}
                      </td>
                      <td className="py-3 pr-4 text-right tabular-nums text-sky-600 dark:text-sky-400">
                        {formatCurrency(row.actual_monthly_paid)}
                      </td>
                      <td className="py-3 pr-4 text-right tabular-nums text-slate-600 dark:text-slate-300">
                        {row.planned_cumulative_paid != null
                          ? formatCurrency(row.planned_cumulative_paid)
                          : "—"}
                      </td>
                      <td className="py-3 pr-4 text-right font-medium tabular-nums text-emerald-600 dark:text-emerald-400">
                        {formatCurrency(row.actual_cumulative_paid)}
                      </td>
                      <td className="py-3 pr-4 text-right tabular-nums text-slate-600 dark:text-slate-300">
                        {row.planned_balance != null ? formatCurrency(row.planned_balance) : "—"}
                      </td>
                      <td className="py-3 text-right font-semibold tabular-nums text-slate-900 dark:text-white">
                        {formatCurrency(row.actual_balance)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}

      <ConfirmDialog
        open={confirmClearOpen}
        title="Clear Active Payoff Plan"
        description="Clear your active saved payoff plan? Your debts and payment history will not be deleted."
        confirmLabel="Clear Plan"
        busyLabel="Clearing..."
        tone="danger"
        busy={clearing}
        onConfirm={confirmClearPlan}
        onCancel={() => setConfirmClearOpen(false)}
      />
    </div>
  );
}
