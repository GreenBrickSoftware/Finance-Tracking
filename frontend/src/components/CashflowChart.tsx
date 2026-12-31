import { useMemo } from "react";
import { AlertTriangle, CalendarRange, Settings, TrendingDown } from "lucide-react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { AssetAccountResponse, CashflowForecastResponse } from "../types/api";
import {
  formatAccountLabel,
  formatCompactCurrency,
  formatCurrency,
  formatDate,
  formatShortDate,
} from "../utils/format";

interface CashflowChartProps {
  forecast: CashflowForecastResponse | null;
  loading: boolean;
  days: 30 | 60 | 90;
  onDaysChange: (days: 30 | 60 | 90) => void;
  liquidAccounts: AssetAccountResponse[];
  allAccounts?: AssetAccountResponse[];
  defaultAssetIds?: number[] | null;
  selectedAccountId: number | null;
  onSelectAccount: (accountId: number | null) => void;
  onOpenSettings?: () => void;
}

interface ChartPoint {
  date: string;
  label: string;
  balance: number;
  delta: number;
  events: string[];
  debtChargesDelta: number;
  debtChargeEvents: string[];
  isNegative: boolean;
  isLowest: boolean;
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: ChartPoint }>;
}

function ForecastTooltip({ active, payload }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const point = payload[0].payload;
  return (
    <div className="max-w-xs rounded-xl border border-slate-200 bg-white/95 p-3 text-xs shadow-xl backdrop-blur dark:border-slate-700 dark:bg-slate-900/95">
      <div className="mb-1.5 flex items-center justify-between gap-4">
        <span className="font-semibold text-slate-900 dark:text-white">
          {formatDate(point.date)}
        </span>
        {point.isNegative && (
          <span className="rounded-md bg-rose-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-rose-600 dark:text-rose-400">
            Negative
          </span>
        )}
        {!point.isNegative && point.isLowest && (
          <span className="rounded-md bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-600 dark:text-amber-400">
            Lowest Point
          </span>
        )}
      </div>
      <div className="space-y-1">
        <div className="flex justify-between gap-4">
          <span className="text-slate-500 dark:text-slate-400">Projected Balance</span>
          <span
            className={`font-semibold ${
              point.isNegative
                ? "text-rose-600 dark:text-rose-400"
                : "text-slate-900 dark:text-white"
            }`}
          >
            {formatCurrency(point.balance)}
          </span>
        </div>
        {point.delta !== 0 && (
          <div className="flex justify-between gap-4">
            <span className="text-slate-500 dark:text-slate-400">Daily Change</span>
            <span
              className={`font-medium ${
                point.delta > 0
                  ? "text-emerald-600 dark:text-emerald-400"
                  : "text-rose-600 dark:text-rose-400"
              }`}
            >
              {point.delta > 0 ? "+" : ""}
              {formatCurrency(point.delta)}
            </span>
          </div>
        )}
      </div>
      {point.events.length > 0 && (
        <div className="mt-2 border-t border-slate-200 pt-2 dark:border-slate-800">
          <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-400">
            Scheduled Events
          </p>
          <ul className="space-y-0.5 text-slate-700 dark:text-slate-300">
            {point.events.slice(0, 5).map((ev, idx) => (
              <li key={`${point.date}-${idx}`} className="truncate">
                • {ev}
              </li>
            ))}
            {point.events.length > 5 && (
              <li className="text-slate-400">+{point.events.length - 5} more</li>
            )}
          </ul>
        </div>
      )}
      {point.debtChargeEvents.length > 0 && (
        <div className="mt-2 border-t border-slate-200 pt-2 dark:border-slate-800">
          <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-violet-500 dark:text-violet-400">
            Est. Debt Charges ({formatCurrency(point.debtChargesDelta)})
          </p>
          <ul className="space-y-0.5 text-violet-700 dark:text-violet-300">
            {point.debtChargeEvents.slice(0, 4).map((ev, idx) => (
              <li key={`${point.date}-dc-${idx}`} className="truncate">
                • {ev}
              </li>
            ))}
            {point.debtChargeEvents.length > 4 && (
              <li className="text-slate-400">+{point.debtChargeEvents.length - 4} more</li>
            )}
          </ul>
        </div>
      )}
    </div>
  );
}

