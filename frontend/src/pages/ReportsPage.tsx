import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  ArrowDownRight,
  ArrowUpRight,
  BarChart3,
  CalendarRange,
  CreditCard,
  Landmark,
  RefreshCw,
  TrendingDown,
  Wallet,
} from "lucide-react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { ApiError, api } from "../api/client";
import type {
  HistoricalMonthPoint,
  HistoricalReportResponse,
} from "../types/api";
import {
  DEBT_CATEGORY_LABELS,
  formatCompactCurrency,
  formatCurrency,
  formatMonthYear,
} from "../utils/format";

type RangePreset = "3m" | "6m" | "12m" | "24m" | "ytd" | "custom";

const MAX_RANGE_MONTHS = 60;

function formatYm(year: number, monthIndex0: number): string {
  return `${year}-${String(monthIndex0 + 1).padStart(2, "0")}`;
}

function shiftMonths(date: Date, deltaMonths: number): string {
  const shifted = new Date(date.getFullYear(), date.getMonth() + deltaMonths, 1);
  return formatYm(shifted.getFullYear(), shifted.getMonth());
}

function getPresetRange(preset: Exclude<RangePreset, "custom">): { from: string; to: string } {
  const now = new Date();
  const to = formatYm(now.getFullYear(), now.getMonth());
  if (preset === "ytd") {
    return { from: formatYm(now.getFullYear(), 0), to };
  }
  const count = preset === "3m" ? 3 : preset === "6m" ? 6 : preset === "12m" ? 12 : 24;
  return { from: shiftMonths(now, -(count - 1)), to };
}

function countMonthsInclusive(fromYm: string, toYm: string): number {
  const [fy, fm] = fromYm.split("-").map(Number);
  const [ty, tm] = toYm.split("-").map(Number);
  if (!fy || !fm || !ty || !tm) return 0;
  return (ty - fy) * 12 + (tm - fm) + 1;
}

interface ChartMonthRow extends HistoricalMonthPoint {
  label: string;
}

interface TooltipProps {
  active?: boolean;
  payload?: Array<{ payload: ChartMonthRow }>;
}

