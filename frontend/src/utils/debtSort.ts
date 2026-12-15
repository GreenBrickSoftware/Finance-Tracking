import type { DebtAccountResponse } from "../types/api";
import { DEBT_CATEGORY_LABELS } from "./format";

export type DebtSortKey =
  | "account"
  | "category"
  | "balance"
  | "apr"
  | "min_payment"
  | "due_day"
  | "last_transaction_date";

export type SortDirection = "asc" | "desc";

export interface DebtSortState {
  key: DebtSortKey;
  direction: SortDirection;
}

export const DEBT_TABLE_SORT_STORAGE_KEY = "dct-debts-table-sort";

export const DEFAULT_DEBT_TABLE_SORT: DebtSortState = {
  key: "balance",
  direction: "desc",
};

export const DEBT_SORT_DEFAULT_DIRECTIONS: Record<DebtSortKey, SortDirection> = {
  account: "asc",
  category: "asc",
  balance: "desc",
  apr: "desc",
  min_payment: "desc",
  due_day: "asc",
  last_transaction_date: "desc",
};

const VALID_DEBT_SORT_KEYS = new Set<string>(Object.keys(DEBT_SORT_DEFAULT_DIRECTIONS));

export function isValidDebtSortKey(value: unknown): value is DebtSortKey {
  return typeof value === "string" && VALID_DEBT_SORT_KEYS.has(value);
}

export function isValidSortDirection(value: unknown): value is SortDirection {
  return value === "asc" || value === "desc";
}

export function parseStoredDebtSort(raw: string | null): DebtSortState {
  if (!raw) {
    return DEFAULT_DEBT_TABLE_SORT;
  }
  try {
    const parsed: unknown = JSON.parse(raw);
    if (
      parsed &&
      typeof parsed === "object" &&
      "key" in parsed &&
      "direction" in parsed &&
      isValidDebtSortKey((parsed as { key: unknown }).key) &&
      isValidSortDirection((parsed as { direction: unknown }).direction)
    ) {
      return {
        key: (parsed as { key: DebtSortKey }).key,
        direction: (parsed as { direction: SortDirection }).direction,
      };
    }
  } catch {
    // Fall back to default sort when stored value is invalid JSON.
  }
  return DEFAULT_DEBT_TABLE_SORT;
}

export function getNextDebtSort(
  current: DebtSortState,
  clickedKey: DebtSortKey
): DebtSortState {
  if (current.key === clickedKey) {
    return {
      key: clickedKey,
      direction: current.direction === "asc" ? "desc" : "asc",
    };
  }
  return {
    key: clickedKey,
    direction: DEBT_SORT_DEFAULT_DIRECTIONS[clickedKey],
  };
}

function compareText(
  a: string | null | undefined,
  b: string | null | undefined,
  direction: SortDirection
): number {
  const normA = a?.trim() ?? "";
  const normB = b?.trim() ?? "";
  const emptyA = normA.length === 0;
  const emptyB = normB.length === 0;
  if (emptyA && emptyB) return 0;
  if (emptyA) return 1;
  if (emptyB) return -1;

  const cmp = normA.localeCompare(normB, undefined, {
    sensitivity: "base",
    numeric: true,
  });
  return direction === "asc" ? cmp : -cmp;
}

function compareNumber(
  a: number | null | undefined,
  b: number | null | undefined,
  direction: SortDirection
): number {
  const validA = typeof a === "number" && Number.isFinite(a);
  const validB = typeof b === "number" && Number.isFinite(b);
  if (!validA && !validB) return 0;
  if (!validA) return 1;
  if (!validB) return -1;

  if (a === b) return 0;
  const diff = a - b;
  return direction === "asc" ? diff : -diff;
}

function parseIsoDateTimestamp(value: string | null | undefined): number | null {
  const trimmed = value?.trim() ?? "";
  if (!trimmed) return null;
  const datePart = trimmed.slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(datePart)) return null;
  const [y, m, d] = datePart.split("-").map(Number);
  const ts = Date.UTC(y, m - 1, d);
  const check = new Date(ts);
  if (
    check.getUTCFullYear() !== y ||
    check.getUTCMonth() !== m - 1 ||
    check.getUTCDate() !== d
  ) {
    return null;
  }
  return ts;
}

function compareIsoDate(
  a: string | null | undefined,
  b: string | null | undefined,
  direction: SortDirection
): number {
  const tsA = parseIsoDateTimestamp(a);
  const tsB = parseIsoDateTimestamp(b);
  if (tsA === null && tsB === null) return 0;
  if (tsA === null) return 1;
  if (tsB === null) return -1;

  if (tsA === tsB) return 0;
  const diff = tsA - tsB;
  return direction === "asc" ? diff : -diff;
}

function compareDebtTieBreaker(a: DebtAccountResponse, b: DebtAccountResponse): number {
  const nameCmp = compareText(a.name, b.name, "asc");
  if (nameCmp !== 0) return nameCmp;

  const last4Cmp = compareText(a.account_last4, b.account_last4, "asc");
  if (last4Cmp !== 0) return last4Cmp;

  return compareNumber(a.id, b.id, "asc");
}

function compareDebtByKey(
  a: DebtAccountResponse,
  b: DebtAccountResponse,
  key: DebtSortKey,
  direction: SortDirection
): number {
  switch (key) {
    case "account":
      return compareText(a.name, b.name, direction);
    case "category":
      return compareText(
        DEBT_CATEGORY_LABELS[a.category] ?? a.category,
        DEBT_CATEGORY_LABELS[b.category] ?? b.category,
        direction
      );
    case "balance":
      return compareNumber(a.balance, b.balance, direction);
    case "apr":
      return compareNumber(a.apr, b.apr, direction);
    case "min_payment":
      return compareNumber(a.min_payment, b.min_payment, direction);
    case "due_day":
      return compareNumber(a.due_day, b.due_day, direction);
    case "last_transaction_date":
      return compareIsoDate(a.last_transaction_date, b.last_transaction_date, direction);
  }
}

export function sortDebts(
  debts: readonly DebtAccountResponse[],
  sort: DebtSortState
): DebtAccountResponse[] {
  return [...debts].sort((a, b) => {
    const primary = compareDebtByKey(a, b, sort.key, sort.direction);
    if (primary !== 0) return primary;
    return compareDebtTieBreaker(a, b);
  });
}
