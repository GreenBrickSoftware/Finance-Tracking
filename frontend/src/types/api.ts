// Canonical TypeScript API contracts locked against backend/openapi.json.

export type DebtCategory =
  | "credit_card"
  | "personal_loan"
  | "auto_loan"
  | "student_loan"
  | "line_of_credit"
  | "mortgage";

export type DebtEntryType = "payment" | "charge" | "interest_charge" | "fee" | "adjustment";

export type AssetAccountType = "checking" | "savings" | "investment" | "annuity" | "property";

export type AssetSubtype =
  | "401k"
  | "ira"
  | "roth_ira"
  | "brokerage"
  | "primary_home"
  | "rental_property"
  | "real_estate";

export type CashflowType = "deposit" | "debit" | "transfer";

export type BankTransactionType = "debit" | "credit";

export type CashflowFrequency =
  | "one_time"
  | "weekly"
  | "bi_weekly"
  | "semi_monthly"
  | "monthly"
  | "quarterly"
  | "annually";

export type PayoffStrategy = "avalanche" | "snowball";

// System
export interface HealthResponse {
  status: "ok";
  db: "connected";
}

export interface MessageResponse {
  detail: string;
}

// Auth & User (Milestone 1)
export interface AuthConfigResponse {
  allow_registration: boolean;
}

export interface UserRegisterRequest {
  username: string;
  email: string;
  password: string;
}

export interface UserLoginRequest {
  username: string;
  password: string;
}

export type UserRole = "owner" | "full" | "read_only";
export type MemberRole = "full" | "read_only";
export type WorkspaceInviteStatus = "pending" | "accepted" | "revoked" | "expired";

export interface UserResponse {
  id: number;
  username: string;
  email: string;
  role: UserRole;
  workspace_owner_id: number | null;
  created_at: string;
}

export interface WorkspaceMemberCreateRequest {
  username: string;
  email: string;
  password: string;
  role: MemberRole;
}

export interface WorkspaceMemberUpdateRequest {
  role?: MemberRole;
  password?: string;
}

export interface WorkspaceInviteCreateRequest {
  email: string;
  role: MemberRole;
  expires_in_days?: number;
  send_email?: boolean;
}

