import { useEffect, useMemo, useRef, useState, type ChangeEvent, type DragEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowDownLeft,
  ArrowLeft,
  ArrowRight,
  ArrowUpRight,
  CheckCircle2,
  FileSpreadsheet,
  FileUp,
  Loader2,
  Upload,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type {
  AssetAccountResponse,
  BankTransactionImportItem,
  BankTransactionImportResponse,
} from "../types/api";
import {
  MAX_CSV_FILE_BYTES,
  MAX_CSV_IMPORT_ROWS,
  autoDetectCsvColumns,
  parseCsv,
  parseCsvTransactionRows,
  type CsvAmountMode,
  type CsvColumnMapping,
  type ParsedCsvTransactionRow,
} from "../utils/csv";
import { formatAccountLabel, formatCurrency } from "../utils/format";
import { roundMoney } from "../utils/validation";

interface ImportTransactionsCsvModalProps {
  account: AssetAccountResponse;
  onClose: () => void;
  onImported: (result: BankTransactionImportResponse) => void;
}

type ImportStep = "upload" | "mapping" | "preview" | "done";
type PreviewFilter = "all" | "valid" | "invalid";

function formatSignedCurrency(value: number): string {
  if (value > 0) return `+${formatCurrency(value)}`;
  if (value < 0) return `−${formatCurrency(Math.abs(value))}`;
  return formatCurrency(0);
}

function parseOptionalColIndex(raw: string): number | null {
  if (raw === "") return null;
  const parsed = Number.parseInt(raw, 10);
  return Number.isInteger(parsed) && parsed >= 0 ? parsed : null;
}

export function ImportTransactionsCsvModal({
  account,
  onClose,
  onImported,
}: ImportTransactionsCsvModalProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const [step, setStep] = useState<ImportStep>("upload");
  const [isDragging, setIsDragging] = useState(false);
  const [fileName, setFileName] = useState<string | null>(null);
  const [headers, setHeaders] = useState<string[]>([]);
  const [dataRows, setDataRows] = useState<string[][]>([]);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const [mapping, setMapping] = useState<CsvColumnMapping>({
    dateCol: null,
    descriptionCol: null,
    amountMode: "single",
    amountCol: null,
    debitCol: null,
    creditCol: null,
    typeCol: null,
  });
  const [applyToBalance, setApplyToBalance] = useState(true);
  const [skipDuplicates, setSkipDuplicates] = useState(true);
  const [mappingError, setMappingError] = useState<string | null>(null);

  const [selectedRowIndices, setSelectedRowIndices] = useState<Set<number>>(new Set());
  const [previewFilter, setPreviewFilter] = useState<PreviewFilter>("all");
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [importResult, setImportResult] = useState<BankTransactionImportResponse | null>(null);

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !submitting) {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose, submitting]);

  const parsedRows = useMemo<ParsedCsvTransactionRow[]>(() => {
    if (step !== "preview" && step !== "done") return [];
    return parseCsvTransactionRows(dataRows, mapping);
  }, [step, dataRows, mapping]);

  const validRows = useMemo(() => parsedRows.filter((r) => r.valid), [parsedRows]);
  const invalidRows = useMemo(() => parsedRows.filter((r) => !r.valid), [parsedRows]);

  const selectedValidRows = useMemo(
    () => validRows.filter((r) => selectedRowIndices.has(r.rowIndex)),
    [validRows, selectedRowIndices]
  );

  const displayedPreviewRows = useMemo(() => {
    if (previewFilter === "valid") return validRows;
    if (previewFilter === "invalid") return invalidRows;
    return parsedRows;
  }, [parsedRows, validRows, invalidRows, previewFilter]);

  const rawSelectedNet = useMemo(() => {
    let total = 0;
    for (const row of selectedValidRows) {
      if (row.amount == null || row.transaction_type == null) continue;
      total += row.transaction_type === "credit" ? row.amount : -row.amount;
    }
    return roundMoney(total);
  }, [selectedValidRows]);

  const projectedBalanceDelta = applyToBalance ? rawSelectedNet : 0;
  const projectedBalance = roundMoney(account.balance + projectedBalanceDelta);

  const allValidSelected =
    validRows.length > 0 && selectedValidRows.length === validRows.length;

  function resetToUpload() {
    setStep("upload");
    setFileName(null);
    setHeaders([]);
    setDataRows([]);
    setUploadError(null);
    setMappingError(null);
    setSubmitError(null);
    setImportResult(null);
    setSelectedRowIndices(new Set());
    setPreviewFilter("all");
    if (fileInputRef.current) {
      fileInputRef.current.value = "";
    }
  }

  async function processFile(file: File) {
    setUploadError(null);
    setMappingError(null);
    setSubmitError(null);
    setImportResult(null);

    if (file.size > MAX_CSV_FILE_BYTES) {
      setUploadError("File exceeds the 2 MB maximum size limit.");
      return;
    }

    const lowerName = file.name.toLowerCase();
    const isCsvMime =
      file.type === "text/csv" ||
      file.type === "application/csv" ||
      file.type === "text/plain" ||
      file.type === "application/vnd.ms-excel";
    if (!lowerName.endsWith(".csv") && !isCsvMime) {
      setUploadError("Please choose a valid .csv file.");
      return;
    }

    let rawText: string;
    try {
      rawText = await file.text();
    } catch {
      setUploadError("Unable to read the selected CSV file.");
      return;
    }

    const { rows, error } = parseCsv(rawText);
    if (error) {
      setUploadError(error);
      return;
    }

    if (rows.length < 2) {
      setUploadError(
        "CSV file must contain a header row and at least one transaction row."
      );
      return;
    }

    const headerRow = rows[0].map((h, idx) => {
      const cleaned = h.trim();
      return cleaned || `Column ${idx + 1}`;
    });
    const bodyRows = rows.slice(1);

    if (bodyRows.length > MAX_CSV_IMPORT_ROWS) {
      setUploadError(
        `This CSV has ${bodyRows.length.toLocaleString()} rows, which exceeds the ${MAX_CSV_IMPORT_ROWS}-row limit per import. Please split it into smaller files.`
      );
      return;
    }

    setFileName(file.name);
    setHeaders(headerRow);
    setDataRows(bodyRows);
    setMapping(autoDetectCsvColumns(headerRow));
    setStep("mapping");
  }

  function handleFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    void processFile(file);
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setIsDragging(false);
    const file = event.dataTransfer.files?.[0];
    if (!file) return;
    void processFile(file);
  }

  function handleContinueToPreview() {
    setMappingError(null);

    if (mapping.dateCol === null) {
      setMappingError("Please select a Date column.");
      return;
    }
    if (mapping.descriptionCol === null) {
      setMappingError("Please select a Description column.");
      return;
    }
    if (mapping.amountMode === "single") {
      if (mapping.amountCol === null) {
        setMappingError("Please select an Amount column.");
        return;
      }
    } else if (mapping.debitCol === null && mapping.creditCol === null) {
      setMappingError("Please select at least one Debit or Credit column.");
      return;
    }

    const evaluated = parseCsvTransactionRows(dataRows, mapping);
    setSelectedRowIndices(
      new Set(evaluated.filter((row) => row.valid).map((row) => row.rowIndex))
    );
    setPreviewFilter("all");
    setSubmitError(null);
    setStep("preview");
  }

  function handleToggleRow(rowIndex: number) {
    setSelectedRowIndices((prev) => {
      const next = new Set(prev);
      if (next.has(rowIndex)) {
        next.delete(rowIndex);
      } else {
        next.add(rowIndex);
      }
      return next;
    });
  }

  function handleToggleAllValid() {
    if (allValidSelected) {
      setSelectedRowIndices(new Set());
    } else {
      setSelectedRowIndices(new Set(validRows.map((row) => row.rowIndex)));
    }
  }

  async function handleSubmitImport() {
    if (selectedValidRows.length === 0 || submitting) return;

    setSubmitting(true);
    setSubmitError(null);

    const transactions: BankTransactionImportItem[] = selectedValidRows.map((row) => ({
      title: row.title,
      transaction_type: row.transaction_type!,
      amount: row.amount!,
      posted_date: row.posted_date!,
      skip_if_duplicate: skipDuplicates,
    }));

    try {
      const result = await api.importAssetTransactions(account.id, {
        transactions,
        apply_to_balance: applyToBalance,
      });
      setImportResult(result);
      setStep("done");
      onImported(result);
    } catch (err) {
      setSubmitError(
        err instanceof ApiError ? err.message : "Failed to import CSV transactions."
      );
    } finally {
      setSubmitting(false);
    }
  }

  const sampleRows = dataRows.slice(0, 3);
  const stepOrder: Array<{ id: ImportStep; num: number; label: string }> = [
    { id: "upload", num: 1, label: "Upload" },
    { id: "mapping", num: 2, label: "Map Columns" },
    { id: "preview", num: 3, label: "Preview & Import" },
  ];
  const activeStepIndex =
    step === "upload" ? 0 : step === "mapping" ? 1 : step === "preview" ? 2 : 3;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-labelledby="import-csv-modal-title"
    >
      <div className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl dark:border-slate-800 dark:bg-slate-900">
        {/* Header */}
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 px-6 py-4 dark:border-slate-800">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
              <FileSpreadsheet className="h-5 w-5" />
            </div>
            <div>
              <h2
                id="import-csv-modal-title"
                className="text-base font-semibold text-slate-900 dark:text-white"
              >
                Import CSV Transactions
              </h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                {formatAccountLabel(account)} · Current balance{" "}
                <span className="font-semibold tabular-nums text-slate-700 dark:text-slate-200">
                  {formatCurrency(account.balance)}
                </span>
              </p>
            </div>
          </div>

          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            aria-label="Close modal"
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600 disabled:opacity-40 dark:hover:bg-slate-800 dark:hover:text-slate-200"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Stepper */}
        <div className="border-b border-slate-100 bg-slate-50/70 px-6 py-2.5 dark:border-slate-800 dark:bg-slate-950/50">
          <ol className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs">
            {stepOrder.map((item, idx) => {
              const isCompleted = activeStepIndex > idx;
              const isCurrent = activeStepIndex === idx;
              return (
                <li key={item.id} className="flex items-center gap-2">
                  <span
                    className={`inline-flex h-5 w-5 items-center justify-center rounded-full text-[11px] font-bold ${
                      isCompleted
                        ? "bg-emerald-600 text-white dark:bg-emerald-500 dark:text-slate-950"
                        : isCurrent
                          ? "bg-slate-900 text-white dark:bg-white dark:text-slate-950"
                          : "bg-slate-200 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                    }`}
                  >
                    {isCompleted ? "✓" : item.num}
                  </span>
                  <span
                    className={`font-medium ${
                      isCurrent
                        ? "text-slate-900 dark:text-white"
                        : isCompleted
                          ? "text-emerald-700 dark:text-emerald-400"
                          : "text-slate-500 dark:text-slate-400"
                    }`}
                  >
                    {item.label}
                  </span>
                  {idx < stepOrder.length - 1 && (
                    <ArrowRight className="ml-1 h-3 w-3 text-slate-300 dark:text-slate-700" />
                  )}
                </li>
              );
            })}
          </ol>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto px-6 py-5">
          {/* STEP 1: UPLOAD */}
          {step === "upload" && (
            <div className="space-y-4">
              {uploadError && (
                <div className="flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{uploadError}</span>
                </div>
              )}

              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDragging(true);
                }}
                onDragLeave={() => setIsDragging(false)}
                onDrop={handleDrop}
                className={`flex flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-12 text-center transition ${
                  isDragging
                    ? "border-emerald-500 bg-emerald-50/70 dark:bg-emerald-950/30"
                    : "border-slate-300 bg-slate-50/70 hover:border-slate-400 dark:border-slate-700 dark:bg-slate-950/50 dark:hover:border-slate-600"
                }`}
              >
                <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                  <FileUp className="h-6 w-6" />
                </div>
                <p className="mt-3 text-sm font-semibold text-slate-900 dark:text-white">
                  Drop a bank statement CSV here, or browse your device
                </p>
                <p className="mt-1 max-w-md text-xs text-slate-500 dark:text-slate-400">
                  Supports standard bank CSV exports with either a single signed Amount column or
                  separate Debit &amp; Credit columns. Maximum 2 MB and 500 rows per import.
                </p>

                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".csv,text/csv"
                  onChange={handleFileInputChange}
                  className="hidden"
                  aria-label="Choose CSV file"
                />
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  className="mt-5 inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                >
                  <Upload className="h-3.5 w-3.5" />
                  Choose .csv File
                </button>
              </div>

              <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-950/50 dark:text-slate-300">
                <p className="font-semibold text-slate-800 dark:text-slate-100">
                  Accepted CSV formats
                </p>
                <ul className="mt-1.5 list-disc space-y-1 pl-4 text-slate-500 dark:text-slate-400">
                  <li>
                    Dates: <code className="font-mono">YYYY-MM-DD</code>,{" "}
                    <code className="font-mono">MM/DD/YYYY</code>, or{" "}
                    <code className="font-mono">M/D/YY</code>
                  </li>
                  <li>
                    Amounts: currency symbols (<code className="font-mono">$</code>), thousand
                    commas, signed values (<code className="font-mono">-42.50</code>), or
                    parenthesized negatives (<code className="font-mono">(42.50)</code>)
                  </li>
                  <li>
                    Parsed locally in your browser first — you can review and uncheck rows before
                    anything is imported.
                  </li>
                </ul>
              </div>
            </div>
          )}

          {/* STEP 2: COLUMN MAPPING */}
          {step === "mapping" && (
            <div className="space-y-5">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50/80 px-4 py-3 dark:border-slate-800 dark:bg-slate-950/50">
                <div className="flex items-center gap-2.5 text-xs">
                  <FileSpreadsheet className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
                  <span className="font-semibold text-slate-900 dark:text-white">{fileName}</span>
                  <span className="rounded-md bg-slate-200/80 px-2 py-0.5 font-medium text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                    {dataRows.length} {dataRows.length === 1 ? "row" : "rows"} · {headers.length}{" "}
                    columns
                  </span>
                </div>
                <button
                  type="button"
                  onClick={resetToUpload}
                  className="text-xs font-semibold text-sky-600 hover:underline dark:text-sky-400"
                >
                  Choose different file
                </button>
              </div>

              {mappingError && (
                <div className="flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{mappingError}</span>
                </div>
              )}

              {/* Column Selectors */}
              <div className="grid gap-4 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="csv-map-date"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Date Column *
                  </label>
                  <select
                    id="csv-map-date"
                    value={mapping.dateCol ?? ""}
                    onChange={(e) => {
                      setMapping((prev) => ({
                        ...prev,
                        dateCol: parseOptionalColIndex(e.target.value),
                      }));
                      setMappingError(null);
                    }}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  >
                    <option value="">Select column...</option>
                    {headers.map((header, idx) => (
                      <option key={`date-${idx}`} value={idx}>
                        {header}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label
                    htmlFor="csv-map-description"
                    className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                  >
                    Description Column *
                  </label>
                  <select
                    id="csv-map-description"
                    value={mapping.descriptionCol ?? ""}
                    onChange={(e) => {
                      setMapping((prev) => ({
                        ...prev,
                        descriptionCol: parseOptionalColIndex(e.target.value),
                      }));
                      setMappingError(null);
                    }}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  >
                    <option value="">Select column...</option>
                    {headers.map((header, idx) => (
                      <option key={`desc-${idx}`} value={idx}>
                        {header}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {/* Amount Mode Toggle */}
              <div className="space-y-3 rounded-xl border border-slate-200 p-4 dark:border-slate-800">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Amount Columns
                  </span>
                  <div
                    role="radiogroup"
                    aria-label="Amount column format"
                    className="inline-grid grid-cols-2 gap-1 rounded-xl bg-slate-100 p-1 dark:bg-slate-950"
                  >
                    {(
                      [
                        { id: "single", label: "Single Amount" },
                        { id: "split", label: "Split Debit / Credit" },
                      ] as Array<{ id: CsvAmountMode; label: string }>
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        role="radio"
                        aria-checked={mapping.amountMode === opt.id}
                        onClick={() => {
                          setMapping((prev) => ({ ...prev, amountMode: opt.id }));
                          setMappingError(null);
                        }}
                        className={`rounded-lg px-3 py-1 text-xs font-semibold transition ${
                          mapping.amountMode === opt.id
                            ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                            : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                {mapping.amountMode === "single" ? (
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="csv-map-amount"
                        className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                      >
                        Amount Column *
                      </label>
                      <select
                        id="csv-map-amount"
                        value={mapping.amountCol ?? ""}
                        onChange={(e) => {
                          setMapping((prev) => ({
                            ...prev,
                            amountCol: parseOptionalColIndex(e.target.value),
                          }));
                          setMappingError(null);
                        }}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      >
                        <option value="">Select column...</option>
                        {headers.map((header, idx) => (
                          <option key={`amt-${idx}`} value={idx}>
                            {header}
                          </option>
                        ))}
                      </select>
                      <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                        Negative values (e.g. -42.50 or (42.50)) map to Debit; positive to Credit.
                      </p>
                    </div>

                    <div>
                      <label
                        htmlFor="csv-map-type"
                        className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                      >
                        Type Column (Optional)
                      </label>
                      <select
                        id="csv-map-type"
                        value={mapping.typeCol ?? ""}
                        onChange={(e) => {
                          setMapping((prev) => ({
                            ...prev,
                            typeCol: parseOptionalColIndex(e.target.value),
                          }));
                          setMappingError(null);
                        }}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      >
                        <option value="">None (infer from amount sign)</option>
                        {headers.map((header, idx) => (
                          <option key={`type-${idx}`} value={idx}>
                            {header}
                          </option>
                        ))}
                      </select>
                      <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                        Optional column with values like Debit/Credit, DR/CR, or Deposit/Withdrawal.
                      </p>
                    </div>
                  </div>
                ) : (
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="csv-map-debit"
                        className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                      >
                        Debit (Outflow) Column
                      </label>
                      <select
                        id="csv-map-debit"
                        value={mapping.debitCol ?? ""}
                        onChange={(e) => {
                          setMapping((prev) => ({
                            ...prev,
                            debitCol: parseOptionalColIndex(e.target.value),
                          }));
                          setMappingError(null);
                        }}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      >
                        <option value="">None</option>
                        {headers.map((header, idx) => (
                          <option key={`debit-${idx}`} value={idx}>
                            {header}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div>
                      <label
                        htmlFor="csv-map-credit"
                        className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                      >
                        Credit (Inflow) Column
                      </label>
                      <select
                        id="csv-map-credit"
                        value={mapping.creditCol ?? ""}
                        onChange={(e) => {
                          setMapping((prev) => ({
                            ...prev,
                            creditCol: parseOptionalColIndex(e.target.value),
                          }));
                          setMappingError(null);
                        }}
                        className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                      >
                        <option value="">None</option>
                        {headers.map((header, idx) => (
                          <option key={`credit-${idx}`} value={idx}>
                            {header}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                )}
              </div>

              {/* Balance & Duplicate Options */}
              <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50/70 p-4 dark:border-slate-800 dark:bg-slate-950/50">
                <label className="flex cursor-pointer items-start gap-3">
                  <input
                    type="checkbox"
                    checked={applyToBalance}
                    onChange={(e) => setApplyToBalance(e.target.checked)}
                    className="mt-0.5 h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-600 dark:bg-slate-900"
                  />
                  <div>
                    <span className="block text-xs font-semibold text-slate-900 dark:text-white">
                      Apply imported amounts to current balance
                    </span>
                    <span className="mt-0.5 block text-[11px] text-slate-500 dark:text-slate-400">
                      Turn off when importing historical transactions into an account whose current
                      balance is already reconciled.
                    </span>
                  </div>
                </label>

                <label className="flex cursor-pointer items-start gap-3 border-t border-slate-200/80 pt-3 dark:border-slate-800">
                  <input
                    type="checkbox"
                    checked={skipDuplicates}
                    onChange={(e) => setSkipDuplicates(e.target.checked)}
                    className="mt-0.5 h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-600 dark:bg-slate-900"
                  />
                  <div>
                    <span className="block text-xs font-semibold text-slate-900 dark:text-white">
                      Skip duplicate transactions
                    </span>
                    <span className="mt-0.5 block text-[11px] text-slate-500 dark:text-slate-400">
                      Automatically skips rows matching an existing transaction with the same date,
                      amount, type, and description.
                    </span>
                  </div>
                </label>
              </div>

              {/* Raw Sample Preview */}
              {sampleRows.length > 0 && (
                <div>
                  <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Sample CSV Data (First {sampleRows.length}{" "}
                    {sampleRows.length === 1 ? "Row" : "Rows"})
                  </p>
                  <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
                    <table className="min-w-full divide-y divide-slate-200 text-left text-xs dark:divide-slate-800">
                      <thead className="bg-slate-50 dark:bg-slate-950/70">
                        <tr>
                          {headers.map((header, idx) => (
                            <th
                              key={`hdr-${idx}`}
                              className="whitespace-nowrap px-3 py-2 font-semibold text-slate-700 dark:text-slate-300"
                            >
                              {header}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100 bg-white dark:divide-slate-800/70 dark:bg-slate-900">
                        {sampleRows.map((row, rIdx) => (
                          <tr key={`sample-${rIdx}`}>
                            {headers.map((_, cIdx) => (
                              <td
                                key={`sample-${rIdx}-${cIdx}`}
                                className="max-w-[200px] truncate whitespace-nowrap px-3 py-1.5 text-slate-600 dark:text-slate-300"
                              >
                                {row[cIdx] ?? ""}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* STEP 3: PREVIEW & CONFIRM */}
          {step === "preview" && (
            <div className="space-y-4">
              {submitError && (
                <div className="flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-4 py-3 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>{submitError}</span>
                </div>
              )}

              {/* Preview Summary Cards */}
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-xl border border-slate-200 bg-slate-50/80 px-3.5 py-2.5 dark:border-slate-800 dark:bg-slate-950/50">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Selected to Import
                  </p>
                  <p className="mt-0.5 text-lg font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
                    {selectedValidRows.length}{" "}
                    <span className="text-xs font-medium text-slate-500 dark:text-slate-400">
                      / {validRows.length} valid
                    </span>
                  </p>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50/80 px-3.5 py-2.5 dark:border-slate-800 dark:bg-slate-950/50">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Invalid Rows
                  </p>
                  <p
                    className={`mt-0.5 text-lg font-bold tabular-nums ${
                      invalidRows.length > 0
                        ? "text-rose-600 dark:text-rose-400"
                        : "text-slate-900 dark:text-white"
                    }`}
                  >
                    {invalidRows.length}
                  </p>
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50/80 px-3.5 py-2.5 dark:border-slate-800 dark:bg-slate-950/50">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Balance Impact
                  </p>
                  <p
                    className={`mt-0.5 text-lg font-bold tabular-nums ${
                      projectedBalanceDelta > 0
                        ? "text-emerald-600 dark:text-emerald-400"
                        : projectedBalanceDelta < 0
                          ? "text-rose-600 dark:text-rose-400"
                          : "text-slate-700 dark:text-slate-300"
                    }`}
                  >
                    {formatSignedCurrency(projectedBalanceDelta)}
                  </p>
                  {!applyToBalance && (
                    <p className="text-[10px] text-slate-500 dark:text-slate-400">
                      Historical mode (balance unchanged)
                    </p>
                  )}
                </div>

                <div className="rounded-xl border border-slate-200 bg-slate-50/80 px-3.5 py-2.5 dark:border-slate-800 dark:bg-slate-950/50">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    Projected Balance
                  </p>
                  <p
                    className={`mt-0.5 text-lg font-bold tabular-nums ${
                      projectedBalance < 0
                        ? "text-rose-600 dark:text-rose-400"
                        : "text-slate-900 dark:text-white"
                    }`}
                  >
                    {formatCurrency(projectedBalance)}
                  </p>
                </div>
              </div>

              {invalidRows.length > 0 && (
                <div className="flex items-start gap-2 rounded-xl border border-amber-500/40 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>
                    {invalidRows.length}{" "}
                    {invalidRows.length === 1 ? "row has" : "rows have"} validation errors and will
                    be excluded. Review highlighted rows below or go back to adjust column mappings.
                  </span>
                </div>
              )}

              {/* Preview Filter Bar */}
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  {(
                    [
                      { id: "all", label: `All (${parsedRows.length})` },
                      { id: "valid", label: `Valid (${validRows.length})` },
                      { id: "invalid", label: `Invalid (${invalidRows.length})` },
                    ] as Array<{ id: PreviewFilter; label: string }>
                  ).map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      onClick={() => setPreviewFilter(tab.id)}
                      className={`rounded-full px-3 py-1 text-xs font-semibold transition ${
                        previewFilter === tab.id
                          ? "bg-slate-900 text-white dark:bg-white dark:text-slate-950"
                          : "border border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300 dark:hover:bg-slate-800"
                      }`}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>

                <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-600 dark:text-slate-300">
                  <input
                    type="checkbox"
                    checked={applyToBalance}
                    onChange={(e) => setApplyToBalance(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-600 dark:bg-slate-900"
                  />
                  <span>Apply to current balance</span>
                </label>
              </div>

              {/* Preview Table */}
              <div className="max-h-[42vh] overflow-auto rounded-xl border border-slate-200 dark:border-slate-800">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs dark:divide-slate-800">
                  <thead className="sticky top-0 z-10 bg-slate-50 dark:bg-slate-950">
                    <tr>
                      <th className="w-10 px-3 py-2.5">
                        <input
                          type="checkbox"
                          checked={allValidSelected}
                          disabled={validRows.length === 0}
                          onChange={handleToggleAllValid}
                          aria-label="Select all valid rows"
                          className="h-3.5 w-3.5 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 disabled:opacity-40 dark:border-slate-600 dark:bg-slate-900"
                        />
                      </th>
                      <th className="px-2.5 py-2.5 font-semibold text-slate-500 dark:text-slate-400">
                        Row
                      </th>
                      <th className="px-3 py-2.5 font-semibold text-slate-500 dark:text-slate-400">
                        Date
                      </th>
                      <th className="px-3 py-2.5 font-semibold text-slate-500 dark:text-slate-400">
                        Description
                      </th>
                      <th className="px-3 py-2.5 font-semibold text-slate-500 dark:text-slate-400">
                        Type
                      </th>
                      <th className="px-3 py-2.5 text-right font-semibold text-slate-500 dark:text-slate-400">
                        Amount
                      </th>
                      <th className="px-3 py-2.5 font-semibold text-slate-500 dark:text-slate-400">
                        Status
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 bg-white dark:divide-slate-800/70 dark:bg-slate-900">
                    {displayedPreviewRows.length === 0 ? (
                      <tr>
                        <td
                          colSpan={7}
                          className="px-4 py-8 text-center text-slate-500 dark:text-slate-400"
                        >
                          No rows match this filter.
                        </td>
                      </tr>
                    ) : (
                      displayedPreviewRows.map((row) => {
                        const checked = row.valid && selectedRowIndices.has(row.rowIndex);
                        return (
                          <tr
                            key={row.rowIndex}
                            className={
                              !row.valid
                                ? "bg-rose-50/70 dark:bg-rose-950/30"
                                : checked
                                  ? "hover:bg-slate-50 dark:hover:bg-slate-800/40"
                                  : "opacity-55 hover:bg-slate-50 dark:hover:bg-slate-800/40"
                            }
                          >
                            <td className="px-3 py-2">
                              <input
                                type="checkbox"
                                checked={checked}
                                disabled={!row.valid}
                                onChange={() => handleToggleRow(row.rowIndex)}
                                aria-label={`Include row ${row.lineNumber}`}
                                className="h-3.5 w-3.5 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 disabled:opacity-30 dark:border-slate-600 dark:bg-slate-900"
                              />
                            </td>
                            <td className="whitespace-nowrap px-2.5 py-2 font-mono text-[11px] text-slate-400 dark:text-slate-500">
                              {row.lineNumber}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 font-mono text-slate-700 dark:text-slate-200">
                              {row.posted_date ?? (
                                <span className="text-rose-600 dark:text-rose-400">
                                  {row.rawDate || "—"}
                                </span>
                              )}
                            </td>
                            <td className="max-w-[260px] truncate px-3 py-2 font-medium text-slate-900 dark:text-white">
                              {row.title || (
                                <span className="italic text-rose-600 dark:text-rose-400">
                                  (blank)
                                </span>
                              )}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2">
                              {row.transaction_type === "credit" ? (
                                <span className="inline-flex items-center gap-1 rounded-md bg-emerald-500/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300">
                                  <ArrowDownLeft className="h-3 w-3" />
                                  Credit
                                </span>
                              ) : row.transaction_type === "debit" ? (
                                <span className="inline-flex items-center gap-1 rounded-md bg-rose-500/15 px-2 py-0.5 text-[11px] font-semibold text-rose-700 dark:text-rose-300">
                                  <ArrowUpRight className="h-3 w-3" />
                                  Debit
                                </span>
                              ) : (
                                <span className="text-slate-400">—</span>
                              )}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 text-right font-semibold tabular-nums">
                              {row.amount !== null && row.transaction_type !== null ? (
                                <span
                                  className={
                                    row.transaction_type === "credit"
                                      ? "text-emerald-600 dark:text-emerald-400"
                                      : "text-rose-600 dark:text-rose-400"
                                  }
                                >
                                  {row.transaction_type === "credit" ? "+" : "−"}
                                  {formatCurrency(row.amount)}
                                </span>
                              ) : (
                                <span className="text-rose-600 dark:text-rose-400">
                                  {row.rawAmount || "—"}
                                </span>
                              )}
                            </td>
                            <td className="px-3 py-2">
                              {row.valid ? (
                                <span className="inline-flex items-center gap-1 text-emerald-700 dark:text-emerald-400">
                                  <CheckCircle2 className="h-3.5 w-3.5" />
                                  Valid
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 text-rose-700 dark:text-rose-300">
                                  <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                                  {row.errors.join("; ")}
                                </span>
                              )}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* STEP 4: SUMMARY BANNER */}
          {step === "done" && importResult && (
            <div className="space-y-4">
              <div className="rounded-2xl border border-emerald-500/40 bg-emerald-50 p-5 dark:bg-emerald-950/50">
                <div className="flex items-start gap-3">
                  <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-600 dark:text-emerald-400" />
                  <div className="space-y-1">
                    <h3 className="text-sm font-semibold text-emerald-900 dark:text-emerald-100">
                      CSV Import Complete
                    </h3>
                    <p className="text-xs text-emerald-800 dark:text-emerald-200">
                      {importResult.imported_count > 0
                        ? `Imported ${importResult.imported_count} ${
                            importResult.imported_count === 1 ? "transaction" : "transactions"
                          } into ${formatAccountLabel(importResult.account)}.`
                        : `No new transactions were imported into ${formatAccountLabel(
                            importResult.account
                          )}.`}
                    </p>
                  </div>
                </div>

                <div className="mt-4 grid gap-3 sm:grid-cols-3">
                  <div className="rounded-xl border border-emerald-500/25 bg-white/80 px-3.5 py-2.5 dark:bg-slate-900/70">
                    <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                      Imported
                    </p>
                    <p className="mt-0.5 text-lg font-bold tabular-nums text-emerald-700 dark:text-emerald-400">
                      {importResult.imported_count}
                    </p>
                  </div>

                  <div className="rounded-xl border border-emerald-500/25 bg-white/80 px-3.5 py-2.5 dark:bg-slate-900/70">
                    <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                      Duplicates Skipped
                    </p>
                    <p className="mt-0.5 text-lg font-bold tabular-nums text-slate-900 dark:text-white">
                      {importResult.skipped_duplicate_count}
                    </p>
                  </div>

                  <div className="rounded-xl border border-emerald-500/25 bg-white/80 px-3.5 py-2.5 dark:bg-slate-900/70">
                    <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                      Net Balance Change
                    </p>
                    <p
                      className={`mt-0.5 text-lg font-bold tabular-nums ${
                        importResult.net_balance_change > 0
                          ? "text-emerald-700 dark:text-emerald-400"
                          : importResult.net_balance_change < 0
                            ? "text-rose-600 dark:text-rose-400"
                            : "text-slate-900 dark:text-white"
                      }`}
                    >
                      {formatSignedCurrency(importResult.net_balance_change)}
                    </p>
                  </div>
                </div>

                <p className="mt-3 text-xs text-emerald-800 dark:text-emerald-200">
                  Account balance is now{" "}
                  <strong className="tabular-nums">
                    {formatCurrency(importResult.account.balance)}
                  </strong>
                  . The bank register has been refreshed.
                </p>
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 bg-slate-50/70 px-6 py-3.5 dark:border-slate-800 dark:bg-slate-950/50">
          <div>
            {step === "mapping" && (
              <button
                type="button"
                onClick={resetToUpload}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                Back
              </button>
            )}
            {step === "preview" && (
              <button
                type="button"
                disabled={submitting}
                onClick={() => {
                  setSubmitError(null);
                  setStep("mapping");
                }}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                Back to Mapping
              </button>
            )}
            {step === "done" && (
              <button
                type="button"
                onClick={resetToUpload}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                <Upload className="h-3.5 w-3.5" />
                Import Another CSV
              </button>
            )}
          </div>

          <div className="flex items-center gap-2">
            {step !== "done" && (
              <button
                type="button"
                disabled={submitting}
                onClick={onClose}
                className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
              >
                Cancel
              </button>
            )}

            {step === "mapping" && (
              <button
                type="button"
                onClick={handleContinueToPreview}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                Preview Rows
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            )}

            {step === "preview" && (
              <button
                type="button"
                disabled={selectedValidRows.length === 0 || submitting}
                onClick={() => void handleSubmitImport()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-50 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                {submitting ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Importing...
                  </>
                ) : (
                  <>
                    <Upload className="h-3.5 w-3.5" />
                    Import {selectedValidRows.length}{" "}
                    {selectedValidRows.length === 1 ? "Transaction" : "Transactions"}
                  </>
                )}
              </button>
            )}

            {step === "done" && (
              <button
                type="button"
                onClick={onClose}
                className="rounded-xl bg-emerald-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
              >
                Done
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
