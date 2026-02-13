export interface ApiError {
  code: string;
  message: string;
  status?: number;
  field?: string;
}

export type ErrorSeverity = "error" | "warning" | "info";
