import type { BankTransactionType } from "../types/api";
import { MAX_MONETARY_AMOUNT, MAX_TITLE_LENGTH, isValidIsoDate, roundMoney } from "./validation";

export const MAX_CSV_FILE_BYTES = 2 * 1024 * 1024; // 2 MB
export const MAX_CSV_IMPORT_ROWS = 500;

export type CsvAmountMode = "single" | "split";

export interface CsvColumnMapping {
  dateCol: number | null;
  descriptionCol: number | null;
  amountMode: CsvAmountMode;
  amountCol: number | null;
  debitCol: number | null;
  creditCol: number | null;
  typeCol: number | null;
}

export interface ParsedCsvResult {
  rows: string[][];
  error: string | null;
}

export interface ParsedCsvTransactionRow {
  rowIndex: number; // 0-based index into data rows
  lineNumber: number; // 1-based CSV row number (header is line 1)
  rawDate: string;
  rawDescription: string;
  rawAmount: string;
  rawType: string;
  posted_date: string | null;
  title: string;
  transaction_type: BankTransactionType | null;
  amount: number | null;
  valid: boolean;
  errors: string[];
}

/**
 * RFC-4180-safe CSV parser with UTF-8 BOM stripping, quoted fields,
 * escaped quotes (""), CRLF/LF/CR line endings, and blank line filtering.
 */
export function parseCsv(input: string): ParsedCsvResult {
  const text = input.charCodeAt(0) === 0xfeff ? input.slice(1) : input;
  const rows: string[][] = [];
  let currentRow: string[] = [];
  let currentField = "";
  let inQuotes = false;

  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];

    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          currentField += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        currentField += ch;
      }
      continue;
    }

    if (ch === '"') {
      if (currentField.length === 0) {
        inQuotes = true;
      } else {
        currentField += ch;
      }
    } else if (ch === ",") {
      currentRow.push(currentField);
      currentField = "";
    } else if (ch === "\r" || ch === "\n") {
      if (ch === "\r" && text[i + 1] === "\n") {
        i += 1;
      }
      currentRow.push(currentField);
      rows.push(currentRow);
      currentRow = [];
      currentField = "";
    } else {
      currentField += ch;
    }
  }

  if (inQuotes) {
    return {
      rows: [],
      error: "Malformed CSV: found an unclosed quoted field.",
    };
  }

  if (currentField.length > 0 || currentRow.length > 0) {
    currentRow.push(currentField);
    rows.push(currentRow);
  }

  const nonEmptyRows = rows.filter((row) => row.some((cell) => cell.trim() !== ""));
  return { rows: nonEmptyRows, error: null };
}

function normalizeHeader(header: string): string {
  return header
    .trim()
    .toLowerCase()
    .replace(/[\s_-]+/g, " ");
}

function findColumnIndex(
  normalizedHeaders: string[],
  exactMatches: string[],
  containsMatches: string[],
  excludedIndices: Set<number>,
  excludeSubstrings: string[] = []
): number | null {
  for (const exact of exactMatches) {
    const idx = normalizedHeaders.findIndex(
      (h, i) => !excludedIndices.has(i) && h === exact
    );
    if (idx !== -1) return idx;
  }

  for (const sub of containsMatches) {
    const idx = normalizedHeaders.findIndex(
      (h, i) =>
        !excludedIndices.has(i) &&
        h.includes(sub) &&
        !excludeSubstrings.some((ex) => h.includes(ex))
    );
    if (idx !== -1) return idx;
  }

  return null;
}

export function autoDetectCsvColumns(headers: string[]): CsvColumnMapping {
  const normalized = headers.map(normalizeHeader);
  const used = new Set<number>();

  const dateCol = findColumnIndex(
    normalized,
    ["date", "posted", "posted date", "post date", "trans date", "transaction date", "posting date"],
    ["date", "posted"],
    used
  );
  if (dateCol !== null) used.add(dateCol);

  const descriptionCol = findColumnIndex(
    normalized,
    ["description", "memo", "name", "title", "merchant", "payee", "details", "transaction description"],
    ["description", "desc", "memo", "merchant", "payee", "title", "name"],
    used,
    ["account name"]
  );
  if (descriptionCol !== null) used.add(descriptionCol);

  const debitCol = findColumnIndex(
    normalized,
    ["debit", "debits", "withdrawal", "withdrawals", "outflow", "debit amount", "money out", "charge", "charges"],
    ["debit", "withdrawal", "outflow"],
    used,
    ["credit"]
  );
  if (debitCol !== null) used.add(debitCol);

  const creditCol = findColumnIndex(
    normalized,
    ["credit", "credits", "deposit", "deposits", "inflow", "credit amount", "money in"],
    ["credit", "deposit", "inflow"],
    used,
    ["debit"]
  );
  if (creditCol !== null) used.add(creditCol);

  const amountCol = findColumnIndex(
    normalized,
    ["amount", "amt", "transaction amount", "net amount", "value"],
    ["amount"],
    used,
    ["balance", "running"]
  );
  if (amountCol !== null) used.add(amountCol);

  const typeCol = findColumnIndex(
    normalized,
    ["type", "transaction type", "tx type", "dr/cr", "cr/dr", "debit/credit"],
    ["type"],
    used,
    ["account type"]
  );

  const amountMode: CsvAmountMode =
    amountCol !== null
      ? "single"
      : debitCol !== null || creditCol !== null
        ? "split"
        : "single";

  return {
    dateCol,
    descriptionCol,
    amountMode,
    amountCol,
    debitCol,
    creditCol,
    typeCol,
  };
}

