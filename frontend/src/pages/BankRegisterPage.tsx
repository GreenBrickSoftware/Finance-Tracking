import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  ArrowDownLeft,
  ArrowLeft,
  ArrowLeftRight,
  ArrowRight,
  ArrowUpDown,
  ArrowUpRight,
  BookOpen,
  Check,
  ChevronRight,
  Edit3,
  Flag,
  Plus,
  Repeat,
  RotateCcw,
  Scale,
  Search,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { EditLedgerEntryModal } from "../components/EditLedgerEntryModal";
import { useCanWrite } from "../contexts/AuthRoleContext";
import { useModalBehavior } from "../hooks/useModalBehavior";
import { ImportTransactionsCsvModal } from "../components/ImportTransactionsCsvModal";
import type {
  AssetAccountResponse,
  BankAccountTransactionResponse,
  BankTransactionImportResponse,
  BankTransactionType,
  CashflowLedgerResponse,
  DebtAccountResponse,
} from "../types/api";
import {
  ASSET_SUBTYPE_LABELS,
  ASSET_TYPE_LABELS,
  formatAccountLabel,
  formatAccountLast4,
  formatCurrency,
  formatDate,
  toIsoDate,
} from "../utils/format";
import {
  MAX_MONETARY_AMOUNT,
  MAX_TITLE_LENGTH,
  isAbortError,
  isValidIsoDate,
  roundMoney,
} from "../utils/validation";

interface BankRegisterPageProps {
  assetId: number;
  initialOpenAddForm?: boolean;
  onBack: () => void;
  onSelectAccount: (accountId: number) => void;
}

type RegisterEntryType = BankTransactionType | "transfer";
type TransferDirection = "outgoing" | "incoming";
type RecurrenceFilter = "all" | "one_time" | "recurring";
type SortOrder = "newest" | "oldest";

const PAGE_SIZE = 200;

