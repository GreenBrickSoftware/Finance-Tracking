import { useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  Award,
  BookmarkCheck,
  Calculator,
  CalendarClock,
  CheckCircle2,
  Flame,
  ListOrdered,
  Save,
  Snowflake,
  Target,
  TrendingDown,
} from "lucide-react";
import {
  CartesianGrid,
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
import type {
  DebtAccountResponse,
  PayoffComparisonResponse,
  PayoffPlanResponse,
  PayoffStrategy,
} from "../types/api";
import {
  formatAccountLabel,
  formatCompactCurrency,
  formatCurrency,
  formatDate,
  formatMonthYear,
  formatPercent,
} from "../utils/format";
import {
  MAX_MONETARY_AMOUNT,
  isValidYearMonth,
  roundMoney,
} from "../utils/validation";

type PlannerMode = "extra_payment" | "goal_date";

const MAX_GOAL_HORIZON_MONTHS = 600;

interface PayoffSimulatorProps {
  activeDebts: DebtAccountResponse[];
  savedPlan: PayoffPlanResponse | null;
  onPlanSaved: (plan: PayoffPlanResponse) => void;
  onViewComparison: () => void;
}

interface MergedPoint {
  monthIndex: number;
  label: string;
  monthDate: string;
  avalanche: number | null;
  snowball: number | null;
  minimums: number | null;
}

interface SimulatorTooltipProps {
  active?: boolean;
  payload?: Array<{
    name?: string;
    value?: number;
    color?: string;
    payload?: MergedPoint;
  }>;
}

function addMonthsToYm(monthsAhead: number): string {
  const now = new Date();
  const target = new Date(now.getFullYear(), now.getMonth() + monthsAhead, 1);
  const year = target.getFullYear();
  const month = String(target.getMonth() + 1).padStart(2, "0");
  return `${year}-${month}`;
}

function AmortizationTooltip({ active, payload }: SimulatorTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const point = payload[0].payload;
  return (
    <div className="rounded-xl border border-slate-200 bg-white/95 p-3 text-xs shadow-xl backdrop-blur dark:border-slate-700 dark:bg-slate-900/95">
      <p className="mb-1.5 font-semibold text-slate-900 dark:text-white">
        Month {point?.monthIndex ?? 0} • {formatMonthYear(point?.monthDate)}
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

export function PayoffSimulator({
  activeDebts,
  savedPlan,
  onPlanSaved,
  onViewComparison,
}: PayoffSimulatorProps) {
  const [plannerMode, setPlannerMode] = useState<PlannerMode>(() =>
    savedPlan?.goal_date ? "goal_date" : "extra_payment"
  );
  const [extraMonthly, setExtraMonthly] = useState<number>(
    () => savedPlan?.extra_monthly_payment ?? 200
  );
  const [goalMonth, setGoalMonth] = useState<string>(() =>
    savedPlan?.goal_date ? savedPlan.goal_date.slice(0, 7) : addMonthsToYm(24)
  );
  const [lumpSum, setLumpSum] = useState<number>(0);
  const [includeEstimatedCharges, setIncludeEstimatedCharges] = useState<boolean>(true);
  const [selectedStrategy, setSelectedStrategy] = useState<PayoffStrategy>(
    () => savedPlan?.strategy ?? "avalanche"
  );
  const [comparison, setComparison] = useState<PayoffComparisonResponse | null>(null);
  const [simulatedParamsKey, setSimulatedParamsKey] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const canWrite = useCanWrite();
  const [savingPlan, setSavingPlan] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [saveSuccessMsg, setSaveSuccessMsg] = useState<string | null>(null);

  const hasPayableDebt = useMemo(
    () => activeDebts.some((d) => d.is_active && d.balance > 0),
    [activeDebts]
  );

  const totalEstimatedMonthlyCharges = useMemo(
    () => activeDebts.reduce((sum, d) => sum + (d.estimated_monthly_charge ?? 0), 0),
    [activeDebts]
  );
  const hasAnyScheduledCharges = useMemo(
    () => activeDebts.some((d) => d.has_scheduled_charge),
    [activeDebts]
  );

  const activeDebtsById = useMemo(
    () => new Map(activeDebts.map((d) => [d.id, d])),
    [activeDebts]
  );

  const minGoalMonth = useMemo(() => addMonthsToYm(1), []);
  const maxGoalMonth = useMemo(() => addMonthsToYm(MAX_GOAL_HORIZON_MONTHS), []);

  const validationError = useMemo<string | null>(() => {
    if (!Number.isFinite(lumpSum) || lumpSum < 0 || lumpSum > MAX_MONETARY_AMOUNT) {
      return "One-time lump sum must be between $0.00 and $999,999,999.99.";
    }
    if (plannerMode === "extra_payment") {
      if (
        !Number.isFinite(extraMonthly) ||
        extraMonthly < 0 ||
        extraMonthly > MAX_MONETARY_AMOUNT
      ) {
        return "Extra monthly payment must be between $0.00 and $999,999,999.99.";
      }
    } else {
      if (!isValidYearMonth(goalMonth)) {
        return "Enter a valid target debt-free month (YYYY-MM).";
      }
      if (goalMonth < minGoalMonth) {
        return `Target debt-free month must be ${minGoalMonth} or later.`;
      }
      if (goalMonth > maxGoalMonth) {
        return `Target debt-free month must be on or before ${maxGoalMonth} (50-year max horizon).`;
      }
    }
    return null;
  }, [plannerMode, extraMonthly, lumpSum, goalMonth, minGoalMonth, maxGoalMonth]);

  const activeDebtsSignature = useMemo(
    () =>
      activeDebts
        .map(
          (d) =>
            `${d.id}:${d.balance}:${d.apr}:${d.min_payment}:${d.estimated_monthly_charge ?? 0}:${d.is_active}`
        )
        .join("|"),
    [activeDebts]
  );

  const currentParamsKey = useMemo(
    () =>
      JSON.stringify({
        plannerMode,
        selectedStrategy,
        goalMonth,
        extraMonthly: Number.isFinite(extraMonthly) ? extraMonthly : "invalid",
        lumpSum: Number.isFinite(lumpSum) ? lumpSum : "invalid",
        includeEstimatedCharges,
        activeDebtsSignature,
      }),
    [
      plannerMode,
      selectedStrategy,
      goalMonth,
      extraMonthly,
      lumpSum,
      includeEstimatedCharges,
      activeDebtsSignature,
    ]
  );

  const isSimulationPending =
    hasPayableDebt && !validationError && simulatedParamsKey !== currentParamsKey;

  useEffect(() => {
    if (!hasPayableDebt) {
      setComparison(null);
      setSimulatedParamsKey(null);
      setLoading(false);
      return;
    }
    if (validationError) {
      setLoading(false);
      setErrorMsg(null);
      return;
    }

    let cancelled = false;
    const requestKey = currentParamsKey;
    const timer = window.setTimeout(async () => {
      setLoading(true);
      setErrorMsg(null);
      try {
        const safeLumpSum = Math.max(0, roundMoney(lumpSum));
        const safeExtraMonthly = Math.max(0, roundMoney(extraMonthly));
        const result = await api.simulatePayoff(
          plannerMode === "goal_date"
            ? {
                strategy: selectedStrategy,
                goal_date: goalMonth,
                lump_sum_payment: safeLumpSum,
                include_estimated_charges: includeEstimatedCharges,
              }
            : {
                strategy: selectedStrategy,
                extra_monthly_payment: safeExtraMonthly,
                lump_sum_payment: safeLumpSum,
                include_estimated_charges: includeEstimatedCharges,
              }
        );
        if (!cancelled) {
          setComparison(result);
          setSimulatedParamsKey(requestKey);
        }
      } catch (err) {
        if (!cancelled) {
          setErrorMsg(
            err instanceof ApiError ? err.message : "Failed to run payoff simulation."
          );
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }, 220);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [
    plannerMode,
    extraMonthly,
    goalMonth,
    lumpSum,
    includeEstimatedCharges,
    selectedStrategy,
    hasPayableDebt,
    validationError,
    currentParamsKey,
  ]);

  const chartData = useMemo<MergedPoint[]>(() => {
    if (!comparison) return [];
    const byMonth = new Map<number, MergedPoint>();

    const upsert = (
      monthIndex: number,
      monthDate: string,
      key: "avalanche" | "snowball" | "minimums",
      balance: number
    ) => {
      const existing = byMonth.get(monthIndex);
      if (existing) {
        existing[key] = Number(balance.toFixed(2));
        if (!existing.monthDate && monthDate) {
          existing.monthDate = monthDate;
          existing.label = formatMonthYear(monthDate);
        }
      } else {
        byMonth.set(monthIndex, {
          monthIndex,
          monthDate,
          label: formatMonthYear(monthDate),
          avalanche: key === "avalanche" ? Number(balance.toFixed(2)) : null,
          snowball: key === "snowball" ? Number(balance.toFixed(2)) : null,
          minimums: key === "minimums" ? Number(balance.toFixed(2)) : null,
        });
      }
    };

    for (const pt of comparison.avalanche.timeline) {
      upsert(pt.month_index, pt.month_date, "avalanche", pt.total_balance);
    }
    for (const pt of comparison.snowball.timeline) {
      upsert(pt.month_index, pt.month_date, "snowball", pt.total_balance);
    }
    if (comparison.minimums_only?.timeline) {
      for (const pt of comparison.minimums_only.timeline) {
        upsert(pt.month_index, pt.month_date, "minimums", pt.total_balance);
      }
    }

    return Array.from(byMonth.values()).sort((a, b) => a.monthIndex - b.monthIndex);
  }, [comparison]);

  const activePlanSim =
    comparison == null
      ? null
      : selectedStrategy === "avalanche"
        ? comparison.avalanche
        : comparison.snowball;

  const effectiveExtraMonthly =
    plannerMode === "goal_date" && comparison?.goal_solution
      ? comparison.goal_solution.required_extra_monthly_payment
      : extraMonthly;

  async function handleSaveActivePlan() {
    if (!canWrite) return;
    if (validationError) {
      setErrorMsg(validationError);
      return;
    }
    if (isSimulationPending || loading || !comparison) {
      return;
    }
    setSavingPlan(true);
    setErrorMsg(null);
    setSaveSuccessMsg(null);
    try {
      const safeLumpSum = Math.max(0, roundMoney(lumpSum));
      const safeExtraMonthly = Math.max(0, roundMoney(extraMonthly));
      const plan = await api.savePayoffPlan(
        plannerMode === "goal_date"
          ? {
              strategy: selectedStrategy,
              goal_date: goalMonth,
              lump_sum_payment: safeLumpSum,
              include_estimated_charges: includeEstimatedCharges,
            }
          : {
              strategy: selectedStrategy,
              extra_monthly_payment: safeExtraMonthly,
              lump_sum_payment: safeLumpSum,
              include_estimated_charges: includeEstimatedCharges,
            }
      );
      onPlanSaved(plan);
      setSaveSuccessMsg(
        `Saved ${plan.strategy === "avalanche" ? "Avalanche" : "Snowball"} plan targeting ${formatCurrency(plan.target_monthly_payment)}/mo.`
      );
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to save payoff plan.");
    } finally {
      setSavingPlan(false);
    }
  }

  if (!hasPayableDebt) {
    return (
      <section className="rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center dark:border-slate-700 dark:bg-slate-900">
        <Calculator className="mx-auto h-10 w-10 text-slate-400" />
        <h2 className="mt-3 text-base font-semibold text-slate-900 dark:text-white">
          No Active Debt Balances to Simulate
        </h2>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Add at least one active debt account with a balance greater than $0.00 to compare Snowball
          and Avalanche payoff strategies or solve for a goal payoff date.
        </p>
      </section>
    );
  }

  return (
    <div className="space-y-6">
      {/* Saved Active Plan Summary Strip */}
      {savedPlan && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-sky-500/30 bg-sky-50 px-5 py-3.5 dark:bg-sky-950/35">
          <div className="flex items-center gap-3">
            <BookmarkCheck className="h-5 w-5 shrink-0 text-sky-600 dark:text-sky-400" />
            <div className="text-xs">
              <p className="font-semibold text-sky-950 dark:text-sky-100">
                Active Saved Plan:{" "}
                {savedPlan.strategy === "avalanche" ? "Avalanche" : "Snowball"} •{" "}
                {formatCurrency(savedPlan.target_monthly_payment)}/mo
                {savedPlan.goal_date
                  ? ` (Goal: ${formatMonthYear(savedPlan.goal_date)})`
                  : savedPlan.projected_debt_free_date
                    ? ` (Debt-free: ${formatMonthYear(savedPlan.projected_debt_free_date)})`
                    : ""}
              </p>
              <p className="text-sky-800/80 dark:text-sky-300/80">
                Started {formatDate(savedPlan.plan_start_date)} from{" "}
                {formatCurrency(savedPlan.baseline_total_debt)} baseline debt
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onViewComparison}
            className="inline-flex items-center gap-1.5 rounded-xl bg-sky-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-sky-500 dark:bg-sky-500 dark:text-slate-950 dark:hover:bg-sky-400"
          >
            View Plan vs. Actual
            <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Controls Card */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
        <div className="mb-5 flex flex-col justify-between gap-3 lg:flex-row lg:items-center">
          <div>
            <h2 className="text-base font-semibold text-slate-900 dark:text-white">
              Goal-Date &amp; Payoff Strategy Planner
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Choose Avalanche or Snowball, then plan by extra monthly budget or solve for a target
              debt-free date.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {(loading || isSimulationPending) && (
              <span className="text-xs font-medium text-emerald-600 dark:text-emerald-400">
                Simulating...
              </span>
            )}
            {canWrite && (
              <button
                type="button"
                disabled={
                  savingPlan ||
                  loading ||
                  isSimulationPending ||
                  !!validationError ||
                  !!errorMsg ||
                  !comparison
                }
                onClick={() => void handleSaveActivePlan()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                <Save className="h-3.5 w-3.5" />
                {savingPlan
                  ? "Saving..."
                  : savedPlan
                    ? "Update Active Plan"
                    : "Save Active Plan"}
              </button>
            )}
          </div>
        </div>

        {/* Strategy & Mode Selectors */}
        <div className="mb-6 flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 pb-5 dark:border-slate-800">
          {/* Strategy Toggle */}
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Strategy:
            </span>
            <div className="inline-flex rounded-xl bg-slate-100 p-1 dark:bg-slate-950">
              <button
                type="button"
                onClick={() => setSelectedStrategy("avalanche")}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  selectedStrategy === "avalanche"
                    ? "bg-white text-emerald-700 shadow-xs dark:bg-slate-800 dark:text-emerald-300"
                    : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                }`}
              >
                <Flame className="h-3.5 w-3.5" />
                Avalanche (Highest APR)
              </button>
              <button
                type="button"
                onClick={() => setSelectedStrategy("snowball")}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  selectedStrategy === "snowball"
                    ? "bg-white text-sky-700 shadow-xs dark:bg-slate-800 dark:text-sky-300"
                    : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                }`}
              >
                <Snowflake className="h-3.5 w-3.5" />
                Snowball (Lowest Balance)
              </button>
            </div>
          </div>

          {/* Mode Toggle */}
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Mode:
            </span>
            <div className="inline-flex rounded-xl bg-slate-100 p-1 dark:bg-slate-950">
              <button
                type="button"
                onClick={() => {
                  setPlannerMode("extra_payment");
                  setSaveSuccessMsg(null);
                }}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  plannerMode === "extra_payment"
                    ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                    : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                }`}
              >
                <Calculator className="h-3.5 w-3.5" />
                Extra Monthly Payment
              </button>
              <button
                type="button"
                onClick={() => {
                  setPlannerMode("goal_date");
                  setSaveSuccessMsg(null);
                }}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                  plannerMode === "goal_date"
                    ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                    : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                }`}
              >
                <Target className="h-3.5 w-3.5" />
                Goal Payoff Date
              </button>
            </div>
          </div>
        </div>

        <div className="grid gap-6 lg:grid-cols-2">
          {plannerMode === "extra_payment" ? (
            /* Extra Monthly Payment Slider + Input */
            <div>
              <div className="mb-2 flex items-center justify-between gap-2">
                <label
                  htmlFor="sim-extra-monthly-input"
                  className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300"
                >
                  Extra Monthly Payment
                </label>
                <div className="relative w-32">
                  <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-xs text-slate-400">
                    $
                  </span>
                  <input
                    id="sim-extra-monthly-input"
                    type="number"
                    min={0}
                    max={MAX_MONETARY_AMOUNT}
                    step={25}
                    value={extraMonthly}
                    onChange={(e) => {
                      const parsed = Number.parseFloat(e.target.value);
                      setExtraMonthly(Number.isFinite(parsed) && parsed >= 0 ? parsed : 0);
                      setSaveSuccessMsg(null);
                    }}
                    className="w-full rounded-lg border border-slate-300 bg-white py-1.5 pl-6 pr-2.5 text-right text-sm font-semibold text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  />
                </div>
              </div>
              <input
                aria-label="Extra monthly payment slider"
                type="range"
                min={0}
                max={2500}
                step={25}
                value={Math.min(extraMonthly, 2500)}
                onChange={(e) => {
                  setExtraMonthly(Number(e.target.value));
                  setSaveSuccessMsg(null);
                }}
                className="h-2 w-full cursor-pointer appearance-none rounded-lg bg-slate-200 accent-emerald-500 dark:bg-slate-800"
              />
              <div className="mt-1.5 flex justify-between text-[11px] text-slate-400">
                <span>$0</span>
                <span>$500</span>
                <span>$1,250</span>
                <span>$2,500+</span>
              </div>
            </div>
          ) : (
            /* Goal Payoff Date Input + Quick Presets */
            <div>
              <div className="mb-2 flex items-center justify-between gap-2">
                <label
                  htmlFor="sim-goal-date-input"
                  className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300"
                >
                  Target Debt-Free Month
                </label>
                <input
                  id="sim-goal-date-input"
                  type="month"
                  min={minGoalMonth}
                  max={maxGoalMonth}
                  value={goalMonth}
                  onChange={(e) => {
                    setGoalMonth(e.target.value);
                    setSaveSuccessMsg(null);
                  }}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-semibold text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>
              <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                <span className="mr-1 text-[11px] text-slate-400">Quick target:</span>
                {[
                  { label: "1 Year", months: 12 },
                  { label: "2 Years", months: 24 },
                  { label: "3 Years", months: 36 },
                  { label: "5 Years", months: 60 },
                ].map((preset) => {
                  const ym = addMonthsToYm(preset.months);
                  const active = goalMonth === ym;
                  return (
                    <button
                      key={preset.months}
                      type="button"
                      onClick={() => {
                        setGoalMonth(ym);
                        setSaveSuccessMsg(null);
                      }}
                      className={`rounded-full px-2.5 py-1 text-[11px] font-semibold transition ${
                        active
                          ? "bg-emerald-600 text-white dark:bg-emerald-500 dark:text-slate-950"
                          : "border border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 dark:hover:bg-slate-700"
                      }`}
                    >
                      {preset.label}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* One-Time Lump Sum Payment */}
          <div>
            <div className="mb-2 flex items-center justify-between gap-2">
              <label
                htmlFor="sim-lump-sum-input"
                className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300"
              >
                One-Time Lump Sum (Optional)
              </label>
              <div className="relative w-32">
                <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-xs text-slate-400">
                  $
                </span>
                <input
                  id="sim-lump-sum-input"
                  type="number"
                  min={0}
                  max={MAX_MONETARY_AMOUNT}
                  step={100}
                  value={lumpSum}
                  onChange={(e) => {
                    const parsed = Number.parseFloat(e.target.value);
                    setLumpSum(Number.isFinite(parsed) && parsed >= 0 ? parsed : 0);
                    setSaveSuccessMsg(null);
                  }}
                  className="w-full rounded-lg border border-slate-300 bg-white py-1.5 pl-6 pr-2.5 text-right text-sm font-semibold text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>
            </div>
            <input
              aria-label="One-time lump sum payment slider"
              type="range"
              min={0}
              max={10000}
              step={100}
              value={Math.min(lumpSum, 10000)}
              onChange={(e) => {
                setLumpSum(Number(e.target.value));
                setSaveSuccessMsg(null);
              }}
              className="h-2 w-full cursor-pointer appearance-none rounded-lg bg-slate-200 accent-sky-500 dark:bg-slate-800"
            />
            <div className="mt-1.5 flex justify-between text-[11px] text-slate-400">
              <span>$0</span>
              <span>$2,500</span>
              <span>$5,000</span>
              <span>$10,000+</span>
            </div>
          </div>
        </div>

        {/* Estimated Recurring Charges Toggle */}
        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-violet-500/25 bg-violet-50/50 px-3.5 py-2.5 dark:bg-violet-950/20">
          <label className="inline-flex cursor-pointer items-center gap-2.5 text-xs font-medium text-slate-700 dark:text-slate-200">
            <input
              type="checkbox"
              checked={includeEstimatedCharges}
              onChange={(e) => {
                setIncludeEstimatedCharges(e.target.checked);
                setSaveSuccessMsg(null);
              }}
              className="h-4 w-4 rounded accent-violet-600"
            />
            <span>
              Include scheduled estimated debt charges in payoff projection
              {hasAnyScheduledCharges && totalEstimatedMonthlyCharges > 0 && (
                <span className="ml-1.5 font-semibold text-violet-700 dark:text-violet-300">
                  ({formatCurrency(totalEstimatedMonthlyCharges)}/mo ·{" "}
                  {formatCurrency(totalEstimatedMonthlyCharges * 12)}/yr)
                </span>
              )}
            </span>
          </label>
          {activePlanSim && (activePlanSim.total_estimated_charges ?? 0) > 0 && (
            <span className="rounded-md bg-violet-500/15 px-2 py-0.5 text-[11px] font-semibold tabular-nums text-violet-800 dark:text-violet-200">
              +{formatCurrency(activePlanSim.total_estimated_charges ?? 0)} projected charges
            </span>
          )}
        </div>

        {/* Goal-Date Solver Result Box */}
        {plannerMode === "goal_date" && comparison?.goal_solution && (
          <div className="mt-6 rounded-xl border border-emerald-500/30 bg-emerald-50/70 p-4 dark:bg-emerald-950/30">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <CalendarClock className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
                <span className="text-xs font-semibold uppercase tracking-wide text-emerald-800 dark:text-emerald-300">
                  Required Payment for {formatMonthYear(comparison.goal_solution.goal_date)} Goal (
                  {selectedStrategy === "avalanche" ? "Avalanche" : "Snowball"})
                </span>
              </div>
              {comparison.goal_solution.already_achievable_with_minimums && (
                <span className="rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-800 dark:text-emerald-200">
                  Achievable with Minimums
                </span>
              )}
            </div>

            <div className="mt-3 grid gap-4 sm:grid-cols-3">
              <div>
                <p className="text-xs text-slate-600 dark:text-slate-400">
                  Required Total Monthly Payment
                </p>
                <p className="mt-0.5 text-xl font-bold tabular-nums text-slate-900 dark:text-white">
                  {formatCurrency(comparison.goal_solution.required_monthly_payment)}
                  <span className="text-xs font-normal text-slate-500"> / mo</span>
                </p>
              </div>
              <div>
                <p className="text-xs text-slate-600 dark:text-slate-400">
                  Required Extra Above Minimums
                </p>
                <p className="mt-0.5 text-xl font-bold tabular-nums text-emerald-700 dark:text-emerald-400">
                  +{formatCurrency(comparison.goal_solution.required_extra_monthly_payment)}
                  <span className="text-xs font-normal text-slate-500">
                    {" "}
                    (on {formatCurrency(comparison.goal_solution.total_monthly_minimums)} mins)
                  </span>
                </p>
              </div>
              <div>
                <p className="text-xs text-slate-600 dark:text-slate-400">Projected Completion</p>
                <p className="mt-0.5 text-xl font-bold tabular-nums text-slate-900 dark:text-white">
                  {comparison.goal_solution.projected_months_to_debt_free} mo
                  <span className="ml-1.5 text-xs font-medium text-slate-500">
                    ({formatMonthYear(comparison.goal_solution.projected_debt_free_date)})
                  </span>
                </p>
              </div>
            </div>
          </div>
        )}
      </section>

      {saveSuccessMsg && (
        <div
          role="status"
          aria-live="polite"
          className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-500/40 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-200"
        >
          <span className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            {saveSuccessMsg}
          </span>
          <button
            type="button"
            onClick={onViewComparison}
            className="text-xs font-semibold underline underline-offset-2 hover:text-emerald-600 dark:hover:text-emerald-100"
          >
            Open Plan vs. Actual →
          </button>
        </div>
      )}

      {(validationError || errorMsg) && (
        <div
          role="alert"
          aria-live="assertive"
          className="rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
        >
          {validationError ?? errorMsg}
        </div>
      )}

      {comparison && (
        <>
          {/* Savings Callout Banner */}
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-emerald-500/30 bg-emerald-50 px-5 py-4 dark:bg-emerald-950/40">
            <div className="flex items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-500/20 text-emerald-700 dark:text-emerald-300">
                <Award className="h-5 w-5" />
              </div>
              <div>
                <p className="text-sm font-semibold text-emerald-950 dark:text-emerald-100">
                  {comparison.interest_saved_by_avalanche > 0
                    ? `Avalanche saves ${formatCurrency(comparison.interest_saved_by_avalanche)} in interest vs. Snowball`
                    : comparison.interest_saved_by_avalanche < 0
                      ? `Snowball saves ${formatCurrency(Math.abs(comparison.interest_saved_by_avalanche))} in interest vs. Avalanche`
                      : "Avalanche and Snowball result in the same total interest"}
                </p>
                <p className="text-xs text-emerald-800 dark:text-emerald-300/90">
                  {comparison.months_saved_by_avalanche > 0
                    ? `Debt-free ${comparison.months_saved_by_avalanche} month${comparison.months_saved_by_avalanche === 1 ? "" : "s"} sooner with Avalanche.`
                    : comparison.minimums_only
                      ? `Adding ${formatCurrency(effectiveExtraMonthly)}/mo saves ${formatCurrency(
                          Math.max(
                            0,
                            comparison.minimums_only.total_interest -
                              comparison.avalanche.total_interest
                          )
                        )} compared to minimum payments alone.`
                      : "Target highest APR first (Avalanche) or smallest balance first (Snowball)."}
                </p>
              </div>
            </div>
          </div>

          {/* Strategy Comparison Cards */}
          <div
            className={`grid gap-4 ${
              comparison.minimums_only ? "md:grid-cols-3" : "md:grid-cols-2"
            }`}
          >
            {/* Avalanche Card */}
            <button
              type="button"
              onClick={() => setSelectedStrategy("avalanche")}
              className={`rounded-2xl border p-5 text-left transition ${
                selectedStrategy === "avalanche"
                  ? "border-emerald-500 bg-white ring-2 ring-emerald-500/20 dark:bg-slate-900"
                  : "border-slate-200 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-slate-700"
              }`}
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Flame className="h-5 w-5 text-emerald-500" />
                  <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                    Avalanche (Highest APR)
                  </h3>
                </div>
                {selectedStrategy === "avalanche" && (
                  <span className="rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300">
                    Selected
                  </span>
                )}
              </div>
              <dl className="mt-4 grid grid-cols-2 gap-3 text-xs">
                <div>
                  <dt className="text-slate-500 dark:text-slate-400">Debt-Free Date</dt>
                  <dd className="mt-0.5 text-sm font-bold text-slate-900 dark:text-white">
                    {formatMonthYear(comparison.avalanche.debt_free_date)}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500 dark:text-slate-400">Time to Payoff</dt>
                  <dd className="mt-0.5 text-sm font-bold text-slate-900 dark:text-white">
                    {comparison.avalanche.months_to_debt_free} mo
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500 dark:text-slate-400">Total Interest</dt>
                  <dd className="mt-0.5 text-sm font-semibold text-rose-600 dark:text-rose-400">
                    {formatCurrency(comparison.avalanche.total_interest)}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500 dark:text-slate-400">Total Paid</dt>
                  <dd className="mt-0.5 text-sm font-semibold text-slate-800 dark:text-slate-200">
                    {formatCurrency(comparison.avalanche.total_paid)}
                  </dd>
                </div>
              </dl>
            </button>

            {/* Snowball Card */}
            <button
              type="button"
              onClick={() => setSelectedStrategy("snowball")}
              className={`rounded-2xl border p-5 text-left transition ${
                selectedStrategy === "snowball"
                  ? "border-sky-500 bg-white ring-2 ring-sky-500/20 dark:bg-slate-900"
                  : "border-slate-200 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-slate-700"
              }`}
            >
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Snowflake className="h-5 w-5 text-sky-500" />
                  <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                    Snowball (Lowest Balance)
                  </h3>
                </div>
                {selectedStrategy === "snowball" && (
                  <span className="rounded-full bg-sky-500/15 px-2 py-0.5 text-[11px] font-semibold text-sky-700 dark:text-sky-300">
                    Selected
                  </span>
                )}
              </div>
              <dl className="mt-4 grid grid-cols-2 gap-3 text-xs">
                <div>
                  <dt className="text-slate-500 dark:text-slate-400">Debt-Free Date</dt>
                  <dd className="mt-0.5 text-sm font-bold text-slate-900 dark:text-white">
                    {formatMonthYear(comparison.snowball.debt_free_date)}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500 dark:text-slate-400">Time to Payoff</dt>
                  <dd className="mt-0.5 text-sm font-bold text-slate-900 dark:text-white">
                    {comparison.snowball.months_to_debt_free} mo
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500 dark:text-slate-400">Total Interest</dt>
                  <dd className="mt-0.5 text-sm font-semibold text-rose-600 dark:text-rose-400">
                    {formatCurrency(comparison.snowball.total_interest)}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500 dark:text-slate-400">Total Paid</dt>
                  <dd className="mt-0.5 text-sm font-semibold text-slate-800 dark:text-slate-200">
                    {formatCurrency(comparison.snowball.total_paid)}
                  </dd>
                </div>
              </dl>
            </button>

            {/* Minimums Baseline Card */}
            {comparison.minimums_only && (
              <div className="rounded-2xl border border-slate-200 bg-slate-50 p-5 dark:border-slate-800 dark:bg-slate-900/60">
                <div className="flex items-center gap-2">
                  <TrendingDown className="h-5 w-5 text-slate-400" />
                  <h3 className="text-base font-semibold text-slate-800 dark:text-slate-200">
                    Minimums Only
                  </h3>
                </div>
                <dl className="mt-4 grid grid-cols-2 gap-3 text-xs">
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Debt-Free Date</dt>
                    <dd className="mt-0.5 text-sm font-bold text-slate-900 dark:text-white">
                      {comparison.minimums_only.capped_at_max_months
                        ? "50+ yrs"
                        : formatMonthYear(comparison.minimums_only.debt_free_date)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Time to Payoff</dt>
                    <dd className="mt-0.5 text-sm font-bold text-slate-900 dark:text-white">
                      {comparison.minimums_only.capped_at_max_months
                        ? "600+ mo"
                        : `${comparison.minimums_only.months_to_debt_free} mo`}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Total Interest</dt>
                    <dd className="mt-0.5 text-sm font-semibold text-rose-600 dark:text-rose-400">
                      {formatCurrency(comparison.minimums_only.total_interest)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Total Paid</dt>
                    <dd className="mt-0.5 text-sm font-semibold text-slate-800 dark:text-slate-200">
                      {formatCurrency(comparison.minimums_only.total_paid)}
                    </dd>
                  </div>
                </dl>
              </div>
            )}
          </div>

          {/* Step-by-Step Ordered Debt Payoff Plan */}
          {activePlanSim && activePlanSim.payoff_order.length > 0 && (
            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="flex items-center gap-2">
                    <ListOrdered className="h-4 w-4 text-emerald-500" />
                    <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                      Ordered Debt Payoff Plan (
                      {selectedStrategy === "avalanche"
                        ? "Avalanche — Highest APR First"
                        : "Snowball — Lowest Balance First"}
                      )
                    </h3>
                  </div>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    Pay minimums on every debt while directing extra funds to #1. As each debt hits
                    $0, its minimum rolls forward into the next priority debt.
                  </p>
                </div>
              </div>

              <ol className="space-y-3">
                {activePlanSim.payoff_order.map((step) => {
                  const isFirst = step.priority === 1;
                  return (
                    <li
                      key={step.debt_account_id}
                      className={`rounded-xl border p-4 transition ${
                        isFirst
                          ? "border-emerald-500/40 bg-emerald-50/40 dark:bg-emerald-950/20"
                          : "border-slate-200 bg-slate-50/60 dark:border-slate-800 dark:bg-slate-950/40"
                      }`}
                    >
                      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
                        <div className="flex items-start gap-3">
                          <span
                            className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-sm font-bold ${
                              isFirst
                                ? "bg-emerald-600 text-white dark:bg-emerald-500 dark:text-slate-950"
                                : "bg-slate-200 text-slate-800 dark:bg-slate-800 dark:text-slate-200"
                            }`}
                          >
                            #{step.priority}
                          </span>
                          <div>
                            <div className="flex flex-wrap items-center gap-2">
                              <h4 className="text-sm font-semibold text-slate-900 dark:text-white">
                                {formatAccountLabel({
                                  name: step.name,
                                  account_last4: activeDebtsById.get(step.debt_account_id)?.account_last4,
                                })}
                              </h4>
                              <span className="rounded-md bg-rose-500/10 px-2 py-0.5 text-[11px] font-semibold text-rose-700 dark:text-rose-300">
                                {formatPercent(step.apr, 2)} APR
                              </span>
                              {isFirst ? (
                                <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300">
                                  Focus First • {formatCurrency(step.focused_monthly_payment)}/mo
                                </span>
                              ) : (
                                <span className="rounded-full bg-sky-500/15 px-2.5 py-0.5 text-[11px] font-semibold text-sky-700 dark:text-sky-300">
                                  Rollover +{formatCurrency(step.rollover_amount)}/mo at Month{" "}
                                  {step.focus_start_month} →{" "}
                                  {formatCurrency(step.focused_monthly_payment)}/mo
                                </span>
                              )}
                            </div>
                            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                              Starting Balance:{" "}
                              <span className="font-semibold text-slate-800 dark:text-slate-200">
                                {formatCurrency(step.initial_balance)}
                              </span>{" "}
                              • Min Payment:{" "}
                              <span className="font-semibold text-slate-800 dark:text-slate-200">
                                {formatCurrency(step.min_payment)}/mo
                              </span>{" "}
                              • Total Interest:{" "}
                              <span className="font-semibold text-rose-600 dark:text-rose-400">
                                {formatCurrency(step.total_interest)}
                              </span>
                            </p>
                          </div>
                        </div>

                        <div className="shrink-0 text-left sm:text-right">
                          <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                            Projected Payoff
                          </p>
                          <p className="text-sm font-bold text-slate-900 dark:text-white">
                            {step.target_payoff_date
                              ? formatDate(step.target_payoff_date)
                              : "Beyond 50 yrs"}
                          </p>
                          <p className="text-xs text-slate-500 dark:text-slate-400">
                            Month {step.target_payoff_month}
                          </p>
                        </div>
                      </div>
                    </li>
                  );
                })}
              </ol>
            </section>
          )}

          {/* Month-by-Month Amortization Curve */}
          <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
            <div className="mb-4">
              <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                Month-by-Month Amortization Curve
              </h3>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Remaining total debt balance projected over time
              </p>
            </div>

            <div className="h-80 w-full">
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
                    minTickGap={28}
                  />
                  <YAxis
                    tickFormatter={(v: number) => formatCompactCurrency(v)}
                    tick={{ fontSize: 11, fill: "#94a3b8" }}
                    tickLine={false}
                    axisLine={false}
                    width={62}
                  />
                  <Tooltip content={<AmortizationTooltip />} />
                  <Legend wrapperStyle={{ fontSize: "12px" }} />
                  <Line
                    type="monotone"
                    dataKey="avalanche"
                    name="Avalanche"
                    stroke="#10b981"
                    strokeWidth={2.5}
                    dot={false}
                    connectNulls
                  />
                  <Line
                    type="monotone"
                    dataKey="snowball"
                    name="Snowball"
                    stroke="#0ea5e9"
                    strokeWidth={2.5}
                    strokeDasharray="6 3"
                    dot={false}
                    connectNulls
                  />
                  {comparison.minimums_only && (
                    <Line
                      type="monotone"
                      dataKey="minimums"
                      name="Minimums Only"
                      stroke="#94a3b8"
                      strokeWidth={1.75}
                      strokeDasharray="3 3"
                      dot={false}
                      connectNulls
                    />
                  )}
                </LineChart>
              </ResponsiveContainer>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
