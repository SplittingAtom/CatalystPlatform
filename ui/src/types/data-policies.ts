/**
 * Types for the Data Policies (Shield) module.
 */

export type MaskingFunction = "redact" | "hash" | "nullify" | "partial";

export interface MaskingConfig {
  show_last?: number;
  mask_char?: string;
  hash_length?: number;
}

export interface PolicyPrincipal {
  id: number;
  policy_id: string;
  group_id?: string;
  user_id?: string;
}

export interface DataPolicy {
  id: string;
  name: string;
  description?: string;
  policy_type: "access" | "masking" | "row_filter";
  catalog_pattern: string;
  namespace_pattern: string;
  table_pattern: string;
  effect: "allow" | "deny";
  priority: number;
  is_enabled: boolean;
  principals: PolicyPrincipal[];
  masking_columns: string[];
  masking_function?: MaskingFunction;
  masking_config: MaskingConfig;
  filter_expression?: string;
  created_by?: string;
  updated_by?: string;
  created_at: string;
  updated_at: string;
}

export interface PolicyCreate {
  name: string;
  description?: string;
  policy_type: "access" | "masking" | "row_filter";
  catalog_pattern: string;
  namespace_pattern: string;
  table_pattern: string;
  effect: "allow" | "deny";
  priority: number;
  is_enabled: boolean;
  group_ids: string[];
  user_ids: string[];
  masking_columns?: string[];
  masking_function?: MaskingFunction;
  masking_config?: MaskingConfig;
  filter_expression?: string;
}

export interface PolicyUpdate {
  name?: string;
  description?: string;
  catalog_pattern?: string;
  namespace_pattern?: string;
  table_pattern?: string;
  effect?: "allow" | "deny";
  priority?: number;
  is_enabled?: boolean;
  group_ids?: string[];
  user_ids?: string[];
  masking_columns?: string[];
  masking_function?: MaskingFunction;
  masking_config?: MaskingConfig;
  filter_expression?: string;
}

export interface AuditEntry {
  id: number;
  policy_id?: string;
  policy_name?: string;
  user_id: string;
  user_email?: string;
  table_identifier?: string;
  effect: "allow" | "deny";
  reason?: string;
  ip_address?: string;
  evaluated_at: string;
}

export interface PolicyListResponse {
  policies: DataPolicy[];
  total: number;
}

export interface AuditLogResponse {
  entries: AuditEntry[];
  total: number;
  limit: number;
  offset: number;
}