/**
 * Normalize YYYY-MM-DD, MM/DD/YYYY, M/D/YYYY, MM-DD-YYYY, M/D/YY, MM/DD/YY
 * (including optional trailing timestamp) into canonical YYYY-MM-DD.
 */
export function normalizeCsvDate(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;

  // Strip trailing ISO time ("T...") or space-separated time (" 12:30:00")
  const dateToken = trimmed.split(/[T\s]/)[0]?.trim() ?? "";
  if (!dateToken) return null;

  // YYYY-MM-DD or YYYY/M/D
  const isoMatch = /^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$/.exec(dateToken);
  if (isoMatch) {
    const year = isoMatch[1];
    const month = isoMatch[2].padStart(2, "0");
    const day = isoMatch[3].padStart(2, "0");
    const candidate = `${year}-${month}-${day}`;
    return isValidIsoDate(candidate) ? candidate : null;
  }

  // MM/DD/YYYY or M/D/YYYY or MM-DD-YYYY
  const us4Match = /^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$/.exec(dateToken);
  if (us4Match) {
    const month = us4Match[1].padStart(2, "0");
    const day = us4Match[2].padStart(2, "0");
    const year = us4Match[3];
    const candidate = `${year}-${month}-${day}`;
    return isValidIsoDate(candidate) ? candidate : null;
  }

  // M/D/YY or MM/DD/YY or M-D-YY
  const us2Match = /^(\d{1,2})[/-](\d{1,2})[/-](\d{2})$/.exec(dateToken);
  if (us2Match) {
    const month = us2Match[1].padStart(2, "0");
    const day = us2Match[2].padStart(2, "0");
    const yy = Number.parseInt(us2Match[3], 10);
    const fullYear = yy <= 69 ? 2000 + yy : 1900 + yy;
    const candidate = `${fullYear}-${month}-${day}`;
    return isValidIsoDate(candidate) ? candidate : null;
  }

  return null;
}

/**
 * Parse monetary amount strings: strips $, commas, whitespace; supports
 * accounting parenthesized negatives like (42.50) or ($1,234.56) and
 * leading/trailing signs.
 */
export function parseCsvAmount(raw: string): { value: number | null; error: string | null } {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { value: null, error: null };
  }

  let working = trimmed.replace(/\u2212/g, "-");
  let isNegative = false;

  // Accounting parentheses: (42.50) or ($1,234.56)
  if (working.startsWith("(") && working.endsWith(")")) {
    isNegative = true;
    working = working.slice(1, -1).trim();
  }

  // Trailing minus sign: 42.50-
  if (working.endsWith("-")) {
    if (isNegative) {
      return { value: null, error: "Invalid amount format" };
    }
    isNegative = true;
    working = working.slice(0, -1).trim();
  }

  // Strip currency markers and spaces around sign/$
  // Handle both "-$42.50" and "$-42.50" and "+$42.50"
  working = working.replace(/^USD\s*/i, "").replace(/\s*USD$/i, "").trim();

  if (working.startsWith("-")) {
    if (isNegative) {
      return { value: null, error: "Invalid amount format" };
    }
    isNegative = true;
    working = working.slice(1).trim();
  } else if (working.startsWith("+")) {
    if (isNegative) {
      return { value: null, error: "Invalid amount format" };
    }
    working = working.slice(1).trim();
  }

  if (working.startsWith("$")) {
    working = working.slice(1).trim();
  }

  if (working.startsWith("-")) {
    if (isNegative) {
      return { value: null, error: "Invalid amount format" };
    }
    isNegative = true;
    working = working.slice(1).trim();
  } else if (working.startsWith("+")) {
    if (isNegative) {
      return { value: null, error: "Invalid amount format" };
    }
    working = working.slice(1).trim();
  }

  const withoutCommas = working.replace(/,/g, "");
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(withoutCommas)) {
    return { value: null, error: "Invalid amount" };
  }

  const parsed = Number.parseFloat(withoutCommas);
  if (!Number.isFinite(parsed)) {
    return { value: null, error: "Invalid amount" };
  }

  const rounded = roundMoney(isNegative ? -parsed : parsed);
  if (Math.abs(rounded) > MAX_MONETARY_AMOUNT) {
    return { value: null, error: "Amount exceeds $999,999,999.99" };
  }

  return { value: rounded, error: null };
}

