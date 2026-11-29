import { useEffect, useMemo, useState } from "react";
import { Award, Calculator, Flame, Snowflake, TrendingDown } from "lucide-react";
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
import type {
  DebtAccountResponse,
  PayoffComparisonResponse,
  PayoffStrategy,
} from "../types/api";
import {
  formatCompactCurrency,
  formatCurrency,
  formatDate,
  formatMonthYear,
} from "../utils/format";

interface PayoffSimulatorProps {
  activeDebts: DebtAccountResponse[];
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

export function PayoffSimulator({ activeDebts }: PayoffSimulatorProps) {
  const [extraMonthly, setExtraMonthly] = useState<number>(200);
  const [lumpSum, setLumpSum] = useState<number>(0);
  const [selectedStrategy, setSelectedStrategy] = useState<PayoffStrategy>("avalanche");
  const [comparison, setComparison] = useState<PayoffComparisonResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const hasPayableDebt = useMemo(
    () => activeDebts.some((d) => d.is_active && d.balance > 0),
    [activeDebts]
  );

  useEffect(() => {
    if (!hasPayableDebt) {
      setComparison(null);
      return;
    }

    let cancelled = false;
    const timer = window.setTimeout(async () => {
      setLoading(true);
      setErrorMsg(null);
      try {
        const result = await api.simulatePayoff({
          strategy: selectedStrategy,
          extra_monthly_payment: Math.max(0, Number(extraMonthly.toFixed(2))),
          lump_sum_payment: Math.max(0, Number(lumpSum.toFixed(2))),
        });
        if (!cancelled) {
          setComparison(result);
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
  }, [extraMonthly, lumpSum, selectedStrategy, hasPayableDebt]);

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
    if (comparison.minimums?.timeline) {
      for (const pt of comparison.minimums.timeline) {
        upsert(pt.month_index, pt.month_date, "minimums", pt.total_balance);
      }
    }

    return Array.from(byMonth.values()).sort((a, b) => a.monthIndex - b.monthIndex);
  }, [comparison]);

  const activePlan =
    comparison == null
      ? null
      : selectedStrategy === "avalanche"
        ? comparison.avalanche
        : comparison.snowball;

  if (!hasPayableDebt) {
    return (
      <section className="rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center dark:border-slate-700 dark:bg-slate-900">
        <Calculator className="mx-auto h-10 w-10 text-slate-400" />
        <h2 className="mt-3 text-base font-semibold text-slate-900 dark:text-white">
          No Active Debt Balances to Simulate
        </h2>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Add at least one active debt account with a balance greater than $0.00 to compare Snowball
          and Avalanche payoff strategies.
        </p>
      </section>
    );
  }

  return (
    <div className="space-y-6">
      {/* Controls Card */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
        <div className="mb-5 flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-base font-semibold text-slate-900 dark:text-white">
              Payoff Strategy Controls
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Adjust extra monthly payments or a one-time lump sum to compare Snowball vs. Avalanche
            </p>
          </div>
          {loading && (
            <span className="text-xs font-medium text-emerald-600 dark:text-emerald-400">
              Simulating...
            </span>
          )}
        </div>

        <div className="grid gap-6 lg:grid-cols-2">
          {/* Extra Monthly Payment Slider + Input */}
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
                  step={25}
                  value={extraMonthly}
                  onChange={(e) => {
                    const parsed = Number.parseFloat(e.target.value);
                    setExtraMonthly(Number.isFinite(parsed) && parsed >= 0 ? parsed : 0);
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
              onChange={(e) => setExtraMonthly(Number(e.target.value))}
              className="h-2 w-full cursor-pointer appearance-none rounded-lg bg-slate-200 accent-emerald-500 dark:bg-slate-800"
            />
            <div className="mt-1.5 flex justify-between text-[11px] text-slate-400">
              <span>$0</span>
              <span>$500</span>
              <span>$1,250</span>
              <span>$2,500+</span>
            </div>
          </div>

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
                  step={100}
                  value={lumpSum}
                  onChange={(e) => {
                    const parsed = Number.parseFloat(e.target.value);
                    setLumpSum(Number.isFinite(parsed) && parsed >= 0 ? parsed : 0);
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
              onChange={(e) => setLumpSum(Number(e.target.value))}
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
      </section>

      {errorMsg && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          {errorMsg}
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
                    : comparison.minimums
                      ? `Adding ${formatCurrency(extraMonthly)}/mo saves ${formatCurrency(
                          Math.max(
                            0,
                            comparison.minimums.total_interest - comparison.avalanche.total_interest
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
              comparison.minimums ? "md:grid-cols-3" : "md:grid-cols-2"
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

            {/* Optional Minimums Baseline Card */}
            {comparison.minimums && (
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
                      {formatMonthYear(comparison.minimums.debt_free_date)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Time to Payoff</dt>
                    <dd className="mt-0.5 text-sm font-bold text-slate-900 dark:text-white">
                      {comparison.minimums.months_to_debt_free} mo
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Total Interest</dt>
                    <dd className="mt-0.5 text-sm font-semibold text-rose-600 dark:text-rose-400">
                      {formatCurrency(comparison.minimums.total_interest)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500 dark:text-slate-400">Total Paid</dt>
                    <dd className="mt-0.5 text-sm font-semibold text-slate-800 dark:text-slate-200">
                      {formatCurrency(comparison.minimums.total_paid)}
                    </dd>
                  </div>
                </dl>
              </div>
            )}
          </div>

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
                  {comparison.minimums && (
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

          {/* Per-Account Payoff Breakdown */}
          {activePlan && activePlan.accounts.length > 0 && (
            <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
              <div className="mb-4 flex items-center justify-between gap-2">
                <div>
                  <h3 className="text-base font-semibold text-slate-900 dark:text-white">
                    Account Payoff Schedule (
                    {selectedStrategy === "avalanche" ? "Avalanche" : "Snowball"})
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    Click either strategy card above to switch breakdown
                  </p>
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead>
                    <tr className="border-b border-slate-200 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-800 dark:text-slate-400">
                      <th className="pb-2.5 pr-4">Account</th>
                      <th className="pb-2.5 pr-4">Payoff Date</th>
                      <th className="pb-2.5 pr-4 text-right">Months</th>
                      <th className="pb-2.5 pr-4 text-right">Interest Paid</th>
                      <th className="pb-2.5 text-right">Total Paid</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                    {activePlan.accounts.map((acc) => (
                      <tr key={acc.debt_account_id}>
                        <td className="py-3 pr-4 font-medium text-slate-900 dark:text-white">
                          {acc.name}
                        </td>
                        <td className="py-3 pr-4 text-slate-600 dark:text-slate-300">
                          {formatDate(acc.payoff_date)}
                        </td>
                        <td className="py-3 pr-4 text-right tabular-nums text-slate-700 dark:text-slate-300">
                          {acc.months_to_payoff}
                        </td>
                        <td className="py-3 pr-4 text-right font-medium tabular-nums text-rose-600 dark:text-rose-400">
                          {formatCurrency(acc.total_interest)}
                        </td>
                        <td className="py-3 text-right font-semibold tabular-nums text-slate-900 dark:text-white">
                          {formatCurrency(acc.total_paid)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}
