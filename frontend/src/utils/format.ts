import type {
  AssetAccountResponse,
  AssetAccountType,
  AssetSubtype,
  CashflowFrequency,
  CashflowType,
  DebtAccountResponse,
  DebtCategory,
  DebtEntryType,
  ScheduledCashflowResponse,
  UpcomingObligationItem,
} from "../types/api";

const currencyFormatter = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const compactCurrencyFormatter = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  notation: "compact",
  maximumFractionDigits: 1,
});

export function formatCurrency(value: number): string {
  const safe = Number.isFinite(value) ? value : 0;
  return currencyFormatter.format(safe);
}

export function formatCompactCurrency(value: number): string {
  const safe = Number.isFinite(value) ? value : 0;
  return compactCurrencyFormatter.format(safe);
}

export function formatPercent(value: number, decimals = 2): string {
  const safe = Number.isFinite(value) ? value : 0;
  return `${safe.toFixed(decimals)}%`;
}

export const ACCOUNT_LAST4_REGEX = /^[0-9]{4}$/;

export function formatAccountLast4(last4: string | null | undefined): string | null {
  const cleaned = last4?.trim();
  return cleaned ? `•••• ${cleaned}` : null;
}

export function formatAccountLabel(account: {
  name: string;
  account_last4?: string | null;
}): string {
  const last4 = formatAccountLast4(account.account_last4);
  return last4 ? `${account.name} ${last4}` : account.name;
}

export function toIsoDate(date: Date = new Date()): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function parseIsoDate(iso: string): Date {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = parseIsoDate(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = parseIsoDate(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
  });
}

