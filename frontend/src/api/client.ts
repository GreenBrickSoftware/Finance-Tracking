import type {
  AiAssistantSettingsResponse,
  AiAssistantSettingsUpdate,
  AiAssistantStatusResponse,
  ApiTokenCreateRequest,
  ApiTokenCreateResponse,
  ApiTokenResponse,
  AssetAccountCreate,
  AssistantAskRequest,
  AssistantAskResponse,
  AssetAccountResponse,
  AssetAccountUpdate,
  AuditLogListResponse,
  AuthConfigResponse,
  BackupRestoreRequest,
  BackupRestoreResponse,
  BankAccountTransactionCreate,
  BankAccountTransactionCreateResponse,
  BankAccountTransactionListResponse,
  BankTransactionImportRequest,
  BankTransactionImportResponse,
  BankTransactionType,
  CashflowExecuteRequest,
  CashflowExecuteResponse,
  CashflowForecastDefaultsResponse,
  CashflowForecastDefaultsUpdate,
  CashflowForecastResponse,
  CashflowLedgerCreate,
  CashflowLedgerResponse,
  CashflowLedgerReverseRequest,
  CashflowLedgerReverseResponse,
  CashflowLedgerUpdate,
  CashflowType,
  DashboardSummaryResponse,
  DebtAccountCreate,
  DebtAccountResponse,
  DebtAccountUpdate,
  DebtPaymentCreate,
  DebtPaymentResponse,
  DebtPaymentUpdate,
  DebtReconcileRequest,
  DebtReconcileResponse,
  DebtSummaryResponse,
  EmailNotificationRunRequest,
  EmailNotificationRunResponse,
  EmailNotificationSettingsResponse,
  EmailNotificationSettingsUpdate,
  EmailNotificationTestRequest,
  EmailNotificationTestResponse,
  HealthResponse,
  HistoricalReportResponse,
  InAppNotificationListResponse,
  InAppNotificationResponse,
  MessageResponse,
  PasswordChangeRequest,
  PayoffComparisonResponse,
  PayoffPlanComparisonResponse,
  PayoffPlanResponse,
  PayoffPlanUpsertRequest,
  PayoffSimulationRequest,
  ScheduledCashflowCreate,
  ScheduledCashflowResponse,
  ScheduledCashflowUpdate,
  ScheduledDebtChargeCreate,
  ScheduledDebtChargeResponse,
  ScheduledDebtChargeUpdate,
  UserLoginRequest,
  UserRegisterRequest,
  UserResponse,
  WorkspaceInviteAcceptRequest,
  WorkspaceInviteCreateRequest,
  WorkspaceInviteCreateResponse,
  WorkspaceInvitePublicResponse,
  WorkspaceInviteResponse,
  WorkspaceMemberCreateRequest,
  WorkspaceMemberUpdateRequest,
} from "../types/api";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

interface FastApiValidationItem {
  loc?: Array<string | number>;
  msg?: string;
}

function extractErrorMessage(body: unknown, fallback: string): string {
  if (!body || typeof body !== "object") {
    return fallback;
  }
  const detail = (body as { detail?: unknown }).detail;
  if (typeof detail === "string" && detail.trim()) {
    return detail;
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const messages = (detail as FastApiValidationItem[])
      .map((item) => {
        const field =
          Array.isArray(item.loc) && item.loc.length > 0
            ? String(item.loc[item.loc.length - 1])
            : "";
        if (field && item.msg) return `${field}: ${item.msg}`;
        return item.msg ?? "";
      })
      .filter(Boolean);
    if (messages.length > 0) {
      return messages.join("; ");
    }
  }
  return fallback;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: HeadersInit = {
    ...(init?.body !== undefined ? { "Content-Type": "application/json" } : {}),
    ...(init?.headers ?? {}),
  };

  const response = await fetch(path, {
    cache: "no-store",
    ...init,
    credentials: "include",
    headers,
  });

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const body = (await response.json()) as unknown;
      message = extractErrorMessage(body, message);
    } catch {
      // Ignore JSON parse error for non-JSON error responses.
    }
    throw new ApiError(response.status, message);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const text = await response.text();
  if (!text) {
    return undefined as T;
  }
  return JSON.parse(text) as T;
}