interface CustomDotProps {
  cx?: number;
  cy?: number;
  payload?: ChartPoint;
}

function ForecastDot({ cx, cy, payload }: CustomDotProps) {
  if (cx === undefined || cy === undefined || !payload) return null;
  if (payload.isNegative) {
    return (
      <circle
        cx={cx}
        cy={cy}
        r={4.5}
        fill="#f43f5e"
        stroke="#ffffff"
        strokeWidth={1.5}
      />
    );
  }
  if (payload.isLowest) {
    return (
      <circle
        cx={cx}
        cy={cy}
        r={5}
        fill="#f59e0b"
        stroke="#ffffff"
        strokeWidth={1.5}
      />
    );
  }
  return null;
}

export function CashflowChart({
  forecast,
  loading,
  days,
  onDaysChange,
  liquidAccounts,
  allAccounts,
  defaultAssetIds = null,
  selectedAccountId,
  onSelectAccount,
  onOpenSettings,
}: CashflowChartProps) {
  const { series, lowestPoint, hasNegative } = useMemo(() => {
    if (!forecast || forecast.points.length === 0) {
      return { series: [] as ChartPoint[], lowestPoint: null as ChartPoint | null, hasNegative: false };
    }

    // Aggregate points by projection_date in case multiple accounts are returned per date.
    const byDate = new Map<
      string,
      {
        balance: number;
        delta: number;
        events: string[];
        debtChargesDelta: number;
        debtChargeEvents: string[];
        isNegative: boolean;
      }
    >();

    for (const pt of forecast.points) {
      const existing = byDate.get(pt.projection_date);
      if (existing) {
        existing.balance += pt.projected_balance;
        existing.delta += pt.delta;
        existing.events.push(...pt.events);
        existing.debtChargesDelta += pt.debt_charges_delta ?? 0;
        if (pt.debt_charge_events) {
          existing.debtChargeEvents.push(...pt.debt_charge_events);
        }
        existing.isNegative = existing.isNegative || pt.is_negative;
      } else {
        byDate.set(pt.projection_date, {
          balance: pt.projected_balance,
          delta: pt.delta,
          events: [...pt.events],
          debtChargesDelta: pt.debt_charges_delta ?? 0,
          debtChargeEvents: [...(pt.debt_charge_events ?? [])],
          isNegative: pt.is_negative,
        });
      }
    }

    const sortedDates = Array.from(byDate.keys()).sort((a, b) => a.localeCompare(b));
    let minVal = Infinity;
    let minDate: string | null = forecast.lowest_balance_date;

    for (const date of sortedDates) {
      const entry = byDate.get(date)!;
      if (entry.balance < minVal) {
        minVal = entry.balance;
        minDate = date;
      }
    }

    const built: ChartPoint[] = sortedDates.map((date) => {
      const entry = byDate.get(date)!;
      const neg = entry.isNegative || entry.balance < 0;
      return {
        date,
        label: formatShortDate(date),
        balance: Number(entry.balance.toFixed(2)),
        delta: Number(entry.delta.toFixed(2)),
        events: entry.events,
        debtChargesDelta: Number(entry.debtChargesDelta.toFixed(2)),
        debtChargeEvents: entry.debtChargeEvents,
        isNegative: neg,
        isLowest: date === minDate,
      };
    });

    const low = built.find((p) => p.isLowest) ?? null;
    const anyNeg = forecast.has_negative_balance_warning || built.some((p) => p.isNegative);
    return { series: built, lowestPoint: low, hasNegative: anyNeg };
  }, [forecast]);

  const dropdownAccounts = useMemo(() => {
    const byId = new Map<number, AssetAccountResponse>();
    for (const acc of liquidAccounts) {
      byId.set(acc.id, acc);
    }
    if (defaultAssetIds && allAccounts && allAccounts.length > 0) {
      const defaultSet = new Set(defaultAssetIds);
      for (const acc of allAccounts) {
        if (defaultSet.has(acc.id) && !byId.has(acc.id)) {
          byId.set(acc.id, acc);
        }
      }
    }
    return Array.from(byId.values());
  }, [liquidAccounts, allAccounts, defaultAssetIds]);

  const customDefaultCount = useMemo(() => {
    if (defaultAssetIds === null) return null;
    if (allAccounts && allAccounts.length > 0) {
      const allIds = new Set(allAccounts.map((acc) => acc.id));
      return new Set(defaultAssetIds.filter((id) => allIds.has(id))).size;
    }
    return new Set(defaultAssetIds).size;
  }, [defaultAssetIds, allAccounts]);

  const defaultOptionLabel =
    customDefaultCount === null
      ? "All Checking & Savings (default)"
      : `Custom Default (${customDefaultCount} ${
          customDefaultCount === 1 ? "account" : "accounts"
        })`;

  const selectedAccount = useMemo(() => {
    if (selectedAccountId === null) return null;
    return (
      dropdownAccounts.find((acc) => acc.id === selectedAccountId) ??
      allAccounts?.find((acc) => acc.id === selectedAccountId) ??
      null
    );
  }, [selectedAccountId, dropdownAccounts, allAccounts]);

  const subtitleText =
    selectedAccountId === null
      ? `Projected balance across ${defaultOptionLabel}`
      : selectedAccount
        ? `Projected balance for ${formatAccountLabel(selectedAccount)}`
        : "Projected balance across scheduled deposits and debits";

  const strokeColor = hasNegative ? "#f43f5e" : "#10b981";
  const gradientId = hasNegative ? "cashflowNegGrad" : "cashflowPosGrad";

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
      <div className="mb-4 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <div className="flex items-center gap-2">
            <CalendarRange className="h-5 w-5 text-emerald-500" />
            <h2 className="text-base font-semibold text-slate-900 dark:text-white">
              Cashflow Projection
            </h2>
            {onOpenSettings && (
              <button
                type="button"
                onClick={onOpenSettings}
                title="Configure default projection accounts in Settings"
                aria-label="Configure default projection accounts in Settings"
                className="inline-flex h-7 w-7 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 dark:text-slate-500 dark:hover:bg-slate-800 dark:hover:text-slate-200"
              >
                <Settings className="h-4 w-4" />
              </button>
            )}
          </div>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            {subtitleText}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {(dropdownAccounts.length > 0 || defaultAssetIds !== null) && (
            <select
              aria-label="Filter forecast by account"
              value={selectedAccountId ?? ""}
              onChange={(e) =>
                onSelectAccount(e.target.value ? Number(e.target.value) : null)
              }
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-slate-200"
            >
              <option value="">{defaultOptionLabel}</option>
              {dropdownAccounts.map((acc) => (
                <option key={acc.id} value={acc.id}>
                  {formatAccountLabel(acc)} ({formatCurrency(acc.balance)})
                </option>
              ))}
            </select>
          )}

          <div
            role="group"
            aria-label="Projection horizon"
            className="inline-flex rounded-lg bg-slate-100 p-0.5 dark:bg-slate-950"
          >
            {([30, 60, 90] as const).map((option) => (
              <button
                key={option}
                type="button"
                onClick={() => onDaysChange(option)}
                className={`rounded-md px-2.5 py-1 text-xs font-semibold transition ${
                  days === option
                    ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                    : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-200"
                }`}
              >
                {option}D
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Warning / Lowest Balance Strip */}
      {forecast && (
        <div
          className={`mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 text-xs ${
            hasNegative
              ? "border-rose-300 bg-rose-50 text-rose-800 dark:border-rose-500/30 dark:bg-rose-950/50 dark:text-rose-200"
              : "border-slate-200 bg-slate-50 text-slate-600 dark:border-slate-800 dark:bg-slate-950/60 dark:text-slate-300"
          }`}
        >
          <div className="flex items-center gap-2">
            {hasNegative ? (
              <AlertTriangle className="h-4 w-4 shrink-0 text-rose-500" />
            ) : (
              <TrendingDown className="h-4 w-4 shrink-0 text-amber-500" />
            )}
            <span>
              {hasNegative ? (
                <>
                  <strong>Low/Negative Balance Alert:</strong> Balance dips to{" "}
                  <strong>{formatCurrency(lowestPoint?.balance ?? forecast.lowest_balance)}</strong>{" "}
                  on{" "}
                  <strong>
                    {formatDate(lowestPoint?.date ?? forecast.lowest_balance_date)}
                  </strong>
                  .
                </>
              ) : (
                <>
                  Lowest projected balance:{" "}
                  <strong className="text-slate-900 dark:text-white">
                    {formatCurrency(lowestPoint?.balance ?? forecast.lowest_balance)}
                  </strong>{" "}
                  {lowestPoint?.date || forecast.lowest_balance_date
                    ? `on ${formatDate(lowestPoint?.date ?? forecast.lowest_balance_date)}`
                    : ""}
                </>
              )}
            </span>
          </div>
          <span className="text-[11px] text-slate-500 dark:text-slate-400">
            {formatShortDate(forecast.start_date)} – {formatShortDate(forecast.end_date)}
          </span>
        </div>
      )}

      {forecast &&
        ((forecast.projected_debt_charges_total ?? 0) > 0 ||
          (forecast.estimated_monthly_debt_charges ?? 0) > 0) && (
          <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-violet-500/25 bg-violet-50/60 px-3.5 py-2 text-xs text-violet-900 dark:border-violet-500/25 dark:bg-violet-950/30 dark:text-violet-200">
            <span>
              Projected est. debt charges ({days}D):{" "}
              <strong className="tabular-nums">
                {formatCurrency(forecast.projected_debt_charges_total ?? 0)}
              </strong>{" "}
              <span className="text-[11px] text-violet-700/80 dark:text-violet-300/80">
                (tracked on debt balances; bank cash reflects payments)
              </span>
            </span>
            <span className="font-semibold tabular-nums">
              {formatCurrency(forecast.estimated_monthly_debt_charges ?? 0)}/mo ·{" "}
              {formatCurrency((forecast.estimated_monthly_debt_charges ?? 0) * 12)}/yr
            </span>
          </div>
        )}

      {loading ? (
        <div className="flex h-72 items-center justify-center text-sm text-slate-500 dark:text-slate-400">
          Calculating {days}-day projection...
        </div>
      ) : series.length === 0 ? (
        <div className="flex h-72 flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 p-6 text-center dark:border-slate-700">
          <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
            No projection data yet
          </p>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            Add checking/savings accounts and scheduled cashflows to forecast your balance.
          </p>
        </div>
      ) : (
        <div className="h-72 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={series} margin={{ top: 10, right: 12, left: 0, bottom: 0 }}>
              <defs>
                <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor={strokeColor} stopOpacity={0.28} />
                  <stop offset="95%" stopColor={strokeColor} stopOpacity={0.02} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-slate-200 dark:text-slate-800" />
              <XAxis
                dataKey="label"
                tick={{ fontSize: 11, fill: "#94a3b8" }}
                tickLine={false}
                axisLine={false}
                minTickGap={24}
              />
              <YAxis
                tickFormatter={(v: number) => formatCompactCurrency(v)}
                tick={{ fontSize: 11, fill: "#94a3b8" }}
                tickLine={false}
                axisLine={false}
                width={62}
              />
              <Tooltip content={<ForecastTooltip />} />
              <ReferenceLine y={0} stroke="#f43f5e" strokeDasharray="4 4" strokeWidth={1.25} />
              <Area
                type="monotone"
                dataKey="balance"
                stroke={strokeColor}
                strokeWidth={2.25}
                fill={`url(#${gradientId})`}
                dot={<ForecastDot />}
                activeDot={{ r: 5, fill: strokeColor, stroke: "#ffffff", strokeWidth: 2 }}
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      )}
    </section>
  );
}
