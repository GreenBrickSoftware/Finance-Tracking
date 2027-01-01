import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  CreditCard,
  Home,
  Landmark,
  LineChart,
  RefreshCw,
  Scale,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { CashflowChart } from "../components/CashflowChart";
import type { NavSection } from "../components/Layout";
import { LogPaymentModal } from "../components/LogPaymentModal";
import {
  PostTransactionModal,
  type PostTransactionCandidate,
} from "../components/PostTransactionModal";
import { UpcomingObligations } from "../components/UpcomingObligations";
import { useCanWrite } from "../contexts/AuthRoleContext";
import type {
  AssetAccountResponse,
  CashflowForecastResponse,
  DashboardSummaryResponse,
  DebtAccountResponse,
  ScheduledCashflowResponse,
  UpcomingObligationItem,
} from "../types/api";
import {
  buildUpcomingObligations,
  computeAssetTotals,
  formatAccountLabel,
  formatCurrency,
  formatMonthYear,
  formatPercent,
} from "../utils/format";

interface DashboardPageProps {
  onNavigate: (section: NavSection) => void;
}

export function DashboardPage({ onNavigate }: DashboardPageProps) {
  const canWrite = useCanWrite();
  const [summary, setSummary] = useState<DashboardSummaryResponse | null>(null);
  const [assets, setAssets] = useState<AssetAccountResponse[]>([]);
  const [debts, setDebts] = useState<DebtAccountResponse[]>([]);
  const [cashflows, setCashflows] = useState<ScheduledCashflowResponse[]>([]);
  const [forecast, setForecast] = useState<CashflowForecastResponse | null>(null);

  const [days, setDays] = useState<30 | 60 | 90>(60);
  const [selectedAccountId, setSelectedAccountId] = useState<number | null>(null);
  const [defaultAssetIds, setDefaultAssetIds] = useState<number[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [forecastLoading, setForecastLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [postModalCashflow, setPostModalCashflow] = useState<PostTransactionCandidate | null>(null);
  const [paymentModalDebt, setPaymentModalDebt] = useState<DebtAccountResponse | null>(null);

  const loadCoreData = useCallback(async () => {
    setErrorMsg(null);
    setLoading(true);
    try {
      const [dashboardData, assetList, debtList, cashflowList, forecastDefaults] = await Promise.all([
        api.getDashboard(),
        api.listAssets(),
        api.listDebts(false),
        api.listCashflows(false),
        api.getCashflowForecastDefaults().catch(() => ({ asset_ids: null })),
      ]);
      setSummary(dashboardData);
      setAssets(assetList);
      setDebts(debtList);
      setCashflows(cashflowList);
      setDefaultAssetIds(forecastDefaults.asset_ids);
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to load dashboard data.");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadForecast = useCallback(
    async (horizon: 30 | 60 | 90, accountId: number | null) => {
      setForecastLoading(true);
      try {
        const data = await api.getCashflowForecast(horizon, accountId);
        setForecast(data);
      } catch (err) {
        setErrorMsg(err instanceof ApiError ? err.message : "Failed to load cashflow forecast.");
      } finally {
        setForecastLoading(false);
      }
    },
    []
  );

  useEffect(() => {
    void loadCoreData();
  }, [loadCoreData]);

  useEffect(() => {
    void loadForecast(days, selectedAccountId);
  }, [days, selectedAccountId, loadForecast]);

  const assetTotals = useMemo(() => computeAssetTotals(assets), [assets]);
  const liquidAccounts = useMemo(
    () => assets.filter((a) => a.account_type === "checking" || a.account_type === "savings"),
    [assets]
  );
  const propertyAccounts = useMemo(
    () => assets.filter((a) => a.account_type === "property"),
    [assets]
  );
  const assetsById = useMemo(() => new Map(assets.map((a) => [a.id, a])), [assets]);
  const debtsById = useMemo(() => new Map(debts.map((d) => [d.id, d])), [debts]);
  const defaultPaymentSourceAssetId = useMemo(() => {
    if (!paymentModalDebt) return null;
    const matched = cashflows.find(
      (cf) =>
        cf.is_active &&
        cf.linked_debt_id === paymentModalDebt.id &&
        (cf.flow_type === "debit" || cf.flow_type === "transfer")
    );
    return matched?.asset_account_id ?? null;
  }, [paymentModalDebt, cashflows]);

  const upcomingItems = useMemo(() => {
    const serverItems = summary?.upcoming_obligations;
    if (
      Array.isArray(serverItems) &&
      serverItems.length > 0 &&
      serverItems.every(
        (item) =>
          typeof item.due_date === "string" &&
          (item.source === "scheduled_cashflow" || item.source === "debt_due_date")
      )
    ) {
      return serverItems;
    }
    return buildUpcomingObligations(cashflows, debts, 14);
  }, [summary, cashflows, debts]);

  const liquidCash = summary?.liquid_assets ?? summary?.liquid_cash ?? assetTotals.liquidCash;
  const investments = summary?.investment_assets ?? summary?.investments ?? assetTotals.investments;
  const propertyTotal = summary?.property_total ?? assetTotals.property;
  const mortgageDebt =
    summary?.mortgage_debt ??
    debts
      .filter((d) => d.is_active && d.category === "mortgage")
      .reduce((s, d) => s + d.balance, 0);
  const homeEquity = summary?.home_equity ?? propertyTotal - mortgageDebt;
  const totalAssets = summary?.total_assets ?? liquidCash + investments + propertyTotal;
  const totalDebt = summary?.total_debt ?? debts.reduce((s, d) => s + d.balance, 0);
  const netWorth = summary?.net_worth ?? totalAssets - totalDebt;

  async function handleRefreshAll() {
    setStatusMsg(null);
    await Promise.all([loadCoreData(), loadForecast(days, selectedAccountId)]);
  }

  function handleOpenPostCashflowModal(item: UpcomingObligationItem) {
    if (!canWrite || item.scheduled_cashflow_id == null) return;
    setErrorMsg(null);
    setStatusMsg(null);
    const matched = cashflows.find((cf) => cf.id === item.scheduled_cashflow_id);
    if (matched) {
      setPostModalCashflow(matched);
      return;
    }
    const fallbackAssetId = item.asset_account_id ?? assets[0]?.id;
    if (fallbackAssetId == null) {
      setErrorMsg("Unable to locate source account for this scheduled cashflow.");
      return;
    }
    setPostModalCashflow({
      id: item.scheduled_cashflow_id,
      title: item.title,
      flow_type: item.flow_type,
      amount: item.amount,
      next_date: item.due_date,
      asset_account_id: fallbackAssetId,
      to_asset_account_id: item.to_asset_account_id ?? null,
      linked_debt_id: item.linked_debt_id ?? null,
    });
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col justify-between gap-3 sm:flex-row sm:items-center">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
            Executive Dashboard
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Real-time snapshot of your net worth, liquid cash, investments, property value, debt,
            and 90-day cashflow runway.
          </p>
        </div>

        <button
          type="button"
          onClick={() => void handleRefreshAll()}
          disabled={loading}
          className="inline-flex items-center gap-2 self-start rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 shadow-xs transition hover:bg-slate-50 disabled:opacity-60 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
        >
          <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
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

      {/* 5 Primary KPI Cards */}
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5" aria-label="Financial KPIs">
        {/* Net Worth */}
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Net Worth
            </span>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
              <Scale className="h-4 w-4" />
            </div>
          </div>
          <p
            className={`mt-3 text-2xl font-bold tracking-tight tabular-nums ${
              netWorth >= 0
                ? "text-slate-900 dark:text-white"
                : "text-rose-600 dark:text-rose-400"
            }`}
          >
            {loading ? "—" : formatCurrency(netWorth)}
          </p>
          <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">
            Assets ({formatCurrency(totalAssets)}) − Debt ({formatCurrency(totalDebt)})
          </p>
        </div>

        {/* Liquid Cash */}
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Liquid Cash
            </span>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 text-sky-600 dark:text-sky-400">
              <Landmark className="h-4 w-4" />
            </div>
          </div>
          <p className="mt-3 text-2xl font-bold tracking-tight text-slate-900 tabular-nums dark:text-white">
            {loading ? "—" : formatCurrency(liquidCash)}
          </p>
          <button
            type="button"
            onClick={() => onNavigate("banking")}
            className="mt-1.5 inline-flex items-center gap-1 text-xs font-medium text-sky-600 hover:underline dark:text-sky-400"
          >
            Checking &amp; Savings ({liquidAccounts.length})
            <ArrowRight className="h-3 w-3" />
          </button>
        </div>

        {/* Investments */}
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Investments
            </span>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-500/15 text-indigo-600 dark:text-indigo-400">
              <LineChart className="h-4 w-4" />
            </div>
          </div>
          <p className="mt-3 text-2xl font-bold tracking-tight text-slate-900 tabular-nums dark:text-white">
            {loading ? "—" : formatCurrency(investments)}
          </p>
          <p className="mt-1.5 text-xs text-slate-500 dark:text-slate-400">
            401(k), IRA, Roth IRA &amp; Brokerage
          </p>
        </div>

        {/* Property Value */}
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Property Value
            </span>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-500/15 text-amber-600 dark:text-amber-400">
              <Home className="h-4 w-4" />
            </div>
          </div>
          <p className="mt-3 text-2xl font-bold tracking-tight text-slate-900 tabular-nums dark:text-white">
            {loading ? "—" : formatCurrency(propertyTotal)}
          </p>
          <div className="mt-1.5 flex flex-wrap items-center justify-between gap-1 text-xs text-slate-500 dark:text-slate-400">
            {propertyTotal > 0 || mortgageDebt > 0 ? (
              <span>
                Equity{" "}
                <span
                  className={`font-medium ${
                    homeEquity >= 0
                      ? "text-emerald-600 dark:text-emerald-400"
                      : "text-rose-600 dark:text-rose-400"
                  }`}
                >
                  {formatCurrency(homeEquity)}
                </span>
              </span>
            ) : canWrite ? (
              <button
                type="button"
                onClick={() => onNavigate("banking")}
                className="inline-flex items-center gap-1 font-medium text-amber-600 hover:underline dark:text-amber-400"
              >
                Add Home / Property ({propertyAccounts.length})
                <ArrowRight className="h-3 w-3" />
              </button>
            ) : (
              <span>No property accounts tracked ({propertyAccounts.length})</span>
            )}
          </div>
        </div>

        {/* Total Debt */}
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Total Debt
            </span>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-rose-500/15 text-rose-600 dark:text-rose-400">
              <CreditCard className="h-4 w-4" />
            </div>
          </div>
          <p className="mt-3 text-2xl font-bold tracking-tight text-rose-600 tabular-nums dark:text-rose-400">
            {loading ? "—" : formatCurrency(totalDebt)}
          </p>
          <div className="mt-1.5 flex flex-wrap items-center justify-between gap-1 text-xs text-slate-500 dark:text-slate-400">
            <span>
              Avg APR {formatPercent(summary?.weighted_avg_apr ?? 0, 2)} • Min{" "}
              {formatCurrency(summary?.total_min_monthly_debt_payment ?? 0)}/mo
            </span>
            {summary?.estimated_debt_free_date && (
              <span className="font-medium text-emerald-600 dark:text-emerald-400">
                Free {formatMonthYear(summary.estimated_debt_free_date)}
              </span>
            )}
          </div>
          {(summary?.estimated_monthly_debt_charges ?? 0) > 0 && (
            <p className="mt-1 text-[11px] font-medium text-violet-600 dark:text-violet-400">
              Est. spend {formatCurrency(summary?.estimated_monthly_debt_charges ?? 0)}/mo (
              {formatCurrency((summary?.estimated_monthly_debt_charges ?? 0) * 12)}/yr)
            </p>
          )}
        </div>
      </section>

      {/* Main Analytics Grid: Cashflow Projection Chart + Upcoming 14-Day Obligations */}
      <div className="grid gap-6 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <CashflowChart
            forecast={forecast}
            loading={forecastLoading}
            days={days}
            onDaysChange={setDays}
            liquidAccounts={liquidAccounts}
            allAccounts={assets}
            defaultAssetIds={defaultAssetIds}
            selectedAccountId={selectedAccountId}
            onSelectAccount={setSelectedAccountId}
            onOpenSettings={() => onNavigate("settings")}
          />
        </div>

        <UpcomingObligations
          items={upcomingItems}
          assetsById={assetsById}
          debtsById={debtsById}
          onPostCashflow={handleOpenPostCashflowModal}
          onLogDebtPayment={(debt) => { if (canWrite) setPaymentModalDebt(debt); }}
        />
      </div>

      {canWrite && postModalCashflow && (
        <PostTransactionModal
          cashflow={postModalCashflow}
          assets={assets}
          debts={debts}
          onClose={() => setPostModalCashflow(null)}
          onSuccess={(result) => {
            const entry = result.ledger_entry;
            setPostModalCashflow(null);
            const prefix =
              entry.flow_type === "transfer" ? "⇄ " : entry.flow_type === "deposit" ? "+" : "-";
            setStatusMsg(
              `Posted "${entry.title}" (${prefix}${formatCurrency(entry.amount)}) to your ledger.`
            );
            void Promise.all([loadCoreData(), loadForecast(days, selectedAccountId)]);
          }}
        />
      )}

      {canWrite && paymentModalDebt && (
        <LogPaymentModal
          debt={paymentModalDebt}
          assets={assets}
          defaultSourceAssetId={defaultPaymentSourceAssetId}
          onClose={() => setPaymentModalDebt(null)}
          onSuccess={(payment) => {
            const debtName = formatAccountLabel(paymentModalDebt);
            const sourceAsset =
              payment.source_asset_id != null ? assetsById.get(payment.source_asset_id) : undefined;
            setPaymentModalDebt(null);
            setStatusMsg(
              `Logged ${formatCurrency(payment.amount)} payment for ${debtName}${
                sourceAsset ? ` from ${formatAccountLabel(sourceAsset)}` : ""
              }.`
            );
            void Promise.all([loadCoreData(), loadForecast(days, selectedAccountId)]);
          }}
        />
      )}
    </div>
  );
}