const CREDIT_TYPE_TOKENS = new Set([
  "credit",
  "cr",
  "deposit",
  "dep",
  "inflow",
  "income",
  "refund",
  "direct deposit",
  "ach credit",
  "payment received",
  "interest",
  "+",
]);

const DEBIT_TYPE_TOKENS = new Set([
  "debit",
  "dr",
  "withdrawal",
  "wd",
  "outflow",
  "expense",
  "purchase",
  "charge",
  "fee",
  "check",
  "pos",
  "sale",
  "atm",
  "payment",
  "ach debit",
  "debit card",
  "-",
]);

function classifyTypeCell(rawType: string): BankTransactionType | null {
  const norm = rawType
    .trim()
    .toLowerCase()
    .replace(/[\s_-]+/g, " ");
  if (!norm) return null;
  if (CREDIT_TYPE_TOKENS.has(norm)) return "credit";
  if (DEBIT_TYPE_TOKENS.has(norm)) return "debit";
  if (norm.includes("credit") || norm.includes("deposit") || norm.includes("refund")) {
    return "credit";
  }
  if (norm.includes("debit") || norm.includes("withdraw") || norm.includes("charge") || norm.includes("fee")) {
    return "debit";
  }
  return null;
}

function getCell(row: string[], col: number | null): string {
  if (col === null || col < 0 || col >= row.length) return "";
  return row[col] ?? "";
}

export function parseCsvTransactionRows(
  dataRows: string[][],
  mapping: CsvColumnMapping
): ParsedCsvTransactionRow[] {
  return dataRows.map((row, rowIndex) => {
    const lineNumber = rowIndex + 2;
    const errors: string[] = [];

    const rawDate = getCell(row, mapping.dateCol).trim();
    const rawDescription = getCell(row, mapping.descriptionCol).trim();
    const rawType = getCell(row, mapping.typeCol).trim();

    const postedDate = normalizeCsvDate(rawDate);
    if (!rawDate) {
      errors.push("Missing date");
    } else if (!postedDate) {
      errors.push("Invalid date format");
    }

    const title = rawDescription;
    if (!title) {
      errors.push("Missing description");
    } else if (title.length > MAX_TITLE_LENGTH) {
      errors.push(`Description exceeds ${MAX_TITLE_LENGTH} chars`);
    }

    let rawAmount = "";
    let transactionType: BankTransactionType | null = null;
    let amount: number | null = null;

    if (mapping.amountMode === "single") {
      rawAmount = getCell(row, mapping.amountCol).trim();
      const parsed = parseCsvAmount(rawAmount);
      if (parsed.error) {
        errors.push(parsed.error);
      } else if (parsed.value === null || parsed.value === 0) {
        errors.push("Amount must be non-zero");
      } else {
        const absAmt = roundMoney(Math.abs(parsed.value));
        if (absAmt < 0.01) {
          errors.push("Amount must be at least $0.01");
        } else {
          amount = absAmt;
          const explicitType = classifyTypeCell(rawType);
          if (explicitType) {
            transactionType = explicitType;
          } else {
            transactionType = parsed.value < 0 ? "debit" : "credit";
          }
        }
      }
    } else {
      const debitRaw = getCell(row, mapping.debitCol).trim();
      const creditRaw = getCell(row, mapping.creditCol).trim();
      rawAmount = [debitRaw ? `Dr: ${debitRaw}` : "", creditRaw ? `Cr: ${creditRaw}` : ""]
        .filter(Boolean)
        .join(" / ");

      const debitParsed = parseCsvAmount(debitRaw);
      const creditParsed = parseCsvAmount(creditRaw);

      if (debitParsed.error) {
        errors.push(`Debit: ${debitParsed.error}`);
      }
      if (creditParsed.error) {
        errors.push(`Credit: ${creditParsed.error}`);
      }

      if (!debitParsed.error && !creditParsed.error) {
        const debitAbs = debitParsed.value !== null ? roundMoney(Math.abs(debitParsed.value)) : 0;
        const creditAbs =
          creditParsed.value !== null ? roundMoney(Math.abs(creditParsed.value)) : 0;

        if (debitAbs > 0 && creditAbs > 0) {
          errors.push("Both debit and credit are populated");
        } else if (debitAbs === 0 && creditAbs === 0) {
          errors.push("Debit/Credit amount is missing or zero");
        } else if (debitAbs > 0) {
          if (debitAbs < 0.01) {
            errors.push("Debit must be at least $0.01");
          } else {
            transactionType = "debit";
            amount = debitAbs;
          }
        } else {
          if (creditAbs < 0.01) {
            errors.push("Credit must be at least $0.01");
          } else {
            transactionType = "credit";
            amount = creditAbs;
          }
        }
      }
    }

    return {
      rowIndex,
      lineNumber,
      rawDate,
      rawDescription,
      rawAmount,
      rawType,
      posted_date: postedDate,
      title,
      transaction_type: transactionType,
      amount,
      valid:
        errors.length === 0 &&
        postedDate !== null &&
        title.length > 0 &&
        transactionType !== null &&
        amount !== null,
      errors,
    };
  });
}