export function BankRegisterPage({
  assetId,
  initialOpenAddForm = false,
  onBack,
  onSelectAccount,
}: BankRegisterPageProps) {
  const todayIso = toIsoDate();
  const descriptionInputRef = useRef<HTMLInputElement | null>(null);
  const activeAssetIdRef = useRef<number>(assetId);
  activeAssetIdRef.current = assetId;
  const registerRequestSeqRef = useRef(0);
  const registerAbortRef = useRef<AbortController | null>(null);
  const auxFetchSeqRef = useRef(0);
  const auxFetchAbortRef = useRef<AbortController | null>(null);

  const [account, setAccount] = useState<AssetAccountResponse | null>(null);
  const [assets, setAssets] = useState<AssetAccountResponse[]>([]);
  const [debts, setDebts] = useState<DebtAccountResponse[]>([]);
  const [transactions, setTransactions] = useState<BankAccountTransactionResponse[]>([]);
  const [startingBalance, setStartingBalance] = useState<number | null>(null);
  const [totalCount, setTotalCount] = useState(0);
  const [loadedSortOrder, setLoadedSortOrder] = useState<SortOrder>("newest");
  const [sorting, setSorting] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Filters & sorting
  const [typeFilter, setTypeFilter] = useState<"all" | BankTransactionType>("all");
  const [recurrenceFilter, setRecurrenceFilter] = useState<RecurrenceFilter>("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [sortOrder, setSortOrder] = useState<SortOrder>("newest");

  // Inline balance reconciliation state
  const [reconcilingBalance, setReconcilingBalance] = useState(false);
  const [reconcileInput, setReconcileInput] = useState("");
  const [savingReconcile, setSavingReconcile] = useState(false);

  // Top-of-register Add Transaction (Debit / Credit / Transfer) form state
  const [showAddForm, setShowAddForm] = useState(true);
  const [txType, setTxType] = useState<RegisterEntryType>("debit");
  const [transferDirection, setTransferDirection] = useState<TransferDirection>("outgoing");
  const [counterpartyAccountId, setCounterpartyAccountId] = useState("");
  const [description, setDescription] = useState("");
  const [amount, setAmount] = useState("");
  const [postedDate, setPostedDate] = useState(todayIso);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Import CSV / Edit / Reverse / Delete modals
  const [showImportCsvModal, setShowImportCsvModal] = useState(false);
  const [editingEntry, setEditingEntry] = useState<CashflowLedgerResponse | null>(null);
  const [reverseTarget, setReverseTarget] = useState<BankAccountTransactionResponse | null>(null);
  const [reverseDate, setReverseDate] = useState(todayIso);
  const [reverseError, setReverseError] = useState<string | null>(null);
  const [reversing, setReversing] = useState(false);
  const canWrite = useCanWrite();
  const [deleteTarget, setDeleteTarget] = useState<BankAccountTransactionResponse | null>(null);
  const [deleting, setDeleting] = useState(false);

  useModalBehavior(
    reverseTarget !== null,
    () => {
      setReverseTarget(null);
      setReverseError(null);
    },
    reversing
  );

  useModalBehavior(
    deleteTarget !== null,
    () => setDeleteTarget(null),
    deleting
  );

  const assetsById = useMemo(() => new Map(assets.map((a) => [a.id, a])), [assets]);
  const debtsById = useMemo(() => new Map(debts.map((d) => [d.id, d])), [debts]);

  const hasMore = transactions.length < totalCount;

  const loadRegister = useCallback(
    async (options?: { preserveMessages?: boolean; sort?: SortOrder }) => {
      const targetSort = options?.sort ?? "newest";
      const seq = ++registerRequestSeqRef.current;
      auxFetchSeqRef.current += 1;
      registerAbortRef.current?.abort();
      auxFetchAbortRef.current?.abort();
      auxFetchAbortRef.current = null;
      const controller = new AbortController();
      registerAbortRef.current = controller;

      setLoading(true);
      setLoadingMore(false);
      setSorting(false);
      setNotFound(false);
      if (!options?.preserveMessages) {
        setErrorMsg(null);
      }
      try {
        const [acc, txRes, assetList, debtList] = await Promise.all([
          api.getAsset(assetId, { signal: controller.signal }),
          api.listAssetTransactions(
            assetId,
            {
              limit: PAGE_SIZE,
              offset: 0,
              sort: targetSort,
            },
            { signal: controller.signal }
          ),
          api.listAssets({ signal: controller.signal }).catch(() => [] as AssetAccountResponse[]),
          api.listDebts(true, { signal: controller.signal }).catch(() => [] as DebtAccountResponse[]),
        ]);
        if (seq !== registerRequestSeqRef.current || controller.signal.aborted) {
          return;
        }
        setAccount(acc);
        setTransactions(txRes.transactions);
        setStartingBalance(txRes.starting_balance);
        setTotalCount(txRes.total_count);
        setLoadedSortOrder(targetSort);
        setAssets(assetList.length > 0 ? assetList : [acc]);
        setDebts(debtList);
      } catch (err) {
        if (
          seq !== registerRequestSeqRef.current ||
          controller.signal.aborted ||
          isAbortError(err)
        ) {
          return;
        }
        if (err instanceof ApiError && err.status === 404) {
          setNotFound(true);
          setAccount(null);
          setTransactions([]);
          setStartingBalance(null);
          setTotalCount(0);
        } else {
          setErrorMsg(
            err instanceof ApiError ? err.message : "Failed to load account register."
          );
        }
      } finally {
        if (seq === registerRequestSeqRef.current && !controller.signal.aborted) {
          setLoading(false);
        }
      }
    },
    [assetId]
  );

  useEffect(() => {
    setAccount((prev) => (prev?.id === assetId ? prev : null));
    setTransactions([]);
    setStartingBalance(null);
    setTotalCount(0);
    setShowImportCsvModal(false);
    setEditingEntry(null);
    setReverseTarget(null);
    setDeleteTarget(null);
    setReconcilingBalance(false);
    setStatusMsg(null);
    setErrorMsg(null);
    setFormError(null);
    setTransferDirection("outgoing");
    setCounterpartyAccountId("");
    setReverseError(null);
    setTypeFilter("all");
    setRecurrenceFilter("all");
    setSearchQuery("");
    setSortOrder("newest");
    setLoadedSortOrder("newest");
    void loadRegister({ sort: "newest" });
    if (typeof window !== "undefined") {
      window.scrollTo({ top: 0, behavior: "auto" });
    }
    return () => {
      registerRequestSeqRef.current += 1;
      auxFetchSeqRef.current += 1;
      registerAbortRef.current?.abort();
      auxFetchAbortRef.current?.abort();
    };
  }, [assetId, loadRegister]);

  useEffect(() => {
    if (initialOpenAddForm) {
      setShowAddForm(true);
    }
  }, [initialOpenAddForm, assetId]);

  useEffect(() => {
    if (!loading && account && initialOpenAddForm && showAddForm) {
      descriptionInputRef.current?.focus();
    }
  }, [loading, account, initialOpenAddForm, showAddForm]);

  async function handleLoadMore() {
    if (loadingMore || !hasMore) return;
    const targetAssetId = assetId;
    const regSeq = registerRequestSeqRef.current;
    const auxSeq = ++auxFetchSeqRef.current;
    auxFetchAbortRef.current?.abort();
    const controller = new AbortController();
    auxFetchAbortRef.current = controller;

    setLoadingMore(true);
    setErrorMsg(null);
    try {
      const moreRes = await api.listAssetTransactions(
        targetAssetId,
        {
          limit: PAGE_SIZE,
          offset: transactions.length,
          sort: loadedSortOrder,
        },
        { signal: controller.signal }
      );
      if (
        regSeq !== registerRequestSeqRef.current ||
        auxSeq !== auxFetchSeqRef.current ||
        targetAssetId !== activeAssetIdRef.current ||
        controller.signal.aborted
      ) {
        return;
      }
      setTransactions((prev) => {
        const seen = new Set(prev.map((item) => item.id));
        const uniqueMore = moreRes.transactions.filter((item) => !seen.has(item.id));
        return [...prev, ...uniqueMore];
      });
      setStartingBalance(moreRes.starting_balance);
      setTotalCount(moreRes.total_count);
    } catch (err) {
      if (
        regSeq !== registerRequestSeqRef.current ||
        auxSeq !== auxFetchSeqRef.current ||
        targetAssetId !== activeAssetIdRef.current ||
        controller.signal.aborted ||
        isAbortError(err)
      ) {
        return;
      }
      setErrorMsg(
        err instanceof ApiError
          ? err.message
          : loadedSortOrder === "oldest"
            ? "Failed to load newer transactions."
            : "Failed to load older transactions."
      );
    } finally {
      if (
        regSeq === registerRequestSeqRef.current &&
        auxSeq === auxFetchSeqRef.current &&
        targetAssetId === activeAssetIdRef.current &&
        !controller.signal.aborted
      ) {
        setLoadingMore(false);
      }
    }
  }

  async function handleToggleSortOrder() {
    const nextOrder: SortOrder = sortOrder === "newest" ? "oldest" : "newest";
    if (!hasMore) {
      setSortOrder(nextOrder);
      return;
    }
    if (sorting) return;
    const targetAssetId = assetId;
    const regSeq = registerRequestSeqRef.current;
    const auxSeq = ++auxFetchSeqRef.current;
    auxFetchAbortRef.current?.abort();
    const controller = new AbortController();
    auxFetchAbortRef.current = controller;

    setSorting(true);
    setErrorMsg(null);
    try {
      const res = await api.listAssetTransactions(
        targetAssetId,
        {
          limit: PAGE_SIZE,
          offset: 0,
          sort: nextOrder,
        },
        { signal: controller.signal }
      );
      if (
        regSeq !== registerRequestSeqRef.current ||
        auxSeq !== auxFetchSeqRef.current ||
        targetAssetId !== activeAssetIdRef.current ||
        controller.signal.aborted
      ) {
        return;
      }
      setTransactions(res.transactions);
      setStartingBalance(res.starting_balance);
      setTotalCount(res.total_count);
      setLoadedSortOrder(nextOrder);
      setSortOrder(nextOrder);
    } catch (err) {
      if (
        regSeq !== registerRequestSeqRef.current ||
        auxSeq !== auxFetchSeqRef.current ||
        targetAssetId !== activeAssetIdRef.current ||
        controller.signal.aborted ||
        isAbortError(err)
      ) {
        return;
      }
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to re-sort register.");
    } finally {
      if (
        regSeq === registerRequestSeqRef.current &&
        auxSeq === auxFetchSeqRef.current &&
        targetAssetId === activeAssetIdRef.current &&
        !controller.signal.aborted
      ) {
        setSorting(false);
      }
    }
  }

  const getCounterpartLabel = useCallback(
    (tx: BankAccountTransactionResponse): string | null => {
      if (tx.flow_type !== "transfer") return null;
      if (tx.asset_account_id === assetId) {
        if (tx.to_asset_account_id != null) {
          const dst = assetsById.get(tx.to_asset_account_id);
          return `To ${dst ? formatAccountLabel(dst) : `Account #${tx.to_asset_account_id}`}`;
        }
        if (tx.linked_debt_id != null) {
          const debt = debtsById.get(tx.linked_debt_id);
          return `To ${debt ? formatAccountLabel(debt) : `Debt #${tx.linked_debt_id}`}`;
        }
      } else {
        const src = assetsById.get(tx.asset_account_id);
        return `From ${src ? formatAccountLabel(src) : `Account #${tx.asset_account_id}`}`;
      }
      return null;
    },
    [assetId, assetsById, debtsById]
  );

  const displayedTransactions = useMemo(() => {
    const query = searchQuery.trim().toLowerCase();
    const filtered = transactions.filter((tx) => {
      if (typeFilter !== "all" && tx.transaction_type !== typeFilter) {
        return false;
      }
      if (recurrenceFilter === "recurring" && !tx.is_recurring) {
        return false;
      }
      if (recurrenceFilter === "one_time" && tx.is_recurring) {
        return false;
      }
      if (query) {
        const counterpart = getCounterpartLabel(tx)?.toLowerCase() ?? "";
        const matchesDesc = tx.description.toLowerCase().includes(query);
        const matchesCounterpart = counterpart.includes(query);
        const matchesDate = tx.posted_date.toLowerCase().includes(query);
        if (!matchesDesc && !matchesCounterpart && !matchesDate) {
          return false;
        }
      }
      return true;
    });

    if (sortOrder !== loadedSortOrder) {
      return [...filtered].reverse();
    }
    return filtered;
  }, [
    transactions,
    typeFilter,
    recurrenceFilter,
    searchQuery,
    sortOrder,
    loadedSortOrder,
    getCounterpartLabel,
  ]);

  const registerStats = useMemo(() => {
    let totalCredits = 0;
    let totalDebits = 0;
    let recurringCount = 0;
    let oneTimeCount = 0;

    for (const tx of transactions) {
      if (tx.is_recurring) recurringCount += 1;
      else oneTimeCount += 1;

      if (tx.is_reversed || tx.reversed_entry_id != null) {
        continue;
      }
      if (tx.transaction_type === "credit") {
        totalCredits += tx.amount;
      } else {
        totalDebits += tx.amount;
      }
    }

    return {
      totalCredits,
      totalDebits,
      recurringCount,
      oneTimeCount,
    };
  }, [transactions]);

  const transferCounterpartyAssets = useMemo(
    () => (account ? assets.filter((a) => a.id !== account.id) : []),
    [assets, account]
  );

  const selectedTransferCounterparty = useMemo(() => {
    const cpId = Number.parseInt(counterpartyAccountId, 10);
    if (!Number.isInteger(cpId) || cpId === account?.id) return undefined;
    return assetsById.get(cpId);
  }, [counterpartyAccountId, account?.id, assetsById]);

  const parsedAmount = Number.parseFloat(amount);
  const validAmount = Number.isFinite(parsedAmount) && parsedAmount > 0 ? parsedAmount : 0;
  const isCurrentAccountCredit =
    txType === "credit" || (txType === "transfer" && transferDirection === "incoming");
  const projectedBalance =
    account != null
      ? isCurrentAccountCredit
        ? account.balance + validAmount
        : account.balance - validAmount
      : 0;
  const projectedCounterpartyBalance =
    selectedTransferCounterparty != null
      ? transferDirection === "outgoing"
        ? selectedTransferCounterparty.balance + validAmount
        : selectedTransferCounterparty.balance - validAmount
      : null;

  function resetAddFormTransferState() {
    setTransferDirection("outgoing");
    setCounterpartyAccountId("");
  }

  function handleCsvImported(result: BankTransactionImportResponse) {
    const netText =
      result.net_balance_change > 0
        ? `+${formatCurrency(result.net_balance_change)}`
        : result.net_balance_change < 0
          ? `−${formatCurrency(Math.abs(result.net_balance_change))}`
          : formatCurrency(0);
    const dupText =
      result.skipped_duplicate_count > 0
        ? `, ${result.skipped_duplicate_count} duplicate${
            result.skipped_duplicate_count === 1 ? "" : "s"
          } skipped`
        : "";
    setErrorMsg(null);
    setStatusMsg(
      `CSV import complete: ${result.imported_count} transaction${
        result.imported_count === 1 ? "" : "s"
      } imported${dupText} · Net balance change ${netText} — balance is now ${formatCurrency(
        result.account.balance
      )}.`
    );
    void loadRegister({ preserveMessages: true, sort: sortOrder });
  }

  function startReconcileBalance() {
    if (!account) return;
    setReconcileInput(account.balance.toFixed(2));
    setReconcilingBalance(true);
  }

  async function handleSaveReconcile(event: FormEvent) {
    event.preventDefault();
    if (!account || account.id !== assetId) return;
    const parsed = Number.parseFloat(reconcileInput);
    if (!Number.isFinite(parsed) || Math.abs(parsed) > MAX_MONETARY_AMOUNT) {
      setErrorMsg("Please enter a valid numeric balance within ±$999,999,999.99.");
      return;
    }
    const rounded = roundMoney(parsed);
    if (Math.abs(rounded) > MAX_MONETARY_AMOUNT) {
      setErrorMsg("Please enter a valid numeric balance within ±$999,999,999.99.");
      return;
    }
    if (account.account_type === "property" && rounded < 0) {
      setErrorMsg("Property value must be $0.00 or greater.");
      return;
    }
    setSavingReconcile(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const updated = await api.updateAsset(account.id, {
        balance: rounded,
      });
      setReconcilingBalance(false);
      setStatusMsg(
        updated.account_type === "property"
          ? `Updated ${formatAccountLabel(updated)} value to ${formatCurrency(updated.balance)}.`
          : `Reconciled ${formatAccountLabel(updated)} balance to ${formatCurrency(updated.balance)}.`
      );
      await loadRegister({ preserveMessages: true, sort: sortOrder });
    } catch (err) {
      setErrorMsg(
        err instanceof ApiError
          ? err.message
          : account.account_type === "property"
            ? "Failed to update value."
            : "Failed to reconcile balance."
      );
    } finally {
      setSavingReconcile(false);
    }
  }

  async function handleAddTransaction(event: FormEvent) {
    event.preventDefault();
    if (!account || account.id !== assetId) return;
    setFormError(null);
    setErrorMsg(null);
    setStatusMsg(null);

    const cleanedDescription = description.trim();
    if (!cleanedDescription) {
      setFormError("Description is required and cannot be blank.");
      return;
    }
    if (cleanedDescription.length > MAX_TITLE_LENGTH) {
      setFormError(`Description must be ${MAX_TITLE_LENGTH} characters or fewer.`);
      return;
    }
    if (!Number.isFinite(parsedAmount) || parsedAmount <= 0 || parsedAmount > MAX_MONETARY_AMOUNT) {
      setFormError("Amount must be between $0.01 and $999,999,999.99.");
      return;
    }
    const roundedAmount = roundMoney(parsedAmount);
    if (roundedAmount < 0.01 || roundedAmount > MAX_MONETARY_AMOUNT) {
      setFormError("Amount must be between $0.01 and $999,999,999.99.");
      return;
    }
    if (!isValidIsoDate(postedDate)) {
      setFormError("Please choose a valid transaction date.");
      return;
    }

    if (txType === "transfer") {
      const counterpartyId = Number.parseInt(counterpartyAccountId, 10);
      if (
        !Number.isInteger(counterpartyId) ||
        counterpartyId === account.id ||
        !transferCounterpartyAssets.some((a) => a.id === counterpartyId)
      ) {
        setFormError(
          transferDirection === "outgoing"
            ? "Please select a destination account for this transfer."
            : "Please select a source account for this transfer."
        );
        return;
      }

      const sourceAccountId = transferDirection === "outgoing" ? account.id : counterpartyId;
      const destAccountId = transferDirection === "outgoing" ? counterpartyId : account.id;

      setSubmitting(true);
      try {
        const entry = await api.createLedgerEntry({
          asset_account_id: sourceAccountId,
          to_asset_account_id: destAccountId,
          title: cleanedDescription,
          flow_type: "transfer",
          amount: roundedAmount,
          posted_date: postedDate,
        });
        const counterpartyAccount = assetsById.get(counterpartyId);
        const directionPreposition = transferDirection === "outgoing" ? "to" : "from";
        setDescription("");
        setAmount("");
        resetAddFormTransferState();
        setPostedDate(toIsoDate());
        setStatusMsg(
          `Recorded transfer "${entry.title}" (⇄ ${formatCurrency(entry.amount)})${
            counterpartyAccount
              ? ` ${directionPreposition} ${formatAccountLabel(counterpartyAccount)}`
              : ""
          }.`
        );
        await loadRegister({ preserveMessages: true, sort: sortOrder });
      } catch (err) {
        setFormError(err instanceof ApiError ? err.message : "Failed to record transfer.");
      } finally {
        setSubmitting(false);
      }
      return;
    }

    setSubmitting(true);
    try {
      const res = await api.createAssetTransaction(account.id, {
        transaction_type: txType,
        amount: roundedAmount,
        description: cleanedDescription,
        posted_date: postedDate,
        is_recurring: false,
      });
      const prefix = res.transaction.transaction_type === "credit" ? "+" : "−";
      setDescription("");
      setAmount("");
      setPostedDate(toIsoDate());
      setStatusMsg(
        `Recorded ${res.transaction.transaction_type} "${res.transaction.description}" (${prefix}${formatCurrency(res.transaction.amount)}) — balance is now ${formatCurrency(res.asset_account.balance)}.`
      );
      await loadRegister({ preserveMessages: true, sort: sortOrder });
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Failed to record transaction.");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleConfirmReverse() {
    if (!reverseTarget) return;
    setReverseError(null);
    if (!isValidIsoDate(reverseDate)) {
      setReverseError("Please select a valid reversal date (YYYY-MM-DD).");
      return;
    }
    setReversing(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const result = await api.reverseLedgerEntry(reverseTarget.id, {
        posted_date: reverseDate,
      });
      setReverseTarget(null);
      setReverseError(null);
      setStatusMsg(`Reversed "${result.original_entry.title}" and restored affected balances.`);
      await loadRegister({ preserveMessages: true, sort: sortOrder });
    } catch (err) {
      setReverseError(err instanceof ApiError ? err.message : "Failed to reverse transaction.");
    } finally {
      setReversing(false);
    }
  }

  async function handleConfirmDelete() {
    if (!deleteTarget) return;
    setDeleting(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const target = deleteTarget;
      await api.deleteLedgerEntry(target.id);
      setDeleteTarget(null);
      setStatusMsg(
        target.is_reversed || target.reversed_entry_id != null
          ? `Deleted transaction "${target.description}".`
          : `Deleted "${target.description}" and rolled back affected balances.`
      );
      await loadRegister({ preserveMessages: true, sort: sortOrder });
    } catch (err) {
      setErrorMsg(err instanceof ApiError ? err.message : "Failed to delete transaction.");
    } finally {
      setDeleting(false);
    }
  }

  function toLedgerEntry(tx: BankAccountTransactionResponse): CashflowLedgerResponse {
    return {
      id: tx.id,
      user_id: tx.user_id,
      asset_account_id: tx.asset_account_id,
      to_asset_account_id: tx.to_asset_account_id,
      linked_debt_id: tx.linked_debt_id,
      linked_payment_id: tx.linked_payment_id,
      scheduled_id: tx.scheduled_id,
      title: tx.title,
      flow_type: tx.flow_type,
      amount: tx.amount,
      posted_date: tx.posted_date,
      is_recurring: tx.is_recurring,
      is_reversed: tx.is_reversed,
      reversed_entry_id: tx.reversed_entry_id,
    };
  }

  const hasActiveFilters =
    typeFilter !== "all" || recurrenceFilter !== "all" || searchQuery.trim().length > 0;
  const effectiveStartingBalance = startingBalance ?? account?.balance ?? 0;
  const showStartingBalanceRow =
    !hasActiveFilters &&
    (sortOrder === "oldest" ? loadedSortOrder === "oldest" || !hasMore : !hasMore);
  const isStartingBalanceAtTop = sortOrder === "oldest";

  if (loading && !account) {
    return (
      <div className="space-y-6">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Banking
        </button>
        <div className="rounded-2xl border border-slate-200 bg-white p-12 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
          Loading bank register...
        </div>
      </div>
    );
  }

  if (notFound || !account) {
    const isLoadError = !notFound && Boolean(errorMsg);
    return (
      <div className="space-y-6">
        <button
          type="button"
          onClick={onBack}
          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          Back to Banking
        </button>
        <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-10 text-center dark:border-slate-700 dark:bg-slate-900">
          <BookOpen className="mx-auto h-10 w-10 text-slate-400" />
          <h1 className="mt-3 text-lg font-semibold text-slate-900 dark:text-white">
            {isLoadError ? "Unable to load account register" : "Account not found"}
          </h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            {isLoadError
              ? errorMsg
              : "This bank account may have been deleted or does not exist."}
          </p>
          <div className="mt-4 flex flex-wrap items-center justify-center gap-3">
            {isLoadError && (
              <button
                type="button"
                onClick={() => void loadRegister({ sort: "newest" })}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
              >
                Try Again
              </button>
            )}
            <button
              type="button"
              onClick={onBack}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950"
            >
              <ArrowLeft className="h-4 w-4" />
              Return to Banking &amp; Cashflow
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Breadcrumb & Account Switcher */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-2 text-xs">
          <button
            type="button"
            onClick={onBack}
            className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 font-semibold text-slate-700 shadow-xs transition hover:bg-slate-50 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            Back to Banking
          </button>
          <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
          <span className="font-medium text-slate-500 dark:text-slate-400">Bank Register</span>
          <ChevronRight className="h-3.5 w-3.5 text-slate-400" />
          <span className="font-semibold text-slate-900 dark:text-white">
            {formatAccountLabel(account)}
          </span>
        </nav>

        {assets.length > 1 && (
          <div className="flex items-center gap-2">
            <label
              htmlFor="register-account-switcher"
              className="text-xs font-medium text-slate-500 dark:text-slate-400"
            >
              Switch account
            </label>
            <select
              id="register-account-switcher"
              value={account.id}
              onChange={(e) => {
                const nextId = Number.parseInt(e.target.value, 10);
                if (Number.isInteger(nextId) && nextId !== account.id) {
                  onSelectAccount(nextId);
                }
              }}
              className="rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 outline-none focus:border-emerald-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200"
            >
              {assets.map((acc) => (
                <option key={acc.id} value={acc.id}>
                  {formatAccountLabel(acc)} ({ASSET_TYPE_LABELS[acc.account_type]})
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {/* Account Header Summary */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900 sm:p-6">
        <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-center">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                {ASSET_TYPE_LABELS[account.account_type]}
              </span>
              {account.subtype && (
                <span
                  className={`rounded-md px-2 py-0.5 text-[11px] font-semibold ${
                    account.account_type === "property"
                      ? "bg-amber-500/15 text-amber-700 dark:text-amber-300"
                      : "bg-indigo-500/15 text-indigo-700 dark:text-indigo-300"
                  }`}
                >
                  {ASSET_SUBTYPE_LABELS[account.subtype]}
                </span>
              )}
              <span className="text-xs text-slate-500 dark:text-slate-400">
                Updated {formatDate(account.updated_at)}
              </span>
            </div>

            <div className="mt-1.5 flex flex-wrap items-baseline gap-2.5">
              <h1 className="truncate text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
                {account.name}
              </h1>
              {formatAccountLast4(account.account_last4) && (
                <span className="font-mono text-sm font-medium text-slate-500 dark:text-slate-400">
                  {formatAccountLast4(account.account_last4)}
                </span>
              )}
            </div>

            {account.notes && (
              <p className="mt-2 max-w-2xl text-xs text-slate-600 dark:text-slate-300">
                {account.notes}
              </p>
            )}
          </div>

          {canWrite && (
          <div className="flex flex-wrap items-center gap-3">
            {reconcilingBalance ? (
              <form onSubmit={handleSaveReconcile} className="flex items-center gap-2">
                <div className="relative w-40">
                  <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-sm text-slate-400">
                    $
                  </span>
                  <input
                    type="number"
                    step="0.01"
                    min={account.account_type === "property" ? "0" : -MAX_MONETARY_AMOUNT}
                    max={MAX_MONETARY_AMOUNT}
                    required
                    autoFocus
                    aria-label={
                      account.account_type === "property"
                        ? `Value for ${formatAccountLabel(account)}`
                        : `Reconcile balance for ${formatAccountLabel(account)}`
                    }
                    value={reconcileInput}
                    onChange={(e) => setReconcileInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") {
                        setReconcilingBalance(false);
                      }
                    }}
                    className="w-full rounded-xl border border-sky-500 bg-white py-1.5 pl-7 pr-3 text-base font-bold tabular-nums text-slate-900 outline-none ring-2 ring-sky-500/20 dark:bg-slate-950 dark:text-white"
                  />
                </div>
                <button
                  type="submit"
                  disabled={savingReconcile}
                  aria-label="Save reconciled balance"
                  className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-sky-600 text-white hover:bg-sky-500 disabled:opacity-50"
                >
                  <Check className="h-4 w-4" />
                </button>
                <button
                  type="button"
                  onClick={() => setReconcilingBalance(false)}
                  aria-label="Cancel balance reconciliation"
                  className="inline-flex h-9 w-9 items-center justify-center rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-100 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                >
                  <X className="h-4 w-4" />
                </button>
              </form>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={startReconcileBalance}
                  title={
                    account.account_type === "property"
                      ? "Update property value"
                      : "Reconcile against statement balance"
                  }
                  className="inline-flex items-center gap-1.5 rounded-xl border border-sky-500/40 bg-sky-50 px-3.5 py-2 text-xs font-semibold text-sky-800 transition hover:bg-sky-100 dark:border-sky-500/30 dark:bg-sky-950/40 dark:text-sky-200 dark:hover:bg-sky-950/70"
                >
                  <Scale className="h-3.5 w-3.5" />
                  {account.account_type === "property" ? "Update Value" : "Reconcile"}
                </button>

                <button
                  type="button"
                  onClick={() => setShowImportCsvModal(true)}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
                >
                  <Upload className="h-3.5 w-3.5" />
                  Import CSV
                </button>

                <button
                  type="button"
                  onClick={() => {
                    setFormError(null);
                    resetAddFormTransferState();
                    setShowAddForm((prev) => !prev);
                  }}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                >
                  <Plus className="h-3.5 w-3.5" />
                  {showAddForm ? "Hide Entry Form" : "Add Transaction"}
                </button>
              </div>
            )}
          </div>
          )}
        </div>

        {/* KPI Strip */}
        <div className="mt-5 grid gap-3 border-t border-slate-100 pt-5 sm:grid-cols-2 lg:grid-cols-4 dark:border-slate-800">
          <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 px-4 py-3 dark:border-slate-800 dark:bg-slate-950/60">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Current Balance
            </p>
            <p
              className={`mt-1 text-xl font-bold tabular-nums ${
                account.balance < 0
                  ? "text-rose-600 dark:text-rose-400"
                  : "text-slate-900 dark:text-white"
              }`}
            >
              {formatCurrency(account.balance)}
            </p>
          </div>

          <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 px-4 py-3 dark:border-slate-800 dark:bg-slate-950/60">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Total Credits
            </p>
            <p className="mt-1 text-xl font-bold tabular-nums text-emerald-600 dark:text-emerald-400">
              +{formatCurrency(registerStats.totalCredits)}
            </p>
          </div>

          <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 px-4 py-3 dark:border-slate-800 dark:bg-slate-950/60">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Total Debits
            </p>
            <p className="mt-1 text-xl font-bold tabular-nums text-rose-600 dark:text-rose-400">
              −{formatCurrency(registerStats.totalDebits)}
            </p>
          </div>

          <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 px-4 py-3 dark:border-slate-800 dark:bg-slate-950/60">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Register Entries
            </p>
            <p className="mt-1 text-xl font-bold tabular-nums text-slate-900 dark:text-white">
              {transactions.length}
              {hasMore ? "+" : ""}
            </p>
            <p className="text-[11px] text-slate-500 dark:text-slate-400">
              {registerStats.recurringCount} recurring · {registerStats.oneTimeCount} one-time
            </p>
          </div>
        </div>
      </section>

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

      {/* Top-of-Register Quick Entry Form */}
      {canWrite && showAddForm && (
        <form
          onSubmit={handleAddTransaction}
          className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-slate-900 dark:text-white">
                Add Transaction
              </h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                {txType === "transfer"
                  ? transferDirection === "outgoing"
                    ? "Transfer funds to another asset account — updates both balances and running balances immediately"
                    : "Transfer funds from another asset account into this account — updates both balances and running balances immediately"
                  : "Record a one-time manual transaction — updates balance and running balances immediately"}
              </p>
            </div>
            <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
              One-Time Entry
            </span>
          </div>

          {formError && (
            <div
              role="alert"
              aria-live="assertive"
              className="rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
            >
              {formError}
            </div>
          )}

          <div className="grid gap-3 lg:grid-cols-12 lg:items-end">
            {/* Debit / Credit / Transfer Segmented Toggle */}
            <div className="lg:col-span-5">
              <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                Type
              </span>
              <div
                role="radiogroup"
                aria-label="Transaction type"
                className="grid grid-cols-3 gap-1 rounded-xl bg-slate-100 p-1 dark:bg-slate-950"
              >
                <button
                  type="button"
                  role="radio"
                  aria-checked={txType === "debit"}
                  onClick={() => {
                    setTxType("debit");
                    resetAddFormTransferState();
                    setFormError(null);
                  }}
                  className={`inline-flex items-center justify-center gap-1 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${
                    txType === "debit"
                      ? "bg-white text-rose-600 shadow-xs dark:bg-slate-800 dark:text-rose-400"
                      : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  <ArrowUpRight className="h-3.5 w-3.5" />
                  Debit (−)
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={txType === "credit"}
                  onClick={() => {
                    setTxType("credit");
                    resetAddFormTransferState();
                    setFormError(null);
                  }}
                  className={`inline-flex items-center justify-center gap-1 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${
                    txType === "credit"
                      ? "bg-white text-emerald-600 shadow-xs dark:bg-slate-800 dark:text-emerald-400"
                      : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  <ArrowDownLeft className="h-3.5 w-3.5" />
                  Credit (+)
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={txType === "transfer"}
                  onClick={() => {
                    setTxType("transfer");
                    setFormError(null);
                  }}
                  className={`inline-flex items-center justify-center gap-1 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${
                    txType === "transfer"
                      ? "bg-white text-sky-600 shadow-xs dark:bg-slate-800 dark:text-sky-400"
                      : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  <ArrowLeftRight className="h-3.5 w-3.5" />
                  Transfer
                </button>
              </div>
            </div>

            {txType === "transfer" && (
              <div className="lg:col-span-7">
                <span className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  Direction
                </span>
                <div
                  role="radiogroup"
                  aria-label="Transfer direction"
                  className="grid grid-cols-2 gap-1 rounded-xl bg-slate-100 p-1 dark:bg-slate-950"
                >
                  <button
                    type="button"
                    role="radio"
                    aria-checked={transferDirection === "outgoing"}
                    onClick={() => {
                      setTransferDirection("outgoing");
                      setFormError(null);
                    }}
                    className={`inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${
                      transferDirection === "outgoing"
                        ? "bg-white text-sky-600 shadow-xs dark:bg-slate-800 dark:text-sky-400"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                    }`}
                  >
                    <ArrowUpRight className="h-3.5 w-3.5" />
                    To another account
                  </button>
                  <button
                    type="button"
                    role="radio"
                    aria-checked={transferDirection === "incoming"}
                    onClick={() => {
                      setTransferDirection("incoming");
                      setFormError(null);
                    }}
                    className={`inline-flex items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${
                      transferDirection === "incoming"
                        ? "bg-white text-emerald-600 shadow-xs dark:bg-slate-800 dark:text-emerald-400"
                        : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white"
                    }`}
                  >
                    <ArrowDownLeft className="h-3.5 w-3.5" />
                    From another account
                  </button>
                </div>
              </div>
            )}

            {txType === "transfer" && (
              <div className="lg:col-span-12">
                <label
                  htmlFor="register-tx-counterparty"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  {transferDirection === "outgoing" ? "To Account" : "From Account"}
                </label>
                {transferCounterpartyAssets.length === 0 ? (
                  <p className="rounded-xl border border-amber-500/40 bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:bg-amber-950/50 dark:text-amber-200">
                    Add another asset account before recording a transfer.
                  </p>
                ) : (
                  <select
                    id="register-tx-counterparty"
                    required
                    value={counterpartyAccountId}
                    onChange={(e) => setCounterpartyAccountId(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-sky-500 focus:ring-2 focus:ring-sky-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                  >
                    <option value="">
                      {transferDirection === "outgoing"
                        ? "Select destination account..."
                        : "Select source account..."}
                    </option>
                    {transferCounterpartyAssets.map((acc) => (
                      <option key={acc.id} value={acc.id}>
                        {formatAccountLabel(acc)} ({ASSET_TYPE_LABELS[acc.account_type]} •{" "}
                        {formatCurrency(acc.balance)})
                      </option>
                    ))}
                  </select>
                )}
              </div>
            )}
          </div>

          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-12 lg:items-end">
            <div className="sm:col-span-2 lg:col-span-6">
              <label
                htmlFor="register-tx-description"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Description
              </label>
              <input
                ref={descriptionInputRef}
                id="register-tx-description"
                type="text"
                required
                maxLength={150}
                placeholder={
                  txType === "transfer"
                    ? "e.g., Savings transfer, Emergency fund contribution"
                    : txType === "credit"
                      ? "e.g., Tax refund, Rebate, Cash deposit"
                      : "e.g., Car repair, ATM withdrawal, Check #1042"
                }
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div className="lg:col-span-3">
              <label
                htmlFor="register-tx-amount"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Amount ($)
              </label>
              <input
                id="register-tx-amount"
                type="number"
                step="0.01"
                min="0.01"
                max={MAX_MONETARY_AMOUNT}
                required
                placeholder="0.00"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm tabular-nums text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div className="lg:col-span-3">
              <div className="mb-1 flex items-center justify-between">
                <label
                  htmlFor="register-tx-date"
                  className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Date
                </label>
                {postedDate !== todayIso && (
                  <button
                    type="button"
                    onClick={() => setPostedDate(todayIso)}
                    className="text-[11px] font-medium text-emerald-600 hover:underline dark:text-emerald-400"
                  >
                    Today
                  </button>
                )}
              </div>
              <input
                id="register-tx-date"
                type="date"
                required
                value={postedDate}
                onChange={(e) => setPostedDate(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3 dark:border-slate-800">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
              <div className="flex items-center gap-1.5">
                <span className="text-slate-500 dark:text-slate-400">
                  {txType === "transfer" ? `${formatAccountLabel(account)}:` : "Projected balance:"}
                </span>
                <span className="font-medium tabular-nums text-slate-500 dark:text-slate-400">
                  {formatCurrency(account.balance)}
                </span>
                <ArrowRight className="h-3 w-3 text-slate-400" />
                <span
                  className={`font-semibold tabular-nums ${
                    projectedBalance < 0
                      ? "text-rose-600 dark:text-rose-400"
                      : isCurrentAccountCredit
                        ? "text-emerald-600 dark:text-emerald-400"
                        : "text-slate-900 dark:text-white"
                  }`}
                >
                  {formatCurrency(projectedBalance)}
                </span>
              </div>

              {txType === "transfer" &&
                selectedTransferCounterparty &&
                projectedCounterpartyBalance !== null && (
                  <div className="flex items-center gap-1.5">
                    <span className="text-slate-500 dark:text-slate-400">
                      {formatAccountLabel(selectedTransferCounterparty)}:
                    </span>
                    <span className="font-medium tabular-nums text-slate-500 dark:text-slate-400">
                      {formatCurrency(selectedTransferCounterparty.balance)}
                    </span>
                    <ArrowRight className="h-3 w-3 text-slate-400" />
                    <span
                      className={`font-semibold tabular-nums ${
                        projectedCounterpartyBalance < 0
                          ? "text-rose-600 dark:text-rose-400"
                          : transferDirection === "outgoing"
                            ? "text-emerald-600 dark:text-emerald-400"
                            : "text-slate-900 dark:text-white"
                      }`}
                    >
                      {formatCurrency(projectedCounterpartyBalance)}
                    </span>
                  </div>
                )}
            </div>

            <button
              type="submit"
              disabled={
                submitting || (txType === "transfer" && transferCounterpartyAssets.length === 0)
              }
              className={`inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-xs font-semibold text-white transition disabled:opacity-60 ${
                txType === "transfer"
                  ? "bg-sky-600 hover:bg-sky-500"
                  : txType === "credit"
                    ? "bg-emerald-600 hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
                    : "bg-rose-600 hover:bg-rose-500"
              }`}
            >
              {txType === "transfer" ? (
                <ArrowLeftRight className="h-3.5 w-3.5" />
              ) : txType === "credit" ? (
                <ArrowDownLeft className="h-3.5 w-3.5" />
              ) : (
                <ArrowUpRight className="h-3.5 w-3.5" />
              )}
              {submitting
                ? "Recording..."
                : txType === "transfer"
                  ? "Add Transfer"
                  : txType === "credit"
                    ? "Add Credit"
                    : "Add Debit"}
            </button>
          </div>
        </form>
      )}

      {/* Bank Register Card */}
      <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900">
        {/* Toolbar */}
        <div className="flex flex-col gap-3 border-b border-slate-200 px-5 py-4 dark:border-slate-800 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex flex-wrap items-center gap-1.5">
              {(
                [
                  { id: "all", label: "All" },
                  { id: "credit", label: "Credits (+)" },
                  { id: "debit", label: "Debits (−)" },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setTypeFilter(tab.id)}
                  className={`rounded-full px-3 py-1 text-xs font-semibold transition ${
                    typeFilter === tab.id
                      ? "bg-slate-900 text-white dark:bg-white dark:text-slate-950"
                      : "border border-slate-200 bg-slate-50 text-slate-600 hover:bg-slate-100 dark:border-slate-800 dark:bg-slate-950 dark:text-slate-300 dark:hover:bg-slate-800"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="inline-flex rounded-lg bg-slate-100 p-0.5 dark:bg-slate-950">
              {(
                [
                  { id: "all", label: "All" },
                  { id: "one_time", label: "One-Time" },
                  { id: "recurring", label: "Recurring" },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => setRecurrenceFilter(opt.id)}
                  className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                    recurrenceFilter === opt.id
                      ? "bg-white text-slate-900 shadow-xs dark:bg-slate-800 dark:text-white"
                      : "text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 sm:w-56 sm:flex-none">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input
                type="search"
                aria-label="Filter register transactions"
                placeholder="Search description..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="w-full rounded-xl border border-slate-200 bg-slate-50 py-1.5 pl-8 pr-3 text-xs text-slate-900 outline-none focus:border-emerald-500 focus:bg-white dark:border-slate-800 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <button
              type="button"
              disabled={sorting}
              onClick={() => void handleToggleSortOrder()}
              title="Toggle chronological sort order"
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              <ArrowUpDown className="h-3.5 w-3.5" />
              {sorting
                ? "Sorting..."
                : sortOrder === "newest"
                  ? "Newest First"
                  : "Oldest First"}
            </button>

            <span className="text-xs text-slate-500 tabular-nums dark:text-slate-400">
              {displayedTransactions.length} item{displayedTransactions.length === 1 ? "" : "s"}
            </span>
          </div>
        </div>

        {/* Register Content */}
        {loading ? (
          <div className="p-12 text-center text-sm text-slate-500 dark:text-slate-400">
            Loading register entries...
          </div>
        ) : hasActiveFilters && displayedTransactions.length === 0 ? (
          <div className="p-12 text-center">
            <p className="text-sm font-semibold text-slate-700 dark:text-slate-300">
              No register entries match your filters
            </p>
            <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
              Starting balance ({formatCurrency(effectiveStartingBalance)}) is hidden while filters
              are active.
            </p>
            <button
              type="button"
              onClick={() => {
                setTypeFilter("all");
                setRecurrenceFilter("all");
                setSearchQuery("");
              }}
              className="mt-2 text-xs font-semibold text-emerald-600 hover:underline dark:text-emerald-400"
            >
              Clear filters
            </button>
          </div>
        ) : (
          <>
            {hasActiveFilters && (
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50/70 px-5 py-2 text-xs text-slate-600 dark:border-slate-800 dark:bg-slate-950/60 dark:text-slate-300">
                <span>
                  Filtered view · Starting balance (
                  <span className="font-semibold tabular-nums text-slate-900 dark:text-white">
                    {formatCurrency(effectiveStartingBalance)}
                  </span>
                  ) is hidden while filters are active.
                </span>
                <button
                  type="button"
                  onClick={() => {
                    setTypeFilter("all");
                    setRecurrenceFilter("all");
                    setSearchQuery("");
                  }}
                  className="font-semibold text-emerald-600 hover:underline dark:text-emerald-400"
                >
                  Clear filters
                </button>
              </div>
            )}

            {/* Classic Desktop / Tablet Bank Register Table */}
            <div className="hidden overflow-x-auto md:block">
              <table className="w-full border-collapse text-left text-sm">
                <thead>
                  <tr className="border-b border-slate-200 bg-slate-50/90 text-[11px] font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-800 dark:bg-slate-950/70 dark:text-slate-400">
                    <th scope="col" className="whitespace-nowrap px-5 py-3">
                      Date
                    </th>
                    <th scope="col" className="px-4 py-3">
                      Description
                    </th>
                    <th scope="col" className="whitespace-nowrap px-4 py-3 text-right">
                      Debit
                    </th>
                    <th scope="col" className="whitespace-nowrap px-4 py-3 text-right">
                      Credit
                    </th>
                    <th
                      scope="col"
                      className="whitespace-nowrap bg-slate-100/70 px-4 py-3 text-right dark:bg-slate-800/40"
                    >
                      Running Balance
                    </th>
                    <th scope="col" className="whitespace-nowrap px-5 py-3 text-right">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
                  {showStartingBalanceRow && isStartingBalanceAtTop && (
                    <tr
                      data-testid="starting-balance-row"
                      className="bg-slate-50/90 dark:bg-slate-950/60"
                    >
                      <td className="whitespace-nowrap px-5 py-3.5 text-xs font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500">
                        Start
                      </td>
                      <td className="px-4 py-3.5">
                        <div className="flex items-start gap-2.5">
                          <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-slate-200/80 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                            <Flag className="h-3.5 w-3.5" />
                          </div>
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-semibold text-slate-900 dark:text-white">
                                Starting Balance
                              </span>
                              <span className="rounded-md bg-slate-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                                Opening Balance
                              </span>
                            </div>
                            <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                              {transactions.length === 0
                                ? "Initial account balance before recorded transactions"
                                : "Balance immediately prior to oldest recorded transaction"}
                            </p>
                          </div>
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-4 py-3.5 text-right text-slate-300 dark:text-slate-700">
                        —
                      </td>
                      <td className="whitespace-nowrap px-4 py-3.5 text-right text-slate-300 dark:text-slate-700">
                        —
                      </td>
                      <td className="whitespace-nowrap bg-slate-100/70 px-4 py-3.5 text-right font-bold tabular-nums dark:bg-slate-800/40">
                        <span
                          className={
                            effectiveStartingBalance < 0
                              ? "text-rose-600 dark:text-rose-400"
                              : "text-slate-900 dark:text-white"
                          }
                        >
                          {formatCurrency(effectiveStartingBalance)}
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-5 py-3.5 text-right text-xs text-slate-400 dark:text-slate-500">
                        —
                      </td>
                    </tr>
                  )}
                  {displayedTransactions.map((tx) => {
                    const isCredit = tx.transaction_type === "credit";
                    const isTransfer = tx.flow_type === "transfer";
                    const isReversalEntry = tx.reversed_entry_id != null;
                    const isEditOrReverseDisabled = tx.is_reversed || isReversalEntry;
                    const counterpartLabel = getCounterpartLabel(tx);

                    return (
                      <tr
                        key={tx.id}
                        className={`transition hover:bg-slate-50/90 dark:hover:bg-slate-800/40 ${
                          tx.is_reversed ? "opacity-65" : ""
                        }`}
                      >
                        <td className="whitespace-nowrap px-5 py-3.5 text-xs font-medium tabular-nums text-slate-600 dark:text-slate-300">
                          {formatDate(tx.posted_date)}
                        </td>

                        <td className="px-4 py-3.5">
                          <div className="flex items-start gap-2.5">
                            <div
                              className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${
                                isTransfer
                                  ? "bg-sky-500/15 text-sky-600 dark:text-sky-400"
                                  : isCredit
                                    ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                                    : "bg-rose-500/15 text-rose-600 dark:text-rose-400"
                              }`}
                            >
                              {isTransfer ? (
                                <ArrowLeftRight className="h-3.5 w-3.5" />
                              ) : isCredit ? (
                                <ArrowDownLeft className="h-3.5 w-3.5" />
                              ) : (
                                <ArrowUpRight className="h-3.5 w-3.5" />
                              )}
                            </div>

                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span
                                  className={`font-semibold text-slate-900 dark:text-white ${
                                    tx.is_reversed ? "line-through" : ""
                                  }`}
                                >
                                  {tx.description}
                                </span>
                                {tx.is_recurring ? (
                                  <span className="inline-flex items-center gap-1 rounded-md bg-indigo-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700 dark:text-indigo-300">
                                    <Repeat className="h-2.5 w-2.5" />
                                    Recurring
                                  </span>
                                ) : !isReversalEntry ? (
                                  <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                                    One-Time
                                  </span>
                                ) : null}
                                {tx.is_reversed && (
                                  <span className="rounded-md bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-300">
                                    Reversed
                                  </span>
                                )}
                                {isReversalEntry && (
                                  <span className="rounded-md bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                                    Reversal
                                  </span>
                                )}
                              </div>
                              {counterpartLabel && (
                                <p className="mt-0.5 text-[11px] font-medium text-sky-700 dark:text-sky-300">
                                  Transfer · {counterpartLabel}
                                </p>
                              )}
                            </div>
                          </div>
                        </td>

                        <td className="whitespace-nowrap px-4 py-3.5 text-right font-semibold tabular-nums">
                          {!isCredit ? (
                            <span
                              className={
                                tx.is_reversed
                                  ? "text-slate-400 line-through dark:text-slate-500"
                                  : "text-rose-600 dark:text-rose-400"
                              }
                            >
                              {formatCurrency(tx.amount)}
                            </span>
                          ) : (
                            <span className="text-slate-300 dark:text-slate-700">—</span>
                          )}
                        </td>

                        <td className="whitespace-nowrap px-4 py-3.5 text-right font-semibold tabular-nums">
                          {isCredit ? (
                            <span
                              className={
                                tx.is_reversed
                                  ? "text-slate-400 line-through dark:text-slate-500"
                                  : "text-emerald-600 dark:text-emerald-400"
                              }
                            >
                              {formatCurrency(tx.amount)}
                            </span>
                          ) : (
                            <span className="text-slate-300 dark:text-slate-700">—</span>
                          )}
                        </td>

                        <td className="whitespace-nowrap bg-slate-50/70 px-4 py-3.5 text-right font-bold tabular-nums dark:bg-slate-800/30">
                          <span
                            className={
                              tx.running_balance < 0
                                ? "text-rose-600 dark:text-rose-400"
                                : "text-slate-900 dark:text-white"
                            }
                          >
                            {formatCurrency(tx.running_balance)}
                          </span>
                        </td>

                        <td className="whitespace-nowrap px-5 py-3.5 text-right">
                          {canWrite && (
                            <div className="inline-flex items-center justify-end gap-1">
                              <button
                                type="button"
                                disabled={isEditOrReverseDisabled}
                                onClick={() => setEditingEntry(toLedgerEntry(tx))}
                                aria-label={`Edit ${tx.description}`}
                                title={
                                  tx.is_reversed
                                    ? "Cannot edit a reversed entry"
                                    : isReversalEntry
                                      ? "Cannot edit a reversal entry"
                                      : "Edit transaction"
                                }
                                className="rounded-lg border border-slate-200 p-1.5 text-slate-600 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800"
                              >
                                <Edit3 className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                disabled={isEditOrReverseDisabled}
                                onClick={() => {
                                  setReverseTarget(tx);
                                  setReverseDate(toIsoDate());
                                  setReverseError(null);
                                }}
                                aria-label={`Reverse ${tx.description}`}
                                title={
                                  tx.is_reversed
                                    ? "Already reversed"
                                    : isReversalEntry
                                      ? "Cannot reverse a reversal entry"
                                      : "Reverse transaction"
                                }
                                className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-1.5 text-amber-700 transition hover:bg-amber-500/20 disabled:cursor-not-allowed disabled:opacity-40 dark:text-amber-300"
                              >
                                <RotateCcw className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                onClick={() => setDeleteTarget(tx)}
                                aria-label={`Delete ${tx.description}`}
                                title="Delete transaction"
                                className="rounded-lg border border-rose-200 p-1.5 text-rose-600 transition hover:bg-rose-50 dark:border-rose-500/30 dark:text-rose-400 dark:hover:bg-rose-950/60"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  {showStartingBalanceRow && !isStartingBalanceAtTop && (
                    <tr
                      data-testid="starting-balance-row"
                      className="bg-slate-50/90 dark:bg-slate-950/60"
                    >
                      <td className="whitespace-nowrap px-5 py-3.5 text-xs font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500">
                        Start
                      </td>
                      <td className="px-4 py-3.5">
                        <div className="flex items-start gap-2.5">
                          <div className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-slate-200/80 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                            <Flag className="h-3.5 w-3.5" />
                          </div>
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-semibold text-slate-900 dark:text-white">
                                Starting Balance
                              </span>
                              <span className="rounded-md bg-slate-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                                Opening Balance
                              </span>
                            </div>
                            <p className="mt-0.5 text-[11px] text-slate-500 dark:text-slate-400">
                              {transactions.length === 0
                                ? "Initial account balance before recorded transactions"
                                : "Balance immediately prior to oldest recorded transaction"}
                            </p>
                          </div>
                        </div>
                      </td>
                      <td className="whitespace-nowrap px-4 py-3.5 text-right text-slate-300 dark:text-slate-700">
                        —
                      </td>
                      <td className="whitespace-nowrap px-4 py-3.5 text-right text-slate-300 dark:text-slate-700">
                        —
                      </td>
                      <td className="whitespace-nowrap bg-slate-100/70 px-4 py-3.5 text-right font-bold tabular-nums dark:bg-slate-800/40">
                        <span
                          className={
                            effectiveStartingBalance < 0
                              ? "text-rose-600 dark:text-rose-400"
                              : "text-slate-900 dark:text-white"
                          }
                        >
                          {formatCurrency(effectiveStartingBalance)}
                        </span>
                      </td>
                      <td className="whitespace-nowrap px-5 py-3.5 text-right text-xs text-slate-400 dark:text-slate-500">
                        —
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            {/* Responsive Mobile Register Cards */}
            <ul className="divide-y divide-slate-200 md:hidden dark:divide-slate-800">
              {showStartingBalanceRow && isStartingBalanceAtTop && (
                <li
                  data-testid="starting-balance-row-mobile"
                  className="bg-slate-50/90 p-4 dark:bg-slate-950/60"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500">
                        Start
                      </p>
                      <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                        <Flag className="h-3.5 w-3.5 text-slate-500 dark:text-slate-400" />
                        <p className="text-sm font-semibold text-slate-900 dark:text-white">
                          Starting Balance
                        </p>
                        <span className="rounded-md bg-slate-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                          Opening Balance
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                        {transactions.length === 0
                          ? "Initial account balance before recorded transactions"
                          : "Balance immediately prior to oldest recorded transaction"}
                      </p>
                    </div>
                    <div className="shrink-0 text-right">
                      <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                        Balance
                      </p>
                      <p
                        className={`mt-0.5 text-sm font-bold tabular-nums ${
                          effectiveStartingBalance < 0
                            ? "text-rose-600 dark:text-rose-400"
                            : "text-slate-900 dark:text-white"
                        }`}
                      >
                        {formatCurrency(effectiveStartingBalance)}
                      </p>
                    </div>
                  </div>
                </li>
              )}
              {displayedTransactions.map((tx) => {
                const isCredit = tx.transaction_type === "credit";
                const isTransfer = tx.flow_type === "transfer";
                const isReversalEntry = tx.reversed_entry_id != null;
                const isEditOrReverseDisabled = tx.is_reversed || isReversalEntry;
                const counterpartLabel = getCounterpartLabel(tx);

                return (
                  <li
                    key={tx.id}
                    className={`space-y-3 p-4 ${tx.is_reversed ? "opacity-65" : ""}`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                          {formatDate(tx.posted_date)}
                        </p>
                        <p
                          className={`mt-0.5 text-sm font-semibold text-slate-900 dark:text-white ${
                            tx.is_reversed ? "line-through" : ""
                          }`}
                        >
                          {tx.description}
                        </p>
                        <div className="mt-1 flex flex-wrap items-center gap-1.5">
                          <span
                            className={`rounded-md px-1.5 py-0.5 text-[10px] font-semibold ${
                              isCredit
                                ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                                : "bg-rose-500/15 text-rose-700 dark:text-rose-300"
                            }`}
                          >
                            {isCredit ? "Credit" : "Debit"}
                          </span>
                          {tx.is_recurring ? (
                            <span className="inline-flex items-center gap-1 rounded-md bg-indigo-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-700 dark:text-indigo-300">
                              <Repeat className="h-2.5 w-2.5" />
                              Recurring
                            </span>
                          ) : !isReversalEntry ? (
                            <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                              One-Time
                            </span>
                          ) : null}
                          {tx.is_reversed && (
                            <span className="rounded-md bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-700 dark:text-amber-300">
                              Reversed
                            </span>
                          )}
                          {isReversalEntry && (
                            <span className="rounded-md bg-slate-200 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                              Reversal
                            </span>
                          )}
                          {isTransfer && counterpartLabel && (
                            <span className="rounded-md bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-700 dark:text-sky-300">
                              {counterpartLabel}
                            </span>
                          )}
                        </div>
                      </div>

                      <div className="shrink-0 text-right">
                        <p
                          className={`text-sm font-bold tabular-nums ${
                            tx.is_reversed
                              ? "text-slate-400 line-through dark:text-slate-500"
                              : isCredit
                                ? "text-emerald-600 dark:text-emerald-400"
                                : "text-rose-600 dark:text-rose-400"
                          }`}
                        >
                          {isCredit ? "+" : "−"}
                          {formatCurrency(tx.amount)}
                        </p>
                        <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                          Bal:{" "}
                          <span
                            className={`font-semibold tabular-nums ${
                              tx.running_balance < 0
                                ? "text-rose-600 dark:text-rose-400"
                                : "text-slate-900 dark:text-white"
                            }`}
                          >
                            {formatCurrency(tx.running_balance)}
                          </span>
                        </p>
                      </div>
                    </div>

                    {canWrite && (
                      <div className="flex justify-end gap-1.5">
                        <button
                          type="button"
                          disabled={isEditOrReverseDisabled}
                          onClick={() => setEditingEntry(toLedgerEntry(tx))}
                          aria-label={`Edit ${tx.description}`}
                          className="rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-600 disabled:opacity-40 dark:border-slate-700 dark:text-slate-300"
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          disabled={isEditOrReverseDisabled}
                          onClick={() => {
                            setReverseTarget(tx);
                            setReverseDate(toIsoDate());
                            setReverseError(null);
                          }}
                          aria-label={`Reverse ${tx.description}`}
                          className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-xs font-medium text-amber-700 disabled:opacity-40 dark:text-amber-300"
                        >
                          Reverse
                        </button>
                        <button
                          type="button"
                          onClick={() => setDeleteTarget(tx)}
                          aria-label={`Delete ${tx.description}`}
                          className="rounded-lg border border-rose-200 px-2.5 py-1 text-xs font-medium text-rose-600 dark:border-rose-500/30 dark:text-rose-400"
                        >
                          Delete
                        </button>
                      </div>
                    )}
                  </li>
                );
              })}
              {showStartingBalanceRow && !isStartingBalanceAtTop && (
                <li
                  data-testid="starting-balance-row-mobile"
                  className="bg-slate-50/90 p-4 dark:bg-slate-950/60"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500">
                        Start
                      </p>
                      <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                        <Flag className="h-3.5 w-3.5 text-slate-500 dark:text-slate-400" />
                        <p className="text-sm font-semibold text-slate-900 dark:text-white">
                          Starting Balance
                        </p>
                        <span className="rounded-md bg-slate-200/80 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                          Opening Balance
                        </span>
                      </div>
                      <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                        {transactions.length === 0
                          ? "Initial account balance before recorded transactions"
                          : "Balance immediately prior to oldest recorded transaction"}
                      </p>
                    </div>
                    <div className="shrink-0 text-right">
                      <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                        Balance
                      </p>
                      <p
                        className={`mt-0.5 text-sm font-bold tabular-nums ${
                          effectiveStartingBalance < 0
                            ? "text-rose-600 dark:text-rose-400"
                            : "text-slate-900 dark:text-white"
                        }`}
                      >
                        {formatCurrency(effectiveStartingBalance)}
                      </p>
                    </div>
                  </div>
                </li>
              )}
            </ul>

            {transactions.length === 0 && (
              <div className="border-t border-slate-200 bg-slate-50/40 px-6 py-6 text-center dark:border-slate-800 dark:bg-slate-950/30">
                <p className="text-xs font-medium text-slate-600 dark:text-slate-300">
                  No transactions recorded yet for {formatAccountLabel(account)}. Record a debit or
                  credit above, or post a scheduled cashflow to populate this register.
                </p>
                {canWrite && !showAddForm && (
                  <button
                    type="button"
                    onClick={() => setShowAddForm(true)}
                    className="mt-3 inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-500 dark:bg-emerald-500 dark:text-slate-950"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    Add First Transaction
                  </button>
                )}
              </div>
            )}

            {hasMore && (
              <div className="border-t border-slate-200 p-4 text-center dark:border-slate-800">
                <button
                  type="button"
                  disabled={loadingMore}
                  onClick={() => void handleLoadMore()}
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:bg-slate-700"
                >
                  {loadingMore
                    ? loadedSortOrder === "oldest"
                      ? "Loading newer transactions..."
                      : "Loading older transactions..."
                    : loadedSortOrder === "oldest"
                      ? "Load Newer Transactions"
                      : "Load Older Transactions"}
                </button>
                {!hasActiveFilters && sortOrder === "newest" && (
                  <p className="mt-1.5 text-[11px] text-slate-500 dark:text-slate-400">
                    Load all older transactions to display the starting balance at the start of
                    history.
                  </p>
                )}
              </div>
            )}
          </>
        )}
      </section>

      {/* Import CSV Transactions Modal */}
      {showImportCsvModal && (
        <ImportTransactionsCsvModal
          account={account}
          onClose={() => setShowImportCsvModal(false)}
          onImported={handleCsvImported}
        />
      )}

      {/* Edit Transaction Modal */}
      {editingEntry && (
        <EditLedgerEntryModal
          entry={editingEntry}
          assets={assets}
          debts={debts}
          onClose={() => setEditingEntry(null)}
          onSuccess={(updated) => {
            setEditingEntry(null);
            setStatusMsg(
              `Updated transaction "${updated.title}" (${formatCurrency(updated.amount)}) and recalculated running balances.`
            );
            void loadRegister({ preserveMessages: true, sort: sortOrder });
          }}
        />
      )}

      {/* Reverse Confirmation Modal */}
      {reverseTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="reverse-register-tx-title"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-4 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-500/15 text-amber-600 dark:text-amber-400">
                  <RotateCcw className="h-4 w-4" />
                </div>
                <h3
                  id="reverse-register-tx-title"
                  className="text-lg font-semibold text-slate-900 dark:text-white"
                >
                  Reverse Transaction
                </h3>
              </div>
              <button
                type="button"
                onClick={() => {
                  setReverseTarget(null);
                  setReverseError(null);
                }}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {reverseError && (
              <div
                role="alert"
                aria-live="assertive"
                className="mb-4 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700 dark:bg-rose-950/60 dark:text-rose-200"
              >
                {reverseError}
              </div>
            )}

            <div className="mb-4 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm dark:border-slate-800 dark:bg-slate-950/60">
              <p className="font-semibold text-slate-900 dark:text-white">
                {reverseTarget.description}
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                {reverseTarget.transaction_type === "credit" ? "Credit" : "Debit"} •{" "}
                {formatCurrency(reverseTarget.amount)} • {formatDate(reverseTarget.posted_date)}
              </p>
            </div>

            <p className="mb-4 text-xs text-slate-600 dark:text-slate-300">
              Reversing marks this entry as <strong>Reversed</strong>, inserts a compensating
              reversal row, and restores affected balances.
            </p>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                void handleConfirmReverse();
              }}
            >
              <div className="mb-5">
                <label
                  htmlFor="reverse-register-tx-date"
                  className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  Reversal Date
                </label>
                <input
                  id="reverse-register-tx-date"
                  type="date"
                  required
                  value={reverseDate}
                  onChange={(e) => {
                    setReverseDate(e.target.value);
                    setReverseError(null);
                  }}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
              </div>

              <div className="flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setReverseTarget(null);
                    setReverseError(null);
                  }}
                  className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={reversing}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-amber-600 px-4 py-2 text-sm font-semibold text-white hover:bg-amber-500 disabled:opacity-60 dark:bg-amber-500 dark:text-slate-950 dark:hover:bg-amber-400"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  {reversing ? "Reversing..." : "Confirm Reversal"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Delete Confirmation Modal */}
      {deleteTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/70 p-4 backdrop-blur-xs"
          role="dialog"
          aria-modal="true"
          aria-labelledby="delete-register-tx-title"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-800 dark:bg-slate-900">
            <div className="mb-4 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-rose-500/15 text-rose-600 dark:text-rose-400">
                  <Trash2 className="h-4 w-4" />
                </div>
                <h3
                  id="delete-register-tx-title"
                  className="text-lg font-semibold text-slate-900 dark:text-white"
                >
                  Delete Transaction
                </h3>
              </div>
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                aria-label="Close modal"
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mb-4 rounded-xl border border-slate-200 bg-slate-50 p-3.5 text-sm dark:border-slate-800 dark:bg-slate-950/60">
              <p className="font-semibold text-slate-900 dark:text-white">
                {deleteTarget.description}
              </p>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
                {deleteTarget.transaction_type === "credit" ? "Credit" : "Debit"} •{" "}
                {formatCurrency(deleteTarget.amount)} • {formatDate(deleteTarget.posted_date)}
              </p>
            </div>

            <p className="mb-5 text-xs text-slate-600 dark:text-slate-300">
              {deleteTarget.is_reversed || deleteTarget.reversed_entry_id != null
                ? "This entry's balance impact was already reversed. Deleting it removes the record without altering current balances."
                : "Deleting this transaction permanently removes it from the register and atomically reverses its impact on account balances."}
            </p>

            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                className="rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={() => void handleConfirmDelete()}
                className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-4 py-2 text-sm font-semibold text-white hover:bg-rose-500 disabled:opacity-60"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {deleting ? "Deleting..." : "Delete Transaction"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
