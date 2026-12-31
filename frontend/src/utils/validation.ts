export const MAX_MONETARY_AMOUNT = 999_999_999.99;
export const MAX_APR = 999.999;
export const MAX_TITLE_LENGTH = 150;
export const MAX_NOTE_LENGTH = 1000;

export const ISO_DATE_REGEX = /^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/;
export const YEAR_MONTH_REGEX = /^\d{4}-(0[1-9]|1[0-2])$/;

export function isValidIsoDate(value: string): boolean {
  if (!ISO_DATE_REGEX.test(value)) {
    return false;
  }
  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day
  );
}

export function isValidYearMonth(value: string): boolean {
  return YEAR_MONTH_REGEX.test(value);
}

export function roundMoney(value: number): number {
  const rounded = Number(value.toFixed(2));
  return rounded === 0 ? 0 : rounded;
}

export function toCents(value: number): number {
  return Math.round(roundMoney(value) * 100);
}

export function isAbortError(err: unknown): boolean {
  return (err instanceof DOMException || err instanceof Error) && err.name === "AbortError";
}
