import {
  ArrowDownLeft,
  ArrowLeftRight,
  ArrowRight,
  ArrowUpRight,
  CalendarClock,
  CreditCard,
  Play,
} from "lucide-react";
import { useCanWrite } from "../contexts/AuthRoleContext";
import type {
  AssetAccountResponse,
  DebtAccountResponse,
  UpcomingObligationItem,
} from "../types/api";
import {
  daysUntilDate,
  formatAccountLabel,
  formatCurrency,
  formatShortDate,
} from "../utils/format";

interface UpcomingObligationsProps {
  items: UpcomingObligationItem[];
  assetsById: Map<number, AssetAccountResponse>;
  debtsById: Map<number, DebtAccountResponse>;
  onPostCashflow: (item: UpcomingObligationItem) => void;
  onLogDebtPayment: (debt: DebtAccountResponse) => void;
}

export function UpcomingObligations({
  items,
  assetsById,
  debtsById,
  onPostCashflow,
  onLogDebtPayment,
}: UpcomingObligationsProps) {
  const canWrite = useCanWrite();
  return (
    <section className="flex flex-col rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
      <div className="mb-4 flex items-center justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <CalendarClock className="h-5 w-5 text-emerald-500" />
            <h2 className="text-base font-semibold text-slate-900 dark:text-white">
              Upcoming 14-Day Obligations
            </h2>
          </div>
          <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
            Scheduled transfers, deposits, expenses, and unlinked debt due dates
          </p>
        </div>
        <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
          {items.length}
        </span>
      </div>

      {items.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center rounded-xl border border-dashed border-slate-300 p-6 text-center dark:border-slate-700">
          <p className="text-sm font-medium text-slate-700 dark:text-slate-300">
            All clear for the next 14 days
          </p>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            No scheduled cashflows or unlinked debt payments due soon.
          </p>
        </div>
      ) : (
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {items.map((item) => {
            const daysDiff = daysUntilDate(item.due_date);
            const isOverdue = daysDiff < 0;
            const isToday = daysDiff === 0;
            const account =
              item.asset_account_id != null ? assetsById.get(item.asset_account_id) : undefined;
            const toAccount =
              item.to_asset_account_id != null
                ? assetsById.get(item.to_asset_account_id)
                : undefined;
            const debt =
              item.debt_account_id != null
                ? debtsById.get(item.debt_account_id)
                : item.linked_debt_id != null
                  ? debtsById.get(item.linked_debt_id)
                  : undefined;

            const isDeposit = item.flow_type === "deposit";
            const isTransfer = item.flow_type === "transfer";

            return (
              <li key={item.id} className="flex items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
                <div className="flex min-w-0 items-start gap-3">
                  <div
                    className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${
                      item.source === "debt_due_date"
                        ? "bg-amber-500/15 text-amber-600 dark:text-amber-400"
                        : isTransfer
                          ? "bg-sky-500/15 text-sky-600 dark:text-sky-400"
                          : isDeposit
                            ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                            : "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                    }`}
                  >
                    {item.source === "debt_due_date" ? (
                      <CreditCard className="h-4 w-4" />
                    ) : isTransfer ? (
                      <ArrowLeftRight className="h-4 w-4" />
                    ) : isDeposit ? (
                      <ArrowDownLeft className="h-4 w-4" />
                    ) : (
                      <ArrowUpRight className="h-4 w-4" />
                    )}
                  </div>

                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-slate-900 dark:text-white">
                      {item.title}
                    </p>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
                      <span
                        className={`font-medium ${
                          isOverdue
                            ? "text-rose-600 dark:text-rose-400"
                            : isToday
                              ? "text-amber-600 dark:text-amber-400"
                              : ""
                        }`}
                      >
                        {formatShortDate(item.due_date)}
                        {isOverdue
                          ? ` (${Math.abs(daysDiff)}d overdue)`
                          : isToday
                            ? " (Today)"
                            : ` (in ${daysDiff}d)`}
                      </span>
                      {isTransfer && account && (toAccount || debt) ? (
                        <span className="inline-flex items-center gap-1 rounded bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-sky-700 dark:text-sky-300">
                          <span className="truncate">{formatAccountLabel(account)}</span>
                          <ArrowRight className="h-2.5 w-2.5 shrink-0" />
                          <span className="truncate">
                            {toAccount
                              ? formatAccountLabel(toAccount)
                              : debt
                                ? formatAccountLabel(debt)
                                : ""}
                          </span>
                        </span>
                      ) : (
                        <>
                          {account && (
                            <>
                              <span>•</span>
                              <span className="truncate">{formatAccountLabel(account)}</span>
                            </>
                          )}
                          {item.source === "debt_due_date" && (
                            <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-amber-700 dark:text-amber-300">
                              Unlinked Debt
                            </span>
                          )}
                          {item.source === "scheduled_cashflow" && debt && (
                            <span className="rounded bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-sky-700 dark:text-sky-300">
                              Linked: {formatAccountLabel(debt)}
                            </span>
                          )}
                        </>
                      )}
                    </div>
                  </div>
                </div>

                <div className="flex shrink-0 items-center gap-2.5">
                  <span
                    className={`text-sm font-semibold tabular-nums ${
                      isTransfer
                        ? "text-sky-600 dark:text-sky-400"
                        : isDeposit
                          ? "text-emerald-600 dark:text-emerald-400"
                          : "text-slate-900 dark:text-white"
                    }`}
                  >
                    {isTransfer ? "⇄ " : isDeposit ? "+" : "-"}
                    {formatCurrency(item.amount)}
                  </span>

                  {canWrite &&
                    (item.source === "scheduled_cashflow" && item.scheduled_cashflow_id != null ? (
                      <button
                        type="button"
                        onClick={() => onPostCashflow(item)}
                        className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1.5 text-xs font-semibold text-emerald-700 transition hover:bg-emerald-500/20 dark:text-emerald-300"
                      >
                        <Play className="h-3 w-3" />
                        Post Now
                      </button>
                    ) : debt ? (
                      <button
                        type="button"
                        onClick={() => onLogDebtPayment(debt)}
                        className="inline-flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-xs font-semibold text-amber-700 transition hover:bg-amber-500/20 dark:text-amber-300"
                      >
                        Log Pay
                      </button>
                    ) : null)}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
