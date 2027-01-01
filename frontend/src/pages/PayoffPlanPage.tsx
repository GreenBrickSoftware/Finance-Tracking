import { useCallback, useEffect, useMemo, useState } from "react";
import {
  BarChart3,
  Calculator,
  CreditCard,
  RefreshCw,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type { NavSection } from "../components/Layout";
import { PayoffSimulator } from "../components/PayoffSimulator";
import { PlanVsActualPanel } from "../components/PlanVsActualPanel";
import { useCanWrite } from "../contexts/AuthRoleContext";
import type {
  DebtAccountResponse,
  DebtSummaryResponse,
  PayoffPlanResponse,
} from "../types/api";
import { formatCurrency, formatMonthYear, formatPercent } from "../utils/format";

type PayoffPlanTab = "planner" | "plan_vs_actual";

interface PayoffPlanPageProps {
  onNavigate?: (section: NavSection) => void;
}

export function PayoffPlanPage({ onNavigate }: PayoffPlanPageProps) {
  const canWrite = useCanWrite();
  const [tab, setTab] = useState<PayoffPlanTab>("planner");
  const [activeDebts, setActiveDebts] = useState<DebtAccountResponse[]>([]);
  const [summary, setSummary] = useState<DebtSummaryResponse | null>(null);
  const [savedPlan, setSavedPlan] = useState<PayoffPlanResponse | null>(null);
  const [comparisonRefreshKey, setComparisonRefreshKey] = useState(0);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [debtsList, sum, plan] = await Promise.all([
        api.listDebts(false),
        api.getDebtSummary().catch(() => null),
        api.getPayoffPlan().catch(() => null),
      ]);
      setActiveDebts(debtsList.filter((d) => d.is_active));
      setSummary(sum);
      setSavedPlan(plan);
      setComparisonRefreshKey((prev) => prev + 1);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to load payoff plan data.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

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

    return {
      totalBalance: summary?.total_debt ?? totalBalance,
      totalMinPayment:
        summary?.total_monthly_minimums ?? summary?.total_min_monthly_payment ?? totalMinPayment,
      weightedApr: summary?.weighted_avg_apr ?? weightedApr,
      activeCount: summary?.active_debt_count ?? activeDebts.length,
    };
  }, [activeDebts, summary]);

  return (
    <div className="space-y-6">
      {/* Header & View Switcher */}
      <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Payoff Plan
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Compare Avalanche vs. Snowball schedules, solve for a target debt-free date, and track
            plan-vs-actual progress.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            role="tablist"
            className="inline-flex rounded-xl bg-slate-200/80 p-1 dark:bg-slate-900"
          >
            <button
              type="button"
              role="tab"
              aria-selected={tab === "planner"}
              onClick={() => setTab("planner")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-sm font-medium transition ${
                tab === "planner"
                  ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                  : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
              }`}
            >
              <Calculator className="h-4 w-4" />
              Payoff Planner
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "plan_vs_actual"}
              onClick={() => setTab("plan_vs_actual")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-sm font-medium transition ${
                tab === "plan_vs_actual"
                  ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                  : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
              }`}
            >
              <BarChart3 className="h-4 w-4" />
              Plan vs. Actual
              {savedPlan && (
                <span
                  aria-label="Active plan saved"
                  className="h-2 w-2 rounded-full bg-emerald-500"
                />
              )}
            </button>
          </div>

          {onNavigate && (
            <button
              type="button"
              onClick={() => onNavigate("debts")}
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 shadow-xs transition hover:bg-slate-50 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
            >
              <CreditCard className="h-4 w-4" />
              Manage Debts
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              setStatusMsg(null);
              void loadData();
            }}
            disabled={loading}
            aria-label="Refresh payoff plan"
            title="Refresh"
            className="inline-flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200 bg-white text-slate-600 shadow-xs transition hover:bg-slate-50 disabled:opacity-60 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          </button>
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
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Total Active Debt
          </p>
          <p className="mt-1.5 text-xl font-bold text-rose-600 tabular-nums dark:text-rose-400">
            {loading ? "—" : formatCurrency(computedStats.totalBalance)}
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
            {loading ? "—" : formatPercent(computedStats.weightedApr, 2)}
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
            {loading ? "—" : formatCurrency(computedStats.totalMinPayment)}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Combined required minimums
          </p>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
            Saved Plan
          </p>
          <p className="mt-1.5 text-xl font-bold text-emerald-600 tabular-nums dark:text-emerald-400">
            {loading
              ? "—"
              : savedPlan
                ? savedPlan.projected_debt_free_date
                  ? formatMonthYear(savedPlan.projected_debt_free_date)
                  : "Active"
                : "None"}
          </p>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            {savedPlan
              ? `${savedPlan.strategy === "avalanche" ? "Avalanche" : "Snowball"} • +${formatCurrency(savedPlan.extra_monthly_payment)}/mo`
              : canWrite ? "Save a plan below to track progress" : "No active plan saved yet"}
          </p>
        </div>
      </section>

      {loading ? (
        <div className="rounded-2xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
          Loading payoff plan and active debts...
        </div>
      ) : tab === "planner" ? (
        <PayoffSimulator
          activeDebts={activeDebts}
          savedPlan={savedPlan}
          onPlanSaved={(plan) => {
            setSavedPlan(plan);
            setComparisonRefreshKey((prev) => prev + 1);
          }}
          onViewComparison={() => setTab("plan_vs_actual")}
        />
      ) : (
        <PlanVsActualPanel
          activePlan={savedPlan}
          refreshKey={comparisonRefreshKey}
          onPlanCleared={() => {
            setSavedPlan(null);
            setStatusMsg("Active payoff plan cleared.");
          }}
          onOpenPlanner={() => setTab("planner")}
        />
      )}
    </div>
  );
}