function buildQuery(params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

export const api = {
  // System & Auth
  getHealth: () => requestJson<HealthResponse>("/health"),
  getAuthConfig: () => requestJson<AuthConfigResponse>("/api/auth/config"),
  register: (payload: UserRegisterRequest) =>
    requestJson<UserResponse>("/api/auth/register", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  login: (payload: UserLoginRequest) =>
    requestJson<UserResponse>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  logout: () =>
    requestJson<MessageResponse>("/api/auth/logout", {
      method: "POST",
    }),
  getMe: () => requestJson<UserResponse>("/api/auth/me"),
  getPublicInvite: (token: string) =>
    requestJson<WorkspaceInvitePublicResponse>(`/api/auth/invites/${encodeURIComponent(token)}`),
  acceptInvite: (token: string, payload: WorkspaceInviteAcceptRequest) =>
    requestJson<UserResponse>(`/api/auth/invites/${encodeURIComponent(token)}/accept`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Workspace Members & Invites (Owner only)
  listWorkspaceMembers: () => requestJson<UserResponse[]>("/api/users/members"),
  createWorkspaceMember: (payload: WorkspaceMemberCreateRequest) =>
    requestJson<UserResponse>("/api/users/members", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateWorkspaceMember: (memberId: number, payload: WorkspaceMemberUpdateRequest) =>
    requestJson<UserResponse>(`/api/users/members/${memberId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteWorkspaceMember: (memberId: number) =>
    requestJson<MessageResponse>(`/api/users/members/${memberId}`, {
      method: "DELETE",
    }),
  listWorkspaceInvites: () => requestJson<WorkspaceInviteResponse[]>("/api/users/invites"),
  createWorkspaceInvite: (payload: WorkspaceInviteCreateRequest) =>
    requestJson<WorkspaceInviteCreateResponse>("/api/users/invites", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  revokeWorkspaceInvite: (inviteId: number) =>
    requestJson<MessageResponse>(`/api/users/invites/${inviteId}`, {
      method: "DELETE",
    }),

  // User Settings & Data Export
  updatePassword: (payload: PasswordChangeRequest) =>
    requestJson<MessageResponse>("/api/users/password", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteAccount: () =>
    requestJson<MessageResponse>("/api/users/me", {
      method: "DELETE",
    }),
  restoreBackup: (payload: BackupRestoreRequest) =>
    requestJson<BackupRestoreResponse>("/api/users/me/restore", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getExportUrl: (format: "json" | "csv") => `/api/users/export?format=${format}`,
  downloadExport: async (format: "json" | "csv"): Promise<void> => {
    const response = await fetch(`/api/users/export?format=${format}`, {
      method: "GET",
      credentials: "include",
      cache: "no-store",
    });
    if (!response.ok) {
      let message = `Export failed (${response.status})`;
      try {
        const body = (await response.json()) as unknown;
        message = extractErrorMessage(body, message);
      } catch {
        // Ignore parse failure
      }
      throw new ApiError(response.status, message);
    }
    const blob = await response.blob();
    const url = window.URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    const timestamp = new Date().toISOString().slice(0, 10);
    link.download = `debt-cashflow-export-${timestamp}.${format}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.URL.revokeObjectURL(url);
  },

  // Debts & Payments
  listDebts: (includeInactive = false, options?: { signal?: AbortSignal }) =>
    requestJson<DebtAccountResponse[]>(
      `/api/debts${buildQuery({ include_inactive: includeInactive })}`,
      options?.signal ? { signal: options.signal } : undefined
    ),
  createDebt: (payload: DebtAccountCreate) =>
    requestJson<DebtAccountResponse>("/api/debts", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getDebt: (debtId: number) => requestJson<DebtAccountResponse>(`/api/debts/${debtId}`),
  updateDebt: (debtId: number, payload: DebtAccountUpdate) =>
    requestJson<DebtAccountResponse>(`/api/debts/${debtId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteDebt: (debtId: number) =>
    requestJson<MessageResponse | void>(`/api/debts/${debtId}`, {
      method: "DELETE",
    }),
  listDebtPayments: (debtId: number) =>
    requestJson<DebtPaymentResponse[]>(`/api/debts/${debtId}/payments`),
  createDebtPayment: (debtId: number, payload: DebtPaymentCreate) =>
    requestJson<DebtPaymentResponse>(`/api/debts/${debtId}/payments`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getPayment: (paymentId: number) =>
    requestJson<DebtPaymentResponse>(`/api/payments/${paymentId}`),
  updatePayment: (paymentId: number, payload: DebtPaymentUpdate) =>
    requestJson<DebtPaymentResponse>(`/api/payments/${paymentId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deletePayment: (paymentId: number) =>
    requestJson<MessageResponse | void>(`/api/payments/${paymentId}`, {
      method: "DELETE",
    }),
  listDebtCharges: (includeInactive = true, debtAccountId?: number) =>
    requestJson<ScheduledDebtChargeResponse[]>(
      `/api/debt-charges${buildQuery({
        include_inactive: includeInactive,
        debt_account_id: debtAccountId,
      })}`
    ),
  listDebtAccountCharges: (debtId: number, includeInactive = true) =>
    requestJson<ScheduledDebtChargeResponse[]>(
      `/api/debts/${debtId}/charges${buildQuery({ include_inactive: includeInactive })}`
    ),
  createDebtCharge: (debtId: number, payload: ScheduledDebtChargeCreate) =>
    requestJson<ScheduledDebtChargeResponse>(`/api/debts/${debtId}/charges`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateDebtCharge: (chargeId: number, payload: ScheduledDebtChargeUpdate) =>
    requestJson<ScheduledDebtChargeResponse>(`/api/debt-charges/${chargeId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteDebtCharge: (chargeId: number) =>
    requestJson<MessageResponse | void>(`/api/debt-charges/${chargeId}`, {
      method: "DELETE",
    }),
  reconcileDebt: (debtId: number, payload: DebtReconcileRequest) =>
    requestJson<DebtReconcileResponse>(`/api/debts/${debtId}/reconcile`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Asset Accounts (Checking, Savings, Investments, Property)
  listAssets: (options?: { signal?: AbortSignal }) =>
    requestJson<AssetAccountResponse[]>(
      "/api/assets",
      options?.signal ? { signal: options.signal } : undefined
    ),
  createAsset: (payload: AssetAccountCreate) =>
    requestJson<AssetAccountResponse>("/api/assets", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getAsset: (assetId: number, options?: { signal?: AbortSignal }) =>
    requestJson<AssetAccountResponse>(
      `/api/assets/${assetId}`,
      options?.signal ? { signal: options.signal } : undefined
    ),
  updateAsset: (assetId: number, payload: AssetAccountUpdate) =>
    requestJson<AssetAccountResponse>(`/api/assets/${assetId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteAsset: (assetId: number) =>
    requestJson<MessageResponse | void>(`/api/assets/${assetId}`, {
      method: "DELETE",
    }),
  listAssetTransactions: (
    assetId: number,
    params?: {
      transaction_type?: BankTransactionType;
      is_recurring?: boolean;
      sort?: "newest" | "oldest";
      limit?: number;
      offset?: number;
    },
    options?: { signal?: AbortSignal }
  ) =>
    requestJson<BankAccountTransactionListResponse>(
      `/api/assets/${assetId}/transactions${buildQuery({
        transaction_type: params?.transaction_type,
        is_recurring: params?.is_recurring,
        sort: params?.sort,
        limit: params?.limit ?? 100,
        offset: params?.offset,
      })}`,
      options?.signal ? { signal: options.signal } : undefined
    ),
  createAssetTransaction: (assetId: number, payload: BankAccountTransactionCreate) =>
    requestJson<BankAccountTransactionCreateResponse>(`/api/assets/${assetId}/transactions`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  importAssetTransactions: (assetId: number, payload: BankTransactionImportRequest) =>
    requestJson<BankTransactionImportResponse>(`/api/assets/${assetId}/transactions/import`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Scheduled Cashflows & Ledger
  listCashflows: (includeInactive = false) =>
    requestJson<ScheduledCashflowResponse[]>(
      `/api/cashflows${buildQuery({ include_inactive: includeInactive })}`
    ),
  createCashflow: (payload: ScheduledCashflowCreate) =>
    requestJson<ScheduledCashflowResponse>("/api/cashflows", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getCashflow: (cashflowId: number) =>
    requestJson<ScheduledCashflowResponse>(`/api/cashflows/${cashflowId}`),
  updateCashflow: (cashflowId: number, payload: ScheduledCashflowUpdate) =>
    requestJson<ScheduledCashflowResponse>(`/api/cashflows/${cashflowId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteCashflow: (cashflowId: number) =>
    requestJson<MessageResponse | void>(`/api/cashflows/${cashflowId}`, {
      method: "DELETE",
    }),
  executeCashflow: (cashflowId: number, payload?: CashflowExecuteRequest) =>
    requestJson<CashflowExecuteResponse>(`/api/cashflows/${cashflowId}/execute`, {
      method: "POST",
      body: payload ? JSON.stringify(payload) : JSON.stringify({}),
    }),
  listCashflowLedger: (params?: {
    asset_account_id?: number;
    flow_type?: CashflowType;
    is_recurring?: boolean;
    limit?: number;
  }) =>
    requestJson<CashflowLedgerResponse[]>(
      `/api/cashflows/ledger${buildQuery({
        asset_account_id: params?.asset_account_id,
        flow_type: params?.flow_type,
        is_recurring: params?.is_recurring,
        limit: params?.limit ?? 50,
      })}`
    ),
  createLedgerEntry: (payload: CashflowLedgerCreate) =>
    requestJson<CashflowLedgerResponse>("/api/cashflows/ledger", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateLedgerEntry: (ledgerId: number, payload: CashflowLedgerUpdate) =>
    requestJson<CashflowLedgerResponse>(`/api/cashflows/ledger/${ledgerId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  reverseLedgerEntry: (ledgerId: number, payload?: CashflowLedgerReverseRequest) =>
    requestJson<CashflowLedgerReverseResponse>(`/api/cashflows/ledger/${ledgerId}/reverse`, {
      method: "POST",
      body: payload ? JSON.stringify(payload) : JSON.stringify({}),
    }),
  deleteLedgerEntry: (ledgerId: number) =>
    requestJson<MessageResponse>(`/api/cashflows/ledger/${ledgerId}`, {
      method: "DELETE",
    }),

  // Analytics, Dashboard & Cashflow Forecast
  getDebtSummary: () => requestJson<DebtSummaryResponse>("/api/analytics/debt-summary"),
  simulatePayoff: (payload: PayoffSimulationRequest) =>
    requestJson<PayoffComparisonResponse>("/api/analytics/payoff-simulation", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getPayoffPlan: () => requestJson<PayoffPlanResponse | null>("/api/analytics/payoff-plan"),
  savePayoffPlan: (payload: PayoffPlanUpsertRequest) =>
    requestJson<PayoffPlanResponse>("/api/analytics/payoff-plan", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deletePayoffPlan: () =>
    requestJson<MessageResponse>("/api/analytics/payoff-plan", {
      method: "DELETE",
    }),
  getPayoffPlanComparison: (asOfDate?: string | null) =>
    requestJson<PayoffPlanComparisonResponse>(
      `/api/analytics/payoff-plan/comparison${buildQuery({
        as_of_date: asOfDate ?? undefined,
      })}`
    ),
  getDashboard: () => requestJson<DashboardSummaryResponse>("/api/analytics/dashboard"),
  getCashflowForecast: (days: 30 | 60 | 90 = 90, assetAccountId?: number | null) =>
    requestJson<CashflowForecastResponse>(
      `/api/analytics/cashflow-forecast${buildQuery({
        days,
        asset_account_id: assetAccountId ?? undefined,
      })}`
    ),
  getCashflowForecastDefaults: () =>
    requestJson<CashflowForecastDefaultsResponse>("/api/analytics/cashflow-forecast/defaults"),
  saveCashflowForecastDefaults: (payload: CashflowForecastDefaultsUpdate) =>
    requestJson<CashflowForecastDefaultsResponse>("/api/analytics/cashflow-forecast/defaults", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  getHistoricalReport: (params?: { from_month?: string; to_month?: string }) =>
    requestJson<HistoricalReportResponse>(
      `/api/analytics/reports/history${buildQuery({
        from_month: params?.from_month,
        to_month: params?.to_month,
      })}`
    ),

  // Household Audit Trail (Owner only)
  listAuditLogs: (params?: {
    limit?: number;
    offset?: number;
    action?: string;
    entity_type?: string;
    search?: string;
  }) =>
    requestJson<AuditLogListResponse>(
      `/api/audit-logs${buildQuery({
        limit: params?.limit,
        offset: params?.offset,
        action: params?.action,
        entity_type: params?.entity_type,
        search: params?.search,
      })}`
    ),

  // In-App Notification Center
  listInAppNotifications: (params?: { unread_only?: boolean; limit?: number }) =>
    requestJson<InAppNotificationListResponse>(
      `/api/notifications/in-app${buildQuery({
        unread_only: params?.unread_only,
        limit: params?.limit,
      })}`
    ),
  refreshInAppNotifications: () =>
    requestJson<InAppNotificationListResponse>("/api/notifications/in-app/refresh", {
      method: "POST",
    }),
  markInAppNotificationRead: (notificationId: number) =>
    requestJson<InAppNotificationResponse>(`/api/notifications/in-app/${notificationId}/read`, {
      method: "POST",
    }),
  markAllInAppNotificationsRead: () =>
    requestJson<MessageResponse>("/api/notifications/in-app/read-all", {
      method: "POST",
    }),
  dismissInAppNotification: (notificationId: number) =>
    requestJson<MessageResponse>(`/api/notifications/in-app/${notificationId}`, {
      method: "DELETE",
    }),

  // Email Notifications & SMTP Relay
  getNotificationSettings: () =>
    requestJson<EmailNotificationSettingsResponse>("/api/notifications/settings"),
  saveNotificationSettings: (payload: EmailNotificationSettingsUpdate) =>
    requestJson<EmailNotificationSettingsResponse>("/api/notifications/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  sendTestNotification: (payload?: EmailNotificationTestRequest) =>
    requestJson<EmailNotificationTestResponse>("/api/notifications/test", {
      method: "POST",
      body: JSON.stringify(payload ?? {}),
    }),
  runNotificationsNow: (payload?: EmailNotificationRunRequest) =>
    requestJson<EmailNotificationRunResponse>("/api/notifications/run-now", {
      method: "POST",
      body: JSON.stringify(payload ?? { dry_run: false }),
    }),
  resetNotificationSettings: () =>
    requestJson<MessageResponse>("/api/notifications/settings", {
      method: "DELETE",
    }),

  // Fine-Grained API Tokens (Owner only)
  listApiTokens: () => requestJson<ApiTokenResponse[]>("/api/users/tokens"),
  createApiToken: (payload: ApiTokenCreateRequest) =>
    requestJson<ApiTokenCreateResponse>("/api/users/tokens", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  revokeApiToken: (tokenId: number) =>
    requestJson<MessageResponse>(`/api/users/tokens/${tokenId}`, {
      method: "DELETE",
    }),

  // In-App AI Assistant
  getAssistantSettings: () =>
    requestJson<AiAssistantSettingsResponse>("/api/assistant/settings"),
  saveAssistantSettings: (payload: AiAssistantSettingsUpdate) =>
    requestJson<AiAssistantSettingsResponse>("/api/assistant/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  getAssistantStatus: () =>
    requestJson<AiAssistantStatusResponse>("/api/assistant/status"),
  askAssistant: (payload: AssistantAskRequest) =>
    requestJson<AssistantAskResponse>("/api/assistant/ask", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};
