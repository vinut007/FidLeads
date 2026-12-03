/** Shared TypeScript types mirroring the FastAPI schemas. */

export interface User {
  id: string;
  email: string;
  full_name: string;
  created_at: string;
  is_active?: boolean;
  is_admin?: boolean;
  is_superuser?: boolean;
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
}

export interface SubscriptionBrief {
  plan_code: string;
  plan_name: string;
  status: string;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
}

export interface CreditsBrief {
  granted: number;
  consumed: number;
  available: number;
  period_start: string | null;
  unlimited: boolean;
}

export interface Me {
  user: User;
  organization: Organization;
  role: string;
  subscription: SubscriptionBrief | null;
  credits: CreditsBrief | null;
  payments_configured: boolean;
}

export interface ToolConfigField {
  type: "multiselect" | "text" | "boolean" | "number";
  label: string;
  default?: unknown;
  options?: { value: string; label: string }[];
  min?: number;
  max?: number;
}

export interface Tool {
  id: string;
  module: string;
  name: string;
  phase: number;
  available: boolean;
  description: string;
  credits_per_record: number;
  input: { types: string[]; max_lines: number; placeholder?: string };
  config_schema: Record<string, ToolConfigField>;
  /** Server upload cap in MB (from ToolOut.max_upload_mb). */
  max_upload_mb?: number;
}

export interface ModuleInfo {
  id: string;
  name: string;
  phase: number;
  icon: string;
  description: string;
  available_tool_count: number;
  tools: Tool[];
}

export interface Job {
  id: string;
  tool: string;
  name: string;
  status: "queued" | "running" | "completed" | "failed" | "canceled";
  total_records: number;
  processed_records: number;
  failed_records: number;
  progress: number;
  batch_count: number;
  credits_consumed: number;
  error: string | null;
  output_file_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface DashboardSummary {
  total_projects: number;
  total_records_processed: number;
  businesses_discovered: number;
  emails_extracted: number;
  emails_verified: number;
  files_processed: number;
  active_jobs: number;
  credits_granted: number;
  credits_consumed: number;
  credits_available: number;
  credits_period_start: string | null;
  credits_unlimited: boolean;
  recent_activities: {
    action: string;
    target_type: string | null;
    target_id: string | null;
    created_at: string;
    metadata: string | null;
  }[];
  processing_history: {
    id: string;
    tool: string;
    name: string;
    status: string;
    total_records: number;
    processed_records: number;
    failed_records: number;
    progress: number;
    created_at: string;
    finished_at: string | null;
  }[];
  usage_series: { date: string; jobs: number; records: number }[];
}

export interface Plan {
  id: string;
  code: string;
  name: string;
  description: string | null;
  price_inr: number;
  gst_percent: number;
  monthly_credits: number;
  features: string[];
  is_active: boolean;
}

export interface SubscriptionState {
  subscription: {
    id: string;
    status: string;
    plan_code: string | null;
    billing_interval: string;
    current_period_start: string | null;
    current_period_end: string | null;
    cancel_at_period_end: boolean;
  } | null;
  plan: Plan | null;
  credits: { granted: number; consumed: number; available: number; period_start: string; period_end: string; unlimited: boolean };
  payments_configured: boolean;
  gst_percent: number;
}

export interface NotificationItem {
  id: string;
  type: string;
  title: string;
  body: string | null;
  link: string | null;
  is_read: boolean;
  created_at: string;
}

export interface JobResults {
  total: number;
  items: Record<string, unknown>[];
  columns: string[];
}