export interface WorkspaceInviteResponse {
  id: number;
  email: string;
  role: MemberRole;
  status: WorkspaceInviteStatus;
  expires_at: string;
  accepted_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

export interface WorkspaceInviteCreateResponse extends WorkspaceInviteResponse {
  invite_token: string;
  invite_url: string;
  email_sent: boolean;
  email_error: string | null;
}

export interface WorkspaceInvitePublicResponse {
  email: string;
  role: MemberRole;
  workspace_owner_username: string;
  expires_at: string;
}

export interface WorkspaceInviteAcceptRequest {
  username: string;
  password: string;
}

export interface PasswordChangeRequest {
  current_password: string;
  new_password: string;
}

// Debts & Payments (Milestone 2 & 3 contract)
export interface DebtAccountCreate {
  name: string;
  category: DebtCategory;
  account_last4?: string | null;
  notes?: string | null;
  balance: number;
  original_balance?: number | null;
  apr: number;
  min_payment: number;
  due_day: number;
  credit_limit?: number | null;
  is_active?: boolean;
}

export interface DebtAccountUpdate {
  name?: string | null;
  category?: DebtCategory | null;
  account_last4?: string | null;
  notes?: string | null;
  balance?: number | null;
  original_balance?: number | null;
  apr?: number | null;
  min_payment?: number | null;
  due_day?: number | null;
  credit_limit?: number | null;
  is_active?: boolean | null;
}

export interface DebtAccountResponse {
  id: number;
  user_id: number;
  name: string;
  category: DebtCategory;
  account_last4: string | null;
  notes: string | null;
  balance: number;
  original_balance: number | null;
  apr: number;
  min_payment: number;
  due_day: number;
  credit_limit: number | null;
  is_active: boolean;
  has_scheduled_payment: boolean;
  has_scheduled_charge: boolean;
  estimated_monthly_charge: number;
  last_transaction_date: string | null;
  updated_at: string;
}

export interface DebtPaymentCreate {
  entry_type?: DebtEntryType;
  amount?: number | null;
  principal_amount?: number | null;
  interest_amount?: number | null;
  escrow_amount?: number | null;
  payment_date: string;
  note?: string | null;
  source_asset_id?: number | null;
}

export interface DebtPaymentUpdate {
  entry_type?: DebtEntryType | null;
  amount?: number | null;
  principal_amount?: number | null;
  interest_amount?: number | null;
  escrow_amount?: number | null;
  payment_date?: string | null;
  note?: string | null;
}

export interface DebtPaymentResponse {
  id: number;
  debt_account_id: number;
  user_id: number;
  source_asset_id: number | null;
  entry_type: DebtEntryType;
  amount: number;
  principal_amount: number | null;
  interest_amount: number | null;
  escrow_amount: number | null;
  payment_date: string;
  note: string | null;
  created_at: string;
}

export interface ScheduledDebtChargeCreate {
  title: string;
  estimated_amount: number;
  frequency: CashflowFrequency;
  next_date: string;
  end_date?: string | null;
  is_active?: boolean;
  note?: string | null;
}

export interface ScheduledDebtChargeUpdate {
  title?: string | null;
  estimated_amount?: number | null;
  frequency?: CashflowFrequency | null;
  next_date?: string | null;
  end_date?: string | null;
  is_active?: boolean | null;
  note?: string | null;
}

export interface ScheduledDebtChargeResponse {
  id: number;
  user_id: number;
  debt_account_id: number;
  title: string;
  estimated_amount: number;
  frequency: CashflowFrequency;
  next_date: string;
  end_date: string | null;
  is_active: boolean;
  note: string | null;
  last_reconciled_date: string | null;
  created_at: string;
  updated_at: string;
}

export interface ScheduledChargeEstimateUpdate {
  charge_id: number;
  estimated_amount: number;
}

export interface DebtReconcileRequest {
  statement_balance: number;
  reconcile_date: string;
  new_spend_amount?: number;
  interest_amount?: number;
  fee_amount?: number;
  adjustment_amount?: number;
  payment_amount?: number;
  note?: string | null;
  reconciled_charge_ids?: number[];
  updated_charge_estimates?: ScheduledChargeEstimateUpdate[];
}

export interface DebtReconcileResponse {
  debt_account: DebtAccountResponse;
  entries: DebtPaymentResponse[];
  updated_scheduled_charges: ScheduledDebtChargeResponse[];
  previous_balance: number;
  new_balance: number;
  balance_delta: number;
}

// Asset Accounts (Milestone 2 & 3 contract)
export interface AssetAccountCreate {
  name: string;
  account_type: AssetAccountType;
  subtype?: AssetSubtype | null;
  account_last4?: string | null;
  notes?: string | null;
  balance?: number;
}

export interface AssetAccountUpdate {
  name?: string | null;
  account_type?: AssetAccountType | null;
  subtype?: AssetSubtype | null;
  account_last4?: string | null;
  notes?: string | null;
  balance?: number | null;
}

export interface AssetAccountResponse {
  id: number;
  user_id: number;
  name: string;
  account_type: AssetAccountType;
  subtype: AssetSubtype | null;
  account_last4: string | null;
  notes: string | null;
  balance: number;
  updated_at: string;
}

// Scheduled Cashflows & Ledger (Milestone 2 & 3 contract)
export interface ScheduledCashflowCreate {
  asset_account_id: number;
  to_asset_account_id?: number | null;
  linked_debt_id?: number | null;
  title: string;
  flow_type: CashflowType;
  amount: number;
  frequency: CashflowFrequency;
  next_date: string;
  end_date?: string | null;
  is_active?: boolean;
}

export interface ScheduledCashflowUpdate {
  asset_account_id?: number | null;
  to_asset_account_id?: number | null;
  linked_debt_id?: number | null;
  title?: string | null;
  flow_type?: CashflowType | null;
  amount?: number | null;
  frequency?: CashflowFrequency | null;
  next_date?: string | null;
  end_date?: string | null;
  is_active?: boolean | null;
}

export interface ScheduledCashflowResponse {
  id: number;
  user_id: number;
  asset_account_id: number;
  to_asset_account_id: number | null;
  linked_debt_id: number | null;
  title: string;
  flow_type: CashflowType;
  amount: number;
  frequency: CashflowFrequency;
  next_date: string;
  end_date: string | null;
  is_active: boolean;
}

export interface CashflowExecuteRequest {
  posted_date?: string | null;
  amount?: number | null;
  principal_amount?: number | null;
  interest_amount?: number | null;
  escrow_amount?: number | null;
  title?: string | null;
  asset_account_id?: number | null;
  to_asset_account_id?: number | null;
  linked_debt_id?: number | null;
}

export interface CashflowLedgerCreate {
  asset_account_id: number;
  to_asset_account_id?: number | null;
  linked_debt_id?: number | null;
  scheduled_id?: number | null;
  title: string;
  flow_type: CashflowType;
  amount: number;
  principal_amount?: number | null;
  interest_amount?: number | null;
  escrow_amount?: number | null;
  posted_date: string;
}

export interface CashflowLedgerUpdate {
  asset_account_id?: number | null;
  to_asset_account_id?: number | null;
  linked_debt_id?: number | null;
  title?: string | null;
  flow_type?: CashflowType | null;
  amount?: number | null;
  principal_amount?: number | null;
  interest_amount?: number | null;
  escrow_amount?: number | null;
  posted_date?: string | null;
}

export interface CashflowLedgerResponse {
  id: number;
  user_id: number;
  asset_account_id: number;
  to_asset_account_id: number | null;
  linked_debt_id: number | null;
  linked_payment_id: number | null;
  scheduled_id: number | null;
  title: string;
  flow_type: CashflowType;
  amount: number;
  posted_date: string;
  is_recurring: boolean;
  is_reversed: boolean;
  reversed_entry_id: number | null;
}

export interface BankAccountTransactionCreate {
  transaction_type: BankTransactionType;
  amount: number;
  description: string;
  posted_date?: string;
  is_recurring?: false;
}

export interface BankAccountTransactionResponse {
  id: number;
  user_id: number;
  asset_account_id: number;
  to_asset_account_id: number | null;
  linked_debt_id: number | null;
  linked_payment_id: number | null;
  scheduled_id: number | null;
  description: string;
  title: string;
  transaction_type: BankTransactionType;
  flow_type: CashflowType;
  amount: number;
  signed_amount: number;
  running_balance: number;
  posted_date: string;
  is_recurring: boolean;
  is_reversed: boolean;
  reversed_entry_id: number | null;
}

export interface BankAccountTransactionListResponse {
  asset_account_id: number;
  current_balance: number;
  starting_balance: number;
  total_count: number;
  transactions: BankAccountTransactionResponse[];
}

export interface BankAccountTransactionCreateResponse {
  transaction: BankAccountTransactionResponse;
  asset_account: AssetAccountResponse;
}

export interface BankTransactionImportItem {
  title: string;
  transaction_type: BankTransactionType;
  amount: number;
  posted_date: string;
  skip_if_duplicate?: boolean;
}

export interface BankTransactionImportRequest {
  transactions: BankTransactionImportItem[];
  apply_to_balance?: boolean;
}

export interface BankTransactionImportResponse {
  imported_count: number;
  skipped_duplicate_count: number;
  net_balance_change: number;
  account: AssetAccountResponse;
}

export interface CashflowLedgerReverseRequest {
  posted_date?: string | null;
}

export interface CashflowLedgerReverseResponse {
  original_entry: CashflowLedgerResponse;
  reversal_entry: CashflowLedgerResponse;
  asset_account: AssetAccountResponse;
  destination_asset_account: AssetAccountResponse | null;
  debt_account: DebtAccountResponse | null;
}

export interface CashflowExecuteResponse {
  ledger_entry: CashflowLedgerResponse;
  scheduled_cashflow: ScheduledCashflowResponse;
  asset_account: AssetAccountResponse;
  destination_asset_account: AssetAccountResponse | null;
  debt_payment: DebtPaymentResponse | null;
  debt_account: DebtAccountResponse | null;
}

export interface UserDataExport {
  schema_version?: number;
  exported_at: string;
  user: UserResponse;
  debt_accounts: DebtAccountResponse[];
  debt_payments: DebtPaymentResponse[];
  scheduled_debt_charges?: ScheduledDebtChargeResponse[];
  asset_accounts: AssetAccountResponse[];
  scheduled_cashflows: ScheduledCashflowResponse[];
  cashflow_ledger: CashflowLedgerResponse[];
  payoff_plans?: PayoffPlanResponse[];
  email_notification_settings?: EmailNotificationSettingsSummary | null;
}

export interface BackupRestoreCounts {
  asset_accounts: number;
  debt_accounts: number;
  debt_payments: number;
  scheduled_debt_charges?: number;
  scheduled_cashflows: number;
  cashflow_ledger: number;
  payoff_plans: number;
  email_notification_settings: number;
}

export interface BackupRestoreRequest {
  backup: Record<string, unknown>;
  dry_run?: boolean;
  confirm?: boolean;
}

export interface BackupRestoreResponse {
  dry_run: boolean;
  restored: boolean;
  valid: boolean;
  schema_version: number | null;
  source_exported_at: string | null;
  source_username: string | null;
  counts: BackupRestoreCounts;
  existing_counts: BackupRestoreCounts;
  warnings: string[];
  errors: string[];
  detail: string;
}

// Analytics & Payoff Simulation (Milestone 2, 3, & Goal-Date Planner contract)
export type PlanStatus = "ahead" | "on_track" | "behind";

export interface PayoffSimulationRequest {
  strategy?: PayoffStrategy;
  extra_monthly_payment?: number;
  lump_sum_payment?: number;
  start_date?: string | null;
  goal_date?: string | null;
  include_estimated_charges?: boolean;
}

export interface PayoffAccountSummary {
  debt_account_id: number;
  name: string;
  payoff_date: string;
  months_to_payoff: number;
  total_interest: number;
  total_paid: number;
  total_estimated_charges?: number;
}

export interface PayoffOrderStep {
  priority: number;
  debt_account_id: number;
  name: string;
  initial_balance: number;
  apr: number;
  min_payment: number;
  target_payoff_month: number;
  target_payoff_date: string | null;
  total_interest: number;
  total_paid: number;
  focus_start_month: number;
  rollover_amount: number;
  focused_monthly_payment: number;
}

export interface GoalDateSolution {
  strategy: PayoffStrategy;
  goal_date: string;
  target_months: number;
  is_feasible: boolean;
  already_achievable_with_minimums: boolean;
  total_monthly_minimums: number;
  required_extra_monthly_payment: number;
  required_monthly_payment: number;
  projected_debt_free_date: string | null;
  projected_months_to_debt_free: number;
  message: string | null;
}

export interface PayoffSchedulePoint {
  month_index: number;
  month_date: string;
  total_balance: number;
  total_interest_paid: number;
  total_principal_paid: number;
  total_estimated_charges?: number;
  balances_by_debt: Record<string, number>;
}

export interface PayoffSimulationResponse {
  strategy: PayoffStrategy;
  debt_free_date: string | null;
  months_to_debt_free: number;
  total_interest: number;
  total_paid: number;
  total_estimated_charges?: number;
  include_estimated_charges?: boolean;
  interest_saved_vs_minimums?: number;
  months_saved_vs_minimums?: number;
  capped_at_max_months?: boolean;
  accounts: PayoffAccountSummary[];
  payoff_order: PayoffOrderStep[];
  timeline: PayoffSchedulePoint[];
}

export interface PayoffComparisonResponse {
  minimums_only: PayoffSimulationResponse;
  avalanche: PayoffSimulationResponse;
  snowball: PayoffSimulationResponse;
  interest_saved_by_avalanche: number;
  months_saved_by_avalanche: number;
  interest_saved_avalanche_vs_minimums: number;
  interest_saved_snowball_vs_minimums: number;
  months_saved_avalanche_vs_minimums: number;
  months_saved_snowball_vs_minimums: number;
  goal_solution?: GoalDateSolution | null;
}

export interface PayoffPlanSchedulePoint {
  month: string;
  month_index: number;
  month_date: string;
  planned_monthly_payment: number;
  planned_cumulative_paid: number;
  planned_remaining_balance: number;
  planned_cumulative_interest: number;
  planned_cumulative_principal: number;
}

export interface PayoffPlanUpsertRequest {
  strategy: PayoffStrategy;
  goal_date?: string | null;
  extra_monthly_payment?: number;
  lump_sum_payment?: number;
  plan_start_date?: string | null;
  include_estimated_charges?: boolean;
}

export interface PayoffPlanResponse {
  id: number;
  user_id: number;
  strategy: PayoffStrategy;
  goal_date: string | null;
  extra_monthly_payment: number;
  target_monthly_payment: number;
  baseline_total_debt: number;
  plan_start_date: string;
  projected_debt_free_date: string | null;
  projected_months_to_debt_free: number;
  projected_total_interest: number;
  projected_total_paid: number;
  payoff_order: PayoffOrderStep[];
  monthly_schedule: PayoffPlanSchedulePoint[];
  created_at: string;
  updated_at: string;
}

export interface PlanActualMonthPoint {
  month: string;
  planned_balance: number | null;
  actual_balance: number;
  planned_cumulative_paid: number | null;
  actual_cumulative_paid: number;
  actual_monthly_paid: number;
  planned_monthly_payment: number | null;
}

export interface PayoffPlanComparisonResponse {
  plan_id: number;
  strategy: PayoffStrategy;
  plan_start_date: string;
  goal_date: string | null;
  as_of_date: string;
  target_monthly_payment: number;
  baseline_total_debt: number;
  planned_paid_to_date: number;
  actual_paid_to_date: number;
  payment_variance: number;
  planned_remaining_balance: number;
  actual_remaining_balance: number;
  balance_variance: number;
  status: PlanStatus;
  series: PlanActualMonthPoint[];
}

export interface DebtSummaryResponse {
  total_debt: number;
  total_monthly_minimums: number;
  total_min_monthly_payment?: number;
  weighted_avg_apr: number;
  active_debt_count: number;
  total_debt_count?: number;
  total_credit_balance?: number;
  total_credit_limit?: number | null;
  credit_utilization_pct?: number | null;
  estimated_monthly_debt_charges?: number;
}

export interface UpcomingObligationItem {
  id: string;
  source: "scheduled_cashflow" | "debt_due_date";
  title: string;
  due_date: string;
  amount: number;
  flow_type: CashflowType;
  scheduled_cashflow_id?: number | null;
  asset_account_id?: number | null;
  to_asset_account_id?: number | null;
  debt_account_id?: number | null;
  linked_debt_id?: number | null;
}

export interface CashflowProjectionPoint {
  projection_date: string;
  asset_account_id: number;
  projected_balance: number;
  delta: number;
  events: string[];
  debt_charges_delta?: number;
  debt_charge_events?: string[];
  is_negative: boolean;
  is_low_balance?: boolean;
}

export interface CashflowForecastResponse {
  start_date: string;
  end_date: string;
  starting_liquid_balance?: number;
  has_negative_balance_warning: boolean;
  has_low_balance_warning?: boolean;
  low_balance_threshold?: number;
  lowest_balance: number;
  lowest_balance_date: string | null;
  negative_balance_dates?: string[];
  low_balance_dates?: string[];
  projected_debt_charges_total?: number;
  estimated_monthly_debt_charges?: number;
  points: CashflowProjectionPoint[];
}

export interface CashflowForecastDefaultsResponse {
  asset_ids: number[] | null;
}

export interface CashflowForecastDefaultsUpdate {
  asset_ids: number[] | null;
}

export interface DashboardSummaryResponse {
  total_debt: number;
  liquid_assets: number;
  investment_assets: number;
  property_total: number;
  mortgage_debt: number;
  home_equity: number;
  total_assets: number;
  net_worth: number;
  liquid_cash?: number;
  investments?: number;
  total_min_monthly_debt_payment: number;
  weighted_avg_apr: number;
  credit_utilization_pct?: number;
  active_debt_count: number;
  asset_account_count: number;
  upcoming_cashflows_count: number;
  upcoming_14d_obligations_amount?: number;
  estimated_monthly_debt_charges?: number;
  estimated_debt_free_date: string | null;
  upcoming_obligations?: UpcomingObligationItem[];
}

// Email Notifications & SMTP Relay (GRE-22)
export type SmtpSecurity = "starttls" | "ssl" | "none";

export type NotificationType =
  | "test"
  | "digest"
  | "upcoming"
  | "low_balance"
  | "missed"
  | "weekly_summary";

export type NotificationDeliveryStatus = "sent" | "failed";

export interface EmailNotificationLogResponse {
  id: number;
  notification_type: NotificationType;
  dedupe_key: string | null;
  subject: string;
  recipient: string;
  status: NotificationDeliveryStatus;
  error_message: string | null;
  sent_at: string;
}

export interface EmailNotificationSettingsSummary {
  enabled: boolean;
  smtp_host: string;
  smtp_port: number;
  smtp_security: SmtpSecurity;
  smtp_username: string;
  has_smtp_password: boolean;
  from_email: string;
  from_name: string;
  to_email: string;
  effective_to_email: string;
  upcoming_enabled: boolean;
  upcoming_days: number[];
  low_balance_enabled: boolean;
  low_balance_days: number[];
  low_balance_threshold: number;
  missed_items_enabled: boolean;
  digest_hour_utc: number;
  weekly_summary_enabled: boolean;
  weekly_summary_day: number;
  last_evaluated_at: string | null;
  last_sent_at: string | null;
  last_error: string | null;
}

export interface EmailNotificationSettingsResponse extends EmailNotificationSettingsSummary {
  configured: boolean;
  created_at: string | null;
  updated_at: string | null;
  recent_logs: EmailNotificationLogResponse[];
}

export interface EmailNotificationSettingsUpdate {
  enabled: boolean;
  smtp_host: string;
  smtp_port: number;
  smtp_security: SmtpSecurity;
  smtp_username: string;
  smtp_password?: string | null;
  clear_smtp_password?: boolean;
  from_email: string;
  from_name: string;
  to_email: string;
  upcoming_enabled: boolean;
  upcoming_days: number[];
  low_balance_enabled: boolean;
  low_balance_days: number[];
  low_balance_threshold: number;
  missed_items_enabled: boolean;
  digest_hour_utc: number;
  weekly_summary_enabled: boolean;
  weekly_summary_day: number;
}

export interface EmailNotificationTestRequest {
  smtp_host?: string | null;
  smtp_port?: number | null;
  smtp_security?: SmtpSecurity | null;
  smtp_username?: string | null;
  smtp_password?: string | null;
  from_email?: string | null;
  from_name?: string | null;
  to_email?: string | null;
}

export interface EmailNotificationTestResponse {
  success: boolean;
  recipient: string;
  subject: string;
  detail: string;
  log: EmailNotificationLogResponse;
}

export interface UpcomingAlertItem {
  source: "scheduled_cashflow" | "debt_due_date";
  item_id: number;
  title: string;
  due_date: string;
  days_until: number;
  horizon_days: number;
  amount: number;
  flow_type: CashflowType;
  dedupe_key: string;
}

export interface LowBalanceAlertItem {
  horizon_days: number;
  first_breach_date: string;
  lowest_balance: number;
  lowest_balance_date: string;
  threshold: number;
  trigger_events: string[];
  dedupe_key: string;
}

export interface MissedAlertItem {
  source: "scheduled_cashflow" | "debt_due_date";
  item_id: number;
  title: string;
  due_date: string;
  days_overdue: number;
  amount: number;
  flow_type: CashflowType;
  dedupe_key: string;
}

export interface EmailNotificationRunRequest {
  dry_run?: boolean;
  as_of_date?: string | null;
  include_weekly_summary?: boolean;
}

export interface EmailNotificationRunResponse {
  as_of_date: string;
  dry_run: boolean;
  recipient: string;
  subject: string | null;
  notification_type: NotificationType | null;
  upcoming_items: UpcomingAlertItem[];
  low_balance_alerts: LowBalanceAlertItem[];
  missed_items: MissedAlertItem[];
  total_alerts: number;
  would_send: boolean;
  sent: boolean;
  skipped_as_duplicate: boolean;
  detail: string;
  log: EmailNotificationLogResponse | null;
}

// Household Audit Trail (#4)
export interface AuditLogResponse {
  id: number;
  workspace_owner_id: number;
  actor_user_id: number | null;
  actor_username: string;
  action: string;
  entity_type: string;
  entity_id: number | null;
  summary: string;
  created_at: string;
}

export interface AuditLogListResponse {
  items: AuditLogResponse[];
  total: number;
  limit: number;
  offset: number;
}

// In-App Notification Center (#5)
export type InAppNotificationType =
  | "upcoming"
  | "low_balance"
  | "missed"
  | "weekly_summary";

export type InAppNotificationSeverity = "info" | "warning" | "danger";

export interface InAppNotificationResponse {
  id: number;
  workspace_owner_id: number;
  notification_type: InAppNotificationType;
  dedupe_key: string;
  title: string;
  body: string;
  severity: InAppNotificationSeverity;
  is_read: boolean;
  read_at: string | null;
  created_at: string;
}

export interface InAppNotificationListResponse {
  items: InAppNotificationResponse[];
  unread_count: number;
  total: number;
}

// Historical Reports & Charts (#8)
export interface HistoricalMonthPoint {
  month: string;
  ending_debt_balance: number;
  payments: number;
  charges: number;
  interest: number;
  fees: number;
  adjustments: number;
  net_balance_change: number;
}

export interface HistoricalDebtSummary {
  debt_account_id: number;
  name: string;
  category: DebtCategory;
  is_active: boolean;
  starting_balance: number;
  ending_balance: number;
  current_balance: number;
  total_payments: number;
  total_charges: number;
  total_interest: number;
  total_fees: number;
  total_adjustments: number;
  net_balance_change: number;
}

export interface HistoricalReportResponse {
  from_month: string;
  to_month: string;
  months: HistoricalMonthPoint[];
  total_payments: number;
  total_charges: number;
  total_interest: number;
  total_fees: number;
  total_adjustments: number;
  current_total_debt: number;
  current_total_assets: number;
  current_liquid_assets: number;
  current_investment_assets: number;
  current_property_total: number;
  current_net_worth: number;
  debts: HistoricalDebtSummary[];
}

// Fine-Grained API Tokens (#10)
export type ApiTokenScope =
  | "read:debts"
  | "write:debts"
  | "read:assets"
  | "write:assets"
  | "read:cashflows"
  | "write:cashflows"
  | "read:analytics"
  | "read:notifications"
  | "write:notifications"
  | "read:audit"
  | "read:export";

export type ApiTokenStatus = "active" | "revoked" | "expired";

export interface ApiTokenCreateRequest {
  name: string;
  scopes: ApiTokenScope[];
  expires_in_days?: number | null;
}

export interface ApiTokenResponse {
  id: number;
  name: string;
  token_prefix: string;
  scopes: ApiTokenScope[];
  status: ApiTokenStatus;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

export interface ApiTokenCreateResponse extends ApiTokenResponse {
  token: string;
}

// In-App AI Assistant (#11)
export interface AssistantChatMessage {
  role: "user" | "assistant";
  content: string;
}

export interface AiAssistantSettingsResponse {
  configured: boolean;
  enabled: boolean;
  provider_name: string;
  base_url: string;
  model: string;
  has_api_key: boolean;
  allow_member_access: boolean;
  system_instructions: string;
  updated_at: string | null;
}

export interface AiAssistantSettingsUpdate {
  enabled: boolean;
  provider_name: string;
  base_url: string;
  model: string;
  api_key?: string | null;
  clear_api_key?: boolean;
  allow_member_access: boolean;
  system_instructions?: string;
}

export interface AiAssistantStatusResponse {
  enabled: boolean;
  available: boolean;
  provider_name: string;
  model: string;
}

export interface AssistantAskRequest {
  question: string;
  history: AssistantChatMessage[];
}

export interface AssistantAskResponse {
  answer: string;
  provider_name: string;
  model: string;
  generated_at: string;
}