export function formatMonthYear(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = parseIsoDate(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString("en-US", {
    month: "short",
    year: "numeric",
  });
}

const ISO_TZ_SUFFIX_REGEX = /(?:[Zz]|[+-]\d{2}:?\d{2})$/;

function parseIsoDateTime(iso: string): Date {
  const trimmed = iso.trim();
  const normalized =
    trimmed.includes("T") && !ISO_TZ_SUFFIX_REGEX.test(trimmed)
      ? `${trimmed}Z`
      : trimmed;
  return new Date(normalized);
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = parseIsoDateTime(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = parseIsoDateTime(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  const diffMs = Date.now() - parsed.getTime();
  const diffSec = Math.round(diffMs / 1000);
  if (diffSec < 60) return "just now";
  const diffMin = Math.round(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.round(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.round(diffHr / 24);
  if (diffDay < 7) return `${diffDay}d ago`;
  return formatDate(iso);
}

export function daysUntilDate(iso: string, fromDate: Date = new Date()): number {
  const start = new Date(fromDate.getFullYear(), fromDate.getMonth(), fromDate.getDate());
  const target = parseIsoDate(iso);
  return Math.round((target.getTime() - start.getTime()) / (1000 * 60 * 60 * 24));
}

export function getNextDueDateForDay(dueDay: number, fromDate: Date = new Date()): string {
  const today = new Date(fromDate.getFullYear(), fromDate.getMonth(), fromDate.getDate());
  const daysInCurrentMonth = new Date(today.getFullYear(), today.getMonth() + 1, 0).getDate();
  const clampedCurrent = Math.min(dueDay, daysInCurrentMonth);
  let candidate = new Date(today.getFullYear(), today.getMonth(), clampedCurrent);
  if (candidate < today) {
    const nextMonthYear = today.getMonth() === 11 ? today.getFullYear() + 1 : today.getFullYear();
    const nextMonth = (today.getMonth() + 1) % 12;
    const daysInNextMonth = new Date(nextMonthYear, nextMonth + 1, 0).getDate();
    candidate = new Date(nextMonthYear, nextMonth, Math.min(dueDay, daysInNextMonth));
  }
  return toIsoDate(candidate);
}

export function getDefaultNextPaymentDate(
  dueDay: number | null | undefined,
  fromDate: Date = new Date()
): string {
  if (typeof dueDay === "number" && Number.isInteger(dueDay) && dueDay >= 1 && dueDay <= 31) {
    return getNextDueDateForDay(dueDay, fromDate);
  }
  return toIsoDate(fromDate);
}

export const DEBT_CATEGORY_LABELS: Record<DebtCategory, string> = {
  credit_card: "Credit Card",
  personal_loan: "Personal Loan",
  auto_loan: "Auto Loan",
  student_loan: "Student Loan",
  line_of_credit: "Line of Credit",
  mortgage: "Mortgage",
};

export const DEBT_CATEGORIES: DebtCategory[] = [
  "credit_card",
  "personal_loan",
  "auto_loan",
  "student_loan",
  "line_of_credit",
  "mortgage",
];

export const DEBT_ENTRY_TYPE_LABELS: Record<DebtEntryType, string> = {
  payment: "Payment",
  charge: "New Spend",
  interest_charge: "Interest Charge",
  fee: "Fee",
  adjustment: "Adjustment",
};

export const DEBT_ENTRY_TYPES: DebtEntryType[] = [
  "payment",
  "charge",
  "interest_charge",
  "fee",
  "adjustment",
];

export function estimateMonthlyInterest(balance: number, apr: number): number {
  if (!Number.isFinite(balance) || !Number.isFinite(apr) || balance <= 0 || apr <= 0) {
    return 0;
  }
  return Math.round(((balance * (apr / 100)) / 12) * 100) / 100;
}

export function estimatePrincipalInterestSplit(
  balance: number,
  apr: number,
  totalAmount: number,
  escrowAmount = 0
): { principal: number; interest: number } {
  const safeTotal = Number.isFinite(totalAmount) && totalAmount > 0 ? totalAmount : 0;
  const safeEscrow = Number.isFinite(escrowAmount) && escrowAmount > 0 ? escrowAmount : 0;
  const availableForPI = Math.max(0, Math.round((safeTotal - safeEscrow) * 100) / 100);
  const rawInterest = estimateMonthlyInterest(balance, apr);
  const interest = Math.min(availableForPI, rawInterest);
  const principal = Math.max(0, Math.round((availableForPI - interest) * 100) / 100);
  return { principal, interest };
}

export const ASSET_TYPE_LABELS: Record<AssetAccountType, string> = {
  checking: "Checking",
  savings: "Savings",
  investment: "Investment",
  annuity: "Annuity",
  property: "Property",
};

export const ASSET_SUBTYPE_LABELS: Record<AssetSubtype, string> = {
  "401k": "401(k)",
  ira: "Traditional IRA",
  roth_ira: "Roth IRA",
  brokerage: "Brokerage",
  primary_home: "Primary Home",
  rental_property: "Rental Property",
  real_estate: "Real Estate",
};

export const INVESTMENT_SUBTYPES: AssetSubtype[] = ["401k", "ira", "roth_ira", "brokerage"];
export const PROPERTY_SUBTYPES: AssetSubtype[] = ["primary_home", "rental_property", "real_estate"];
export const ASSET_SUBTYPES: AssetSubtype[] = [...INVESTMENT_SUBTYPES, ...PROPERTY_SUBTYPES];

export const CASHFLOW_FREQUENCY_LABELS: Record<CashflowFrequency, string> = {
  one_time: "One-Time",
  weekly: "Weekly",
  bi_weekly: "Bi-Weekly",
  semi_monthly: "Semi-Monthly",
  monthly: "Monthly",
  quarterly: "Quarterly",
  annually: "Annually",
};

export const CASHFLOW_FREQUENCIES: CashflowFrequency[] = [
  "one_time",
  "weekly",
  "bi_weekly",
  "semi_monthly",
  "monthly",
  "quarterly",
  "annually",
];

export const CASHFLOW_TYPE_LABELS: Record<CashflowType, string> = {
  deposit: "Deposit",
  debit: "Expense",
  transfer: "Transfer",
};

export function ordinalDay(day: number): string {
  const mod100 = day % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${day}th`;
  switch (day % 10) {
    case 1:
      return `${day}st`;
    case 2:
      return `${day}nd`;
    case 3:
      return `${day}rd`;
    default:
      return `${day}th`;
  }
}

export function buildUpcomingObligations(
  cashflows: ScheduledCashflowResponse[],
  debts: DebtAccountResponse[],
  horizonDays = 14
): UpcomingObligationItem[] {
  const today = new Date();
  const items: UpcomingObligationItem[] = [];
  const linkedDebtIds = new Set<number>();

  for (const cf of cashflows) {
    if (!cf.is_active) continue;
    if (cf.linked_debt_id != null) {
      linkedDebtIds.add(cf.linked_debt_id);
    }
    const diff = daysUntilDate(cf.next_date, today);
    if (diff <= horizonDays) {
      items.push({
        id: `cf-${cf.id}`,
        source: "scheduled_cashflow",
        title: cf.title,
        due_date: cf.next_date,
        amount: cf.amount,
        flow_type: cf.flow_type,
        scheduled_cashflow_id: cf.id,
        asset_account_id: cf.asset_account_id,
        to_asset_account_id: cf.to_asset_account_id,
        linked_debt_id: cf.linked_debt_id,
      });
    }
  }

  for (const debt of debts) {
    if (!debt.is_active || debt.balance <= 0 || linkedDebtIds.has(debt.id)) continue;
    const dueDate = getNextDueDateForDay(debt.due_day, today);
    const diff = daysUntilDate(dueDate, today);
    if (diff >= 0 && diff <= horizonDays) {
      items.push({
        id: `debt-${debt.id}`,
        source: "debt_due_date",
        title: `${formatAccountLabel(debt)} (Min Payment)`,
        due_date: dueDate,
        amount: Math.min(debt.min_payment, debt.balance),
        flow_type: "debit",
        debt_account_id: debt.id,
      });
    }
  }

  return items.sort((a, b) => a.due_date.localeCompare(b.due_date));
}

export function computeAssetTotals(assets: AssetAccountResponse[]) {
  let checking = 0;
  let savings = 0;
  let investments = 0;
  let property = 0;
  for (const acc of assets) {
    if (acc.account_type === "checking") checking += acc.balance;
    else if (acc.account_type === "savings") savings += acc.balance;
    else if (acc.account_type === "investment" || acc.account_type === "annuity") investments += acc.balance;
    else if (acc.account_type === "property") property += acc.balance;
  }
  const liquidCash = checking + savings;
  return {
    checking,
    savings,
    liquidCash,
    investments,
    property,
    totalAssets: liquidCash + investments + property,
  };
}
