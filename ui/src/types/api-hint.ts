export type ApiServer = "python" | "rust";

export interface ApiHintRequest {
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  path: string;
  server?: ApiServer;
  body?: Record<string, unknown> | null;
  headers?: Record<string, string>;
  queryParams?: Record<string, string>;
  description?: string;
}
