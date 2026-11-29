// Canonical TypeScript API contracts locked against backend/openapi.json.

export type DebtCategory =
  | "credit_card"
  | "personal_loan"
  | "auto_loan"
  | "student_loan"
  | "line_of_credit"
  | "mortgage";

export type AssetAccountType = "checking" | "savings" | "investment" | "property";

export type AssetSubtype =
  | "401k"
  | "ira"
  | "roth_ira"
  | "brokerage"
  | "primary_home"
  | "rental_property"
  | "real_estate";

export type CashflowType = "deposit" | "debit" | "transfer";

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

export interface UserResponse {
  id: number;
  username: string;
  email: string;
  created_at: string;
}

export interface PasswordChangeRequest {
  current_password: string;
  new_password: string;
}

// Debts & Payments (Milestone 2 & 3 contract)
export interface DebtAccountCreate {
  name: string;
  category: DebtCategory;
  balance: number;
  apr: number;
  min_payment: number;
  due_day: number;
  credit_limit?: number | null;
  is_active?: boolean;
}

export interface DebtAccountUpdate {
  name?: string | null;
  category?: DebtCategory | null;
  balance?: number | null;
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
  balance: number;
  apr: number;
  min_payment: number;
  due_day: number;
  credit_limit: number | null;
  is_active: boolean;
  updated_at: string;
}

export interface DebtPaymentCreate {
  amount: number;
  payment_date: string;
  note?: string | null;
}

export interface DebtPaymentUpdate {
  amount?: number | null;
  payment_date?: string | null;
  note?: string | null;
}

export interface DebtPaymentResponse {
  id: number;
  debt_account_id: number;
  user_id: number;
  amount: number;
  payment_date: string;
  note: string | null;
  created_at: string;
}

// Asset Accounts (Milestone 2 & 3 contract)
export interface AssetAccountCreate {
  name: string;
  account_type: AssetAccountType;
  subtype?: AssetSubtype | null;
  balance?: number;
}

export interface AssetAccountUpdate {
  name?: string | null;
  account_type?: AssetAccountType | null;
  subtype?: AssetSubtype | null;
  balance?: number | null;
}

export interface AssetAccountResponse {
  id: number;
  user_id: number;
  name: string;
  account_type: AssetAccountType;
  subtype: AssetSubtype | null;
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
  posted_date: string;
}

export interface CashflowLedgerUpdate {
  asset_account_id?: number | null;
  to_asset_account_id?: number | null;
  linked_debt_id?: number | null;
  title?: string | null;
  flow_type?: CashflowType | null;
  amount?: number | null;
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
  is_reversed: boolean;
  reversed_entry_id: number | null;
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
  exported_at: string;
  user: UserResponse;
  debt_accounts: DebtAccountResponse[];
  debt_payments: DebtPaymentResponse[];
  asset_accounts: AssetAccountResponse[];
  scheduled_cashflows: ScheduledCashflowResponse[];
  cashflow_ledger: CashflowLedgerResponse[];
}

// Analytics & Payoff Simulation (Milestone 2, 3, & Goal-Date Planner contract)
export type PlanStatus = "ahead" | "on_track" | "behind";

export interface PayoffSimulationRequest {
  strategy?: PayoffStrategy;
  extra_monthly_payment?: number;
  lump_sum_payment?: number;
  start_date?: string | null;
  goal_date?: string | null;
}

export interface PayoffAccountSummary {
  debt_account_id: number;
  name: string;
  payoff_date: string;
  months_to_payoff: number;
  total_interest: number;
  total_paid: number;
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
  balances_by_debt: Record<string, number>;
}

export interface PayoffSimulationResponse {
  strategy: PayoffStrategy;
  debt_free_date: string | null;
  months_to_debt_free: number;
  total_interest: number;
  total_paid: number;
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
  points: CashflowProjectionPoint[];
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
  estimated_debt_free_date: string | null;
  upcoming_obligations?: UpcomingObligationItem[];
}