function DebtTrendTooltip({ active, payload }: TooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const row = payload[0].payload;
  return (
    <div className="min-w-[210px] rounded-xl border border-slate-200 bg-white/95 p-3 text-xs shadow-xl backdrop-blur dark:border-slate-700 dark:bg-slate-900/95">
      <p className="mb-2 font-semibold text-slate-900 dark:text-white">{row.label}</p>
      <div className="space-y-1 tabular-nums">
        <div className="flex justify-between gap-4">
          <span className="text-slate-500 dark:text-slate-400">Ending Debt</span>
          <span className="font-semibold text-slate-900 dark:text-white">
            {formatCurrency(row.ending_debt_balance)}
          </span>
        </div>
        <div className="flex justify-between gap-4">
          <span className="text-slate-500 dark:text-slate-400">Net Change</span>
          <span
            className={`font-semibold ${
              row.net_balance_change <= 0
                ? "text-emerald-600 dark:text-emerald-400"
                : "text-rose-600 dark:text-rose-400"
            }`}
          >
            {row.net_balance_change > 0 ? "+" : ""}
            {formatCurrency(row.net_balance_change)}
          </span>
        </div>
        <div className="mt-1.5 border-t border-slate-200 pt-1.5 dark:border-slate-800">
          <div className="flex justify-between gap-4">
            <span className="text-emerald-600 dark:text-emerald-400">Payments</span>
            <span className="font-medium text-slate-800 dark:text-slate-200">
              {formatCurrency(row.payments)}
            </span>
          </div>
          <div className="flex justify-between gap-4">
            <span className="text-violet-600 dark:text-violet-400">Charges</span>
            <span className="font-medium text-slate-800 dark:text-slate-200">
              {formatCurrency(row.charges)}
            </span>
          </div>
          <div className="flex justify-between gap-4">
            <span className="text-amber-600 dark:text-amber-400">Interest</span>
            <span className="font-medium text-slate-800 dark:text-slate-200">
              {formatCurrency(row.interest)}
            </span>
          </div>
          {(row.fees !== 0 || row.adjustments !== 0) && (
            <>
              <div className="flex justify-between gap-4">
                <span className="text-rose-600 dark:text-rose-400">Fees</span>
                <span className="font-medium text-slate-800 dark:text-slate-200">
                  {formatCurrency(row.fees)}
                </span>
              </div>
              {row.adjustments !== 0 && (
                <div className="flex justify-between gap-4">
                  <span className="text-slate-500 dark:text-slate-400">Adjustments</span>
                  <span className="font-medium text-slate-800 dark:text-slate-200">
                    {row.adjustments > 0 ? "+" : ""}
                    {formatCurrency(row.adjustments)}
                  </span>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function MonthlyActivityTooltip({ active, payload }: TooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const row = payload[0].payload;
  return (
    <div className="min-w-[200px] rounded-xl border border-slate-200 bg-white/95 p-3 text-xs shadow-xl backdrop-blur dark:border-slate-700 dark:bg-slate-900/95">
      <p className="mb-2 font-semibold text-slate-900 dark:text-white">{row.label}</p>
      <div className="space-y-1 tabular-nums">
        <div className="flex justify-between gap-4">
          <span className="text-emerald-600 dark:text-emerald-400">Payments</span>
          <span className="font-semibold text-slate-900 dark:text-white">
            {formatCurrency(row.payments)}
          </span>
        </div>
        <div className="flex justify-between gap-4">
          <span className="text-violet-600 dark:text-violet-400">New Charges</span>
          <span className="font-semibold text-slate-900 dark:text-white">
            {formatCurrency(row.charges)}
          </span>
        </div>
        <div className="flex justify-between gap-4">
          <span className="text-amber-600 dark:text-amber-400">Interest</span>
          <span className="font-semibold text-slate-900 dark:text-white">
            {formatCurrency(row.interest)}
          </span>
        </div>
        <div className="flex justify-between gap-4">
          <span className="text-rose-600 dark:text-rose-400">Fees</span>
          <span className="font-semibold text-slate-900 dark:text-white">
            {formatCurrency(row.fees)}
          </span>
        </div>
        {row.adjustments !== 0 && (
          <div className="flex justify-between gap-4">
            <span className="text-slate-500 dark:text-slate-400">Adjustments</span>
            <span className="font-semibold text-slate-900 dark:text-white">
              {row.adjustments > 0 ? "+" : ""}
              {formatCurrency(row.adjustments)}
            </span>
          </div>
        )}
        <div className="mt-1.5 flex justify-between gap-4 border-t border-slate-200 pt-1.5 dark:border-slate-800">
          <span className="text-slate-500 dark:text-slate-400">Net Debt Change</span>
          <span
            className={`font-semibold ${
              row.net_balance_change <= 0
                ? "text-emerald-600 dark:text-emerald-400"
                : "text-rose-600 dark:text-rose-400"
            }`}
          >
            {row.net_balance_change > 0 ? "+" : ""}
            {formatCurrency(row.net_balance_change)}
          </span>
        </div>
      </div>
    </div>
  );
}

export function ReportsPage() {
  const initialRange = useMemo(() => getPresetRange("6m"), []);
  const [preset, setPreset] = useState<RangePreset>("6m");
  const [fromMonth, setFromMonth] = useState(initialRange.from);
  const [toMonth, setToMonth] = useState(initialRange.to);
  const [showInactiveDebts, setShowInactiveDebts] = useState(true);

  const [report, setReport] = useState<HistoricalReportResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const rangeValidationError = useMemo(() => {
    if (!fromMonth || !toMonth) return "Please select both a start and end month.";
    if (fromMonth > toMonth) return "Start month must be on or before end month.";
    const span = countMonthsInclusive(fromMonth, toMonth);
    if (span > MAX_RANGE_MONTHS) {
      return `Date range cannot exceed ${MAX_RANGE_MONTHS} months.`;
    }
    return null;
  }, [fromMonth, toMonth]);

  const loadReport = useCallback(
    async (isRefresh = false) => {
      if (rangeValidationError) {
        setError(rangeValidationError);
        setLoading(false);
        return;
      }
      if (isRefresh) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setError(null);
      try {
        const data = await api.getHistoricalReport({
          from_month: fromMonth,
          to_month: toMonth,
        });
        setReport(data);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Failed to load historical report.");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [fromMonth, toMonth, rangeValidationError]
  );

  useEffect(() => {
    void loadReport(false);
  }, [loadReport]);

  function handleSelectPreset(nextPreset: Exclude<RangePreset, "custom">) {
    const range = getPresetRange(nextPreset);
    setPreset(nextPreset);
    setFromMonth(range.from);
    setToMonth(range.to);
  }

  const chartData = useMemo<ChartMonthRow[]>(() => {
    if (!report) return [];
    return report.months.map((pt) => ({
      ...pt,
      label: formatMonthYear(pt.month),
    }));
  }, [report]);

  const periodNetDebtChange = useMemo(() => {
    if (!report) return 0;
    return report.months.reduce((sum, pt) => sum + pt.net_balance_change, 0);
  }, [report]);

  const periodInterestAndFees = useMemo(() => {
    if (!report) return 0;
    return report.total_interest + report.total_fees;
  }, [report]);

  const visibleDebts = useMemo(() => {
    if (!report) return [];
    return showInactiveDebts ? report.debts : report.debts.filter((d) => d.is_active);
  }, [report, showInactiveDebts]);

  const inactiveDebtCount = useMemo(() => {
    if (!report) return 0;
    return report.debts.filter((d) => !d.is_active).length;
  }, [report]);

  const assetSegments = useMemo(() => {
    if (!report || report.current_total_assets <= 0) {
      return { liquidPct: 0, investmentPct: 0, propertyPct: 0 };
    }
    const total = report.current_total_assets;
    return {
      liquidPct: Math.max(0, (report.current_liquid_assets / total) * 100),
      investmentPct: Math.max(0, (report.current_investment_assets / total) * 100),
      propertyPct: Math.max(0, (report.current_property_total / total) * 100),
    };
  }, [report]);

  return (
    <div className="space-y-6">
      {/* Page Header & Range Controls */}
      <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Historical Reports &amp; Charts
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Reconstructed end-of-month debt balances, monthly payment activity, and current
            household net worth.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            role="group"
            aria-label="Date range presets"
            className="inline-flex rounded-xl bg-slate-100 p-1 dark:bg-slate-900"
          >
            {(
              [
                { id: "3m", label: "3M" },
                { id: "6m", label: "6M" },
                { id: "12m", label: "12M" },
                { id: "24m", label: "24M" },
                { id: "ytd", label: "YTD" },
              ] as const
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => handleSelectPreset(opt.id)}
                className={`rounded-lg px-2.5 py-1 text-xs font-semibold transition ${
                  preset === opt.id
                    ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                    : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <label className="sr-only" htmlFor="report-from-month">
              From month
            </label>
            <input
              id="report-from-month"
              type="month"
              value={fromMonth}
              onChange={(e) => {
                setPreset("custom");
                setFromMonth(e.target.value);
              }}
              className="rounded-xl border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
            />
            <span className="text-xs text-slate-400">to</span>
            <label className="sr-only" htmlFor="report-to-month">
              To month
            </label>
            <input
              id="report-to-month"
              type="month"
              value={toMonth}
              onChange={(e) => {
                setPreset("custom");
                setToMonth(e.target.value);
              }}
              className="rounded-xl border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-800 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
            />
          </div>

          <button
            type="button"
            disabled={refreshing || loading || Boolean(rangeValidationError)}
            onClick={() => void loadReport(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
          {!rangeValidationError && (
            <button
              type="button"
              onClick={() => void loadReport(true)}
              className="shrink-0 rounded-lg border border-rose-300 bg-white px-2.5 py-1 text-xs font-semibold text-rose-700 hover:bg-rose-50 dark:border-rose-500/40 dark:bg-rose-950 dark:text-rose-200"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {loading && !report ? (
        <div className="flex items-center justify-center gap-2 rounded-2xl border border-slate-200 bg-white py-16 text-sm text-slate-500 shadow-sm dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
          <RefreshCw className="h-4 w-4 animate-spin" />
          <span>Building historical report...</span>
        </div>
      ) : report ? (
        <>
          {/* Period Summary KPIs */}
          <section aria-label="Period summary metrics" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  Total Payments
                </p>
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                  <ArrowDownRight className="h-4 w-4" />
                </span>
              </div>
              <p className="mt-2 text-2xl font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
                {formatCurrency(report.total_payments)}
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                {formatMonthYear(report.from_month)} – {formatMonthYear(report.to_month)}
              </p>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  New Charges
                </p>
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-violet-500/15 text-violet-600 dark:text-violet-400">
                  <CreditCard className="h-4 w-4" />
                </span>
              </div>
              <p className="mt-2 text-2xl font-bold tabular-nums text-slate-900 dark:text-white">
                {formatCurrency(report.total_charges)}
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                Logged card &amp; credit spend
              </p>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  Interest &amp; Fees
                </p>
                <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-amber-500/15 text-amber-600 dark:text-amber-400">
                  <ArrowUpRight className="h-4 w-4" />
                </span>
              </div>
              <p className="mt-2 text-2xl font-bold tabular-nums text-amber-600 dark:text-amber-400">
                {formatCurrency(periodInterestAndFees)}
              </p>
              <p className="mt-1 text-xs tabular-nums text-slate-500 dark:text-slate-400">
                Interest {formatCurrency(report.total_interest)} · Fees {formatCurrency(report.total_fees)}
              </p>
            </div>

            <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
              <div className="flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  Net Debt Change
                </p>
                <span
                  className={`flex h-8 w-8 items-center justify-center rounded-xl ${
                    periodNetDebtChange <= 0
                      ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                      : "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                  }`}
                >
                  <TrendingDown className="h-4 w-4" />
                </span>
              </div>
              <p
                className={`mt-2 text-2xl font-bold tabular-nums ${
                  periodNetDebtChange <= 0
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-rose-600 dark:text-rose-400"
                }`}
              >
                {periodNetDebtChange > 0 ? "+" : ""}
                {formatCurrency(periodNetDebtChange)}
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                {report.total_adjustments !== 0
                  ? `Includes ${report.total_adjustments > 0 ? "+" : ""}${formatCurrency(report.total_adjustments)} adjustments`
                  : periodNetDebtChange <= 0
                    ? "Total debt reduced in range"
                    : "Total debt increased in range"}
              </p>
            </div>
          </section>

          {/* Current Household Snapshot */}
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
            <div className="mb-4 flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-2">
                <Wallet className="h-5 w-5 text-emerald-500" />
                <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                  Current Household Snapshot
                </h2>
              </div>
              <span className="text-xs text-slate-500 dark:text-slate-400">
                Live balances as of today
              </span>
            </div>

            <div className="grid gap-4 sm:grid-cols-3">
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
                <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  Net Worth
                </p>
                <p
                  className={`mt-1 text-xl font-bold tabular-nums ${
                    report.current_net_worth >= 0
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-rose-600 dark:text-rose-400"
                  }`}
                >
                  {formatCurrency(report.current_net_worth)}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
                <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  Total Assets
                </p>
                <p className="mt-1 text-xl font-bold tabular-nums text-slate-900 dark:text-white">
                  {formatCurrency(report.current_total_assets)}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/60">
                <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  Active Debt
                </p>
                <p className="mt-1 text-xl font-bold tabular-nums text-rose-600 dark:text-rose-400">
                  {formatCurrency(report.current_total_debt)}
                </p>
              </div>
            </div>

            <div className="mt-4">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="font-medium text-slate-600 dark:text-slate-300">
                  Asset Composition
                </span>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 tabular-nums text-slate-600 dark:text-slate-300">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-full bg-emerald-500" />
                    Liquid: <strong>{formatCurrency(report.current_liquid_assets)}</strong>
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-full bg-sky-500" />
                    Investments: <strong>{formatCurrency(report.current_investment_assets)}</strong>
                  </span>
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-2.5 w-2.5 rounded-full bg-violet-500" />
                    Property: <strong>{formatCurrency(report.current_property_total)}</strong>
                  </span>
                </div>
              </div>
              <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-800">
                {assetSegments.liquidPct > 0 && (
                  <div
                    className="bg-emerald-500 transition-all"
                    style={{ width: `${assetSegments.liquidPct}%` }}
                    title={`Liquid Assets: ${formatCurrency(report.current_liquid_assets)}`}
                  />
                )}
                {assetSegments.investmentPct > 0 && (
                  <div
                    className="bg-sky-500 transition-all"
                    style={{ width: `${assetSegments.investmentPct}%` }}
                    title={`Investment Assets: ${formatCurrency(report.current_investment_assets)}`}
                  />
                )}
                {assetSegments.propertyPct > 0 && (
                  <div
                    className="bg-violet-500 transition-all"
                    style={{ width: `${assetSegments.propertyPct}%` }}
                    title={`Property: ${formatCurrency(report.current_property_total)}`}
                  />
                )}
              </div>
            </div>
          </section>

          {/* Charts Row */}
          <div className="grid gap-6 xl:grid-cols-2">
            {/* Ending Debt Balance Trend */}
            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
              <div className="mb-4 flex items-center justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <CalendarRange className="h-5 w-5 text-emerald-500" />
                    <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                      End-of-Month Debt Balance
                    </h2>
                  </div>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    Reconstructed total debt balance at the close of each month
                  </p>
                </div>
              </div>

              {chartData.length === 0 ? (
                <div className="flex h-72 items-center justify-center rounded-xl border border-dashed border-slate-300 text-sm text-slate-500 dark:border-slate-700 dark:text-slate-400">
                  No monthly data in selected range.
                </div>
              ) : (
                <div className="h-72 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={chartData} margin={{ top: 10, right: 12, left: 0, bottom: 0 }}>
                      <defs>
                        <linearGradient id="histDebtGrad" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="5%" stopColor="#10b981" stopOpacity={0.28} />
                          <stop offset="95%" stopColor="#10b981" stopOpacity={0.02} />
                        </linearGradient>
                      </defs>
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
                        minTickGap={20}
                      />
                      <YAxis
                        tickFormatter={(v: number) => formatCompactCurrency(v)}
                        tick={{ fontSize: 11, fill: "#94a3b8" }}
                        tickLine={false}
                        axisLine={false}
                        width={64}
                      />
                      <Tooltip content={<DebtTrendTooltip />} />
                      <Area
                        type="monotone"
                        dataKey="ending_debt_balance"
                        name="Ending Debt"
                        stroke="#10b981"
                        strokeWidth={2.25}
                        fill="url(#histDebtGrad)"
                        activeDot={{ r: 5, fill: "#10b981", stroke: "#ffffff", strokeWidth: 2 }}
                      />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              )}
            </section>

            {/* Monthly Activity Breakdown */}
            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
              <div className="mb-4 flex items-center justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <BarChart3 className="h-5 w-5 text-sky-500" />
                    <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                      Monthly Activity Breakdown
                    </h2>
                  </div>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    Payments vs. new charges, interest, and fees per month
                  </p>
                </div>
              </div>

              {chartData.length === 0 ? (
                <div className="flex h-72 items-center justify-center rounded-xl border border-dashed border-slate-300 text-sm text-slate-500 dark:border-slate-700 dark:text-slate-400">
                  No monthly activity in selected range.
                </div>
              ) : (
                <div className="h-72 w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={chartData} margin={{ top: 10, right: 12, left: 0, bottom: 0 }}>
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
                        minTickGap={20}
                      />
                      <YAxis
                        tickFormatter={(v: number) => formatCompactCurrency(v)}
                        tick={{ fontSize: 11, fill: "#94a3b8" }}
                        tickLine={false}
                        axisLine={false}
                        width={64}
                      />
                      <Tooltip content={<MonthlyActivityTooltip />} />
                      <Legend wrapperStyle={{ fontSize: "11px" }} />
                      <Bar dataKey="payments" name="Payments" fill="#10b981" radius={[4, 4, 0, 0]} />
                      <Bar dataKey="charges" name="Charges" fill="#8b5cf6" radius={[4, 4, 0, 0]} />
                      <Bar dataKey="interest" name="Interest" fill="#f59e0b" radius={[4, 4, 0, 0]} />
                      <Bar dataKey="fees" name="Fees" fill="#f43f5e" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </section>
          </div>

          {/* Monthly Breakdown Table */}
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
            <div className="mb-4 flex items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                  Monthly Ledger Summary
                </h2>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  {report.months.length} {report.months.length === 1 ? "month" : "months"} ({formatMonthYear(report.from_month)} – {formatMonthYear(report.to_month)})
                </p>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-right text-xs dark:divide-slate-800">
                <thead>
                  <tr className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    <th className="py-2.5 pr-4 text-left">Month</th>
                    <th className="px-3 py-2.5">Ending Debt</th>
                    <th className="px-3 py-2.5">Payments</th>
                    <th className="px-3 py-2.5">Charges</th>
                    <th className="px-3 py-2.5">Interest</th>
                    <th className="px-3 py-2.5">Fees</th>
                    <th className="px-3 py-2.5">Adjustments</th>
                    <th className="py-2.5 pl-3">Net Change</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 tabular-nums dark:divide-slate-800/70">
                  {report.months.map((pt) => (
                    <tr key={pt.month} className="hover:bg-slate-50/70 dark:hover:bg-slate-800/30">
                      <td className="whitespace-nowrap py-2.5 pr-4 text-left font-medium text-slate-900 dark:text-white">
                        {formatMonthYear(pt.month)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 font-semibold text-slate-900 dark:text-white">
                        {formatCurrency(pt.ending_debt_balance)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-emerald-600 dark:text-emerald-400">
                        {formatCurrency(pt.payments)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-slate-700 dark:text-slate-300">
                        {formatCurrency(pt.charges)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-amber-600 dark:text-amber-400">
                        {formatCurrency(pt.interest)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-rose-600 dark:text-rose-400">
                        {formatCurrency(pt.fees)}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-slate-600 dark:text-slate-400">
                        {pt.adjustments > 0 ? "+" : ""}
                        {formatCurrency(pt.adjustments)}
                      </td>
                      <td
                        className={`whitespace-nowrap py-2.5 pl-3 font-semibold ${
                          pt.net_balance_change <= 0
                            ? "text-emerald-600 dark:text-emerald-400"
                            : "text-rose-600 dark:text-rose-400"
                        }`}
                      >
                        {pt.net_balance_change > 0 ? "+" : ""}
                        {formatCurrency(pt.net_balance_change)}
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr className="border-t-2 border-slate-200 bg-slate-50/70 font-semibold tabular-nums dark:border-slate-700 dark:bg-slate-950/60">
                    <td className="py-2.5 pr-4 text-left text-slate-900 dark:text-white">Period Totals</td>
                    <td className="px-3 py-2.5 text-slate-500 dark:text-slate-400">—</td>
                    <td className="px-3 py-2.5 text-emerald-600 dark:text-emerald-400">
                      {formatCurrency(report.total_payments)}
                    </td>
                    <td className="px-3 py-2.5 text-slate-900 dark:text-white">
                      {formatCurrency(report.total_charges)}
                    </td>
                    <td className="px-3 py-2.5 text-amber-600 dark:text-amber-400">
                      {formatCurrency(report.total_interest)}
                    </td>
                    <td className="px-3 py-2.5 text-rose-600 dark:text-rose-400">
                      {formatCurrency(report.total_fees)}
                    </td>
                    <td className="px-3 py-2.5 text-slate-700 dark:text-slate-300">
                      {report.total_adjustments > 0 ? "+" : ""}
                      {formatCurrency(report.total_adjustments)}
                    </td>
                    <td
                      className={`py-2.5 pl-3 ${
                        periodNetDebtChange <= 0
                          ? "text-emerald-600 dark:text-emerald-400"
                          : "text-rose-600 dark:text-rose-400"
                      }`}
                    >
                      {periodNetDebtChange > 0 ? "+" : ""}
                      {formatCurrency(periodNetDebtChange)}
                    </td>
                  </tr>
                </tfoot>
              </table>
            </div>
          </section>

          {/* Per-Debt Breakdown Table */}
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
            <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-2">
                <Landmark className="h-5 w-5 text-emerald-500" />
                <div>
                  <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                    Per-Debt Account Summary
                  </h2>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Starting vs. ending balances and activity totals across {formatMonthYear(report.from_month)} – {formatMonthYear(report.to_month)}
                  </p>
                </div>
              </div>

              {inactiveDebtCount > 0 && (
                <label className="inline-flex cursor-pointer items-center gap-2 text-xs font-medium text-slate-600 dark:text-slate-300">
                  <input
                    type="checkbox"
                    checked={showInactiveDebts}
                    onChange={(e) => setShowInactiveDebts(e.target.checked)}
                    className="h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-700"
                  />
                  <span>Include inactive accounts ({inactiveDebtCount})</span>
                </label>
              )}
            </div>

            {visibleDebts.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-200 px-4 py-8 text-center text-sm text-slate-500 dark:border-slate-800 dark:text-slate-400">
                No debt accounts found for this view.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-right text-xs dark:divide-slate-800">
                  <thead>
                    <tr className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                      <th className="py-2.5 pr-4 text-left">Account</th>
                      <th className="px-3 py-2.5">Start Bal</th>
                      <th className="px-3 py-2.5">End Bal</th>
                      <th className="px-3 py-2.5">Payments</th>
                      <th className="px-3 py-2.5">Charges</th>
                      <th className="px-3 py-2.5">Interest</th>
                      <th className="px-3 py-2.5">Fees</th>
                      <th className="px-3 py-2.5">Net Change</th>
                      <th className="py-2.5 pl-3">Current Bal</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 tabular-nums dark:divide-slate-800/70">
                    {visibleDebts.map((debt) => (
                      <tr
                        key={debt.debt_account_id}
                        className="hover:bg-slate-50/70 dark:hover:bg-slate-800/30"
                      >
                        <td className="whitespace-nowrap py-2.5 pr-4 text-left">
                          <div className="flex items-center gap-2">
                            <span className="font-semibold text-slate-900 dark:text-white">
                              {debt.name}
                            </span>
                            <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                              {DEBT_CATEGORY_LABELS[debt.category] ?? debt.category}
                            </span>
                            {!debt.is_active && (
                              <span className="rounded-full bg-slate-200 px-2 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-400">
                                Inactive
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-slate-600 dark:text-slate-300">
                          {formatCurrency(debt.starting_balance)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 font-medium text-slate-900 dark:text-white">
                          {formatCurrency(debt.ending_balance)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-emerald-600 dark:text-emerald-400">
                          {formatCurrency(debt.total_payments)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-slate-700 dark:text-slate-300">
                          {formatCurrency(debt.total_charges)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-amber-600 dark:text-amber-400">
                          {formatCurrency(debt.total_interest)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 text-rose-600 dark:text-rose-400">
                          {formatCurrency(debt.total_fees)}
                        </td>
                        <td
                          className={`whitespace-nowrap px-3 py-2.5 font-semibold ${
                            debt.net_balance_change <= 0
                              ? "text-emerald-600 dark:text-emerald-400"
                              : "text-rose-600 dark:text-rose-400"
                          }`}
                        >
                          {debt.net_balance_change > 0 ? "+" : ""}
                          {formatCurrency(debt.net_balance_change)}
                        </td>
                        <td className="whitespace-nowrap py-2.5 pl-3 font-semibold text-slate-900 dark:text-white">
                          {formatCurrency(debt.current_balance)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      ) : null}
    </div>
  );
}
