/**
 * TypeScript types for Functions module
 */

// ============================================================================
// Enums
// ============================================================================

export type FunctionStatus = "enabled" | "disabled" | "error";

export type FunctionVisibility = "private" | "group" | "public";

export type ParameterType =
  | "string"
  | "integer"
  | "float"
  | "boolean"
  | "list"
  | "dict";

export type ChangeType = "create" | "update" | "restore";

// ============================================================================
// Parameter Types
// ============================================================================

export interface FunctionParameter {
  name: string;
  type: ParameterType;
  required: boolean;
  default?: unknown;
  description?: string;
}

// ============================================================================
// Group Access Types
// ============================================================================

export interface FunctionGroupAccess {
  group_id: string;
  group_name: string;
  granted_at: string;
  granted_by?: string;
}

// ============================================================================
// Version Types
// ============================================================================

export interface FunctionVersion {
  id: string;
  function_id: string;
  version: number;
  code: string;
  parameters: FunctionParameter[];
  change_type: ChangeType;
  changed_by?: string;
  changed_by_name?: string;
  changed_at: string;
  change_reason?: string;
}

// ============================================================================
// Execution Types
// ============================================================================

export interface FunctionExecution {
  id: string;
  function_id: string;
  executed_by?: string;
  executed_by_name?: string;
  parameters?: Record<string, unknown>;
  result_type?: string;
  result_preview?: string;
  row_count?: number;
  execution_time_ms?: number;
  error_message?: string;
  executed_at: string;
}

// ============================================================================
// Request Types
// ============================================================================

export interface FunctionCreate {
  name: string;
  description?: string;
  code: string;
  parameters?: FunctionParameter[];
  return_type?: string;
  visibility?: FunctionVisibility;
  group_ids?: string[];
}

export interface FunctionUpdate {
  name?: string;
  description?: string;
  code?: string;
  parameters?: FunctionParameter[];
  return_type?: string;
  status?: FunctionStatus;
  visibility?: FunctionVisibility;
  group_ids?: string[];
  change_reason?: string;
}

export interface FunctionInvokeRequest {
  parameters: Record<string, unknown>;
}

export interface FunctionValidateRequest {
  code: string;
}

// ============================================================================
// Response Types
// ============================================================================

export interface FunctionSummary {
  id: string;
  name: string;
  description?: string;
  status: FunctionStatus;
  visibility: FunctionVisibility;
  parameter_count: number;
  return_type: string;
  owner_id?: string;
  owner_name?: string;
  version: number;
  execution_count: number;
  last_executed_at?: string;
  created_at: string;
  updated_at: string;
}

export interface Function extends FunctionSummary {
  code: string;
  parameters: FunctionParameter[];
  groups: FunctionGroupAccess[];
}

export interface FunctionInvokeResponse {
  success: boolean;
  result_type: "value" | "dataframe" | "error";
  data?: unknown;
  schema?: Array<{ name: string; type: string }>;
  row_count?: number;
  execution_time_ms: number;
  error?: string;
  warnings?: string[];
}

export interface FunctionValidateResponse {
  valid: boolean;
  error?: string;
  warnings: string[];
}

// ============================================================================
// List/Filter Types
// ============================================================================

export interface FunctionListFilters {
  scope?: "my" | "group" | "public" | "all";
  status?: FunctionStatus;
  search?: string;
  page?: number;
  limit?: number;
  sort_by?: "updated" | "created" | "name" | "executions";
  sort_order?: "asc" | "desc";
}

export interface FunctionListResponse {
  functions: FunctionSummary[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
}

// ============================================================================
// Playground Types
// ============================================================================

export interface PlaygroundExecuteRequest {
  code: string;
  parameters: Record<string, unknown>;
}

export interface PlaygroundParameter {
  name: string;
  type: string;
  required: boolean;
  default?: unknown;
}

export interface PlaygroundParseRequest {
  code: string;
}

export interface PlaygroundParseResponse {
  function_name?: string;
  parameters: PlaygroundParameter[];
  docstring?: string;
  valid: boolean;
  error?: string;
}
