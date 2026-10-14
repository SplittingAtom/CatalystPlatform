/**
 * Catalyst Platform — reference API client.
 *
 * A dependency-free, framework-agnostic starting point for talking to the
 * Catalyst control-plane API from a VS Code extension (or any TS project).
 *
 * Drop this file into the extension and adapt as needed. See
 * CATALYST_API_GUIDE.md for the full picture; this module implements:
 *   - configurable base URL + injected credential
 *   - auth-state probing (auth_enabled is off by default)
 *   - typed errors that distinguish 401 (credential) from 403 (permission)
 *   - the columnar response envelope decoder
 *
 * It uses the global `fetch` (Node 18+, and available in the VS Code
 * extension host). No runtime dependencies.
 */

// ============================================================================
// Types
// ============================================================================

export interface CatalystClientOptions {
  /** API base URL, e.g. "https://catalyst-api.atom.splittingatom.io". */
  baseUrl: string;
  /**
   * Async getter for the credential (personal API key `pk_live_…`, service
   * account key `sk_live_…`, or a user JWT). Return `null` when none is set —
   * calls then go out unauthenticated, which is valid when auth is disabled.
   *
   * In a VS Code extension, back this with SecretStorage:
   *   getToken: () => context.secrets.get("catalyst.apiKey").then(v => v ?? null)
   */
  getToken?: () => Promise<string | null>;
  /** Optional fetch override (for testing or custom agents). */
  fetchImpl?: typeof fetch;
}

/** Columnar envelope returned by Catalyst data endpoints. */
export interface ColumnarResponse {
  schema: Array<{ name: string; type: string }>;
  data: Record<string, unknown[]>;
  row_count: number;
  total_count?: number;
}

export interface AuthStatus {
  /** True when authentication is enforced (the `auth_enabled` flag is on). */
  enabled: boolean;
  supabase_url?: string | null;
}

/** Per-module access level. Note: the API uses these string values, not numbers. */
export type AccessLevel = "none" | "reader" | "contributor" | "admin";

/** Effective access per module, as returned in `CurrentUser.effective_permissions`. */
export interface PermissionMatrix {
  catalog: AccessLevel;
  ingestion: AccessLevel;
  wrangling: AccessLevel;
  query: AccessLevel;
  bi: AccessLevel;
  logs: AccessLevel;
  scheduler: AccessLevel;
  configurations: AccessLevel;
  user_management: AccessLevel;
  shield: AccessLevel;
  workspaces: AccessLevel;
  compute: AccessLevel;
}

/** A module name in the permission matrix. */
export type PermissionModule = keyof PermissionMatrix;

export interface GroupSummary {
  id: string;
  name: string;
  description?: string | null;
  role_id?: string | null;
  role_name?: string | null;
}

/** Shape of `GET /auth/me`. `role` and the matrix are objects, not scalars. */
export interface CurrentUser {
  id: string;
  email: string;
  display_name?: string | null;
  role?: { id: string; name: string; [key: string]: unknown } | null;
  groups: GroupSummary[];
  is_super_admin: boolean;
  is_service_account: boolean;
  effective_permissions: PermissionMatrix;
}

// ============================================================================
// Errors
// ============================================================================

/** Thrown for any non-2xx response. Inspect `.status` to branch. */
export class CatalystError extends Error {
  readonly status: number;
  readonly body: string;

  constructor(status: number, body: string, path: string) {
    super(`Catalyst ${status} on ${path}: ${body || "(no body)"}`);
    this.name = "CatalystError";
    this.status = status;
    this.body = body;
  }

  /** Missing or expired credential — prompt the user to (re)enter a key. */
  get isAuthError(): boolean {
    return this.status === 401;
  }

  /** Authenticated but lacks the module permission (GBAC). */
  get isPermissionError(): boolean {
    return this.status === 403;
  }
}

// ============================================================================
// Client
// ============================================================================

export class CatalystClient {
  private readonly baseUrl: string;
  private readonly getToken: () => Promise<string | null>;
  private readonly fetchImpl: typeof fetch;

  constructor(options: CatalystClientOptions) {
    // Normalize: strip a trailing slash so `${baseUrl}${path}` is clean.
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.getToken = options.getToken ?? (async () => null);
    this.fetchImpl = options.fetchImpl ?? fetch;
  }

  // --- Core request ---------------------------------------------------------

  /**
   * Issue a request and parse the JSON body. Throws `CatalystError` on non-2xx.
   * `path` must start with "/" (e.g. "/query/sql").
   */
  async request<T = unknown>(path: string, init: RequestInit = {}): Promise<T> {
    const token = await this.getToken();

    const headers: Record<string, string> = {
      "Content-Type": "application/json",
      ...(init.headers as Record<string, string> | undefined),
    };
    // Attach auth, unless the caller already set a credential header.
    // IMPORTANT: API keys (pk_live_/sk_live_) go in the `X-API-Key` header;
    // the server only reads JWTs from `Authorization: Bearer`. Sending an
    // API key as a Bearer token returns 401.
    const hasAuth = "Authorization" in headers || "X-API-Key" in headers;
    if (token && !hasAuth) {
      if (token.startsWith("pk_live_") || token.startsWith("sk_live_")) {
        headers["X-API-Key"] = token;
      } else {
        headers["Authorization"] = `Bearer ${token}`;
      }
    }

    let res: Response;
    try {
      res = await this.fetchImpl(`${this.baseUrl}${path}`, { ...init, headers });
    } catch (err) {
      // Network/DNS/TLS failure — surface as a 0-status CatalystError.
      throw new CatalystError(0, String(err), path);
    }

    if (!res.ok) {
      const body = await res.text().catch(() => "");
      throw new CatalystError(res.status, body, path);
    }

    // 204 No Content and empty bodies parse to `null`.
    if (res.status === 204) return null as T;
    const text = await res.text();
    return (text ? JSON.parse(text) : null) as T;
  }

  get<T = unknown>(path: string): Promise<T> {
    return this.request<T>(path, { method: "GET" });
  }

  post<T = unknown>(path: string, body?: unknown): Promise<T> {
    return this.request<T>(path, {
      method: "POST",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  }

  put<T = unknown>(path: string, body?: unknown): Promise<T> {
    return this.request<T>(path, {
      method: "PUT",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  }

  delete<T = unknown>(path: string): Promise<T> {
    return this.request<T>(path, { method: "DELETE" });
  }

  // --- Convenience wrappers (extend with generated client for full coverage) -

  /** Liveness probe — public, no auth required. */
  health(): Promise<{ status: string }> {
    return this.get("/health");
  }

  /**
   * Whether authentication is currently enforced. Public endpoint — call this
   * on startup and only require a credential when `auth_enabled` is true.
   */
  authStatus(): Promise<AuthStatus> {
    return this.get("/auth/status");
  }

  /** The identity + effective permissions behind the current credential. */
  currentUser(): Promise<CurrentUser> {
    return this.get("/auth/me");
  }

  /**
   * Run a SQL query against the DuckDB engine. Table identifiers are dotted:
   * `catalog.namespace.table` (e.g. "baseball.mlb.batting").
   */
  querySql(sql: string): Promise<ColumnarResponse> {
    return this.post("/query/sql", { sql });
  }

  // --- Helpers --------------------------------------------------------------

  /**
   * Convert a columnar envelope into an array of row objects. Catalyst returns
   * data as arrays-of-columns; most UIs want rows.
   */
  static toRows(r: ColumnarResponse): Array<Record<string, unknown>> {
    return Array.from({ length: r.row_count }, (_, i) =>
      Object.fromEntries(r.schema.map((c) => [c.name, r.data[c.name]?.[i]]))
    );
  }

  /**
   * Returns true if the credential has at least `min` access to `module`
   * (e.g. hasAccess(user, "query", "reader") → can the user read query results).
   * Super admins always pass.
   */
  static hasAccess(
    user: CurrentUser,
    module: PermissionModule,
    min: AccessLevel
  ): boolean {
    if (user.is_super_admin) return true;
    // "admin" (a per-module bundle above contributor, ADR 0001) ranks highest;
    // an unrecognised level ranks below "none" so the check fails closed.
    const rank: Record<AccessLevel, number> = { none: 0, reader: 1, contributor: 2, admin: 3 };
    const have = user.effective_permissions[module] ?? "none";
    return (rank[have] ?? -1) >= rank[min];
  }
}

// ============================================================================
// Example wiring (VS Code extension)
// ============================================================================
//
// import * as vscode from "vscode";
// import { CatalystClient, CatalystError } from "./catalyst-client";
//
// export function makeClient(context: vscode.ExtensionContext): CatalystClient {
//   const baseUrl =
//     vscode.workspace.getConfiguration("catalyst").get<string>("apiUrl") ??
//     "https://catalyst-api.atom.splittingatom.io";
//   return new CatalystClient({
//     baseUrl,
//     getToken: () => context.secrets.get("catalyst.apiKey").then((v) => v ?? null),
//   });
// }
//
// async function run(client: CatalystClient) {
//   const { enabled } = await client.authStatus();
//   if (enabled && !(await context.secrets.get("catalyst.apiKey"))) {
//     // prompt the user for a pk_live_… key and store it in SecretStorage
//   }
//   try {
//     const res = await client.querySql("SELECT * FROM baseball.mlb.batting LIMIT 10");
//     const rows = CatalystClient.toRows(res);
//     // ...render rows
//   } catch (err) {
//     if (err instanceof CatalystError && err.isAuthError) {
//       // credential missing/expired → re-prompt
//     } else if (err instanceof CatalystError && err.isPermissionError) {
//       // authenticated but not allowed → show a clear message
//     } else {
//       throw err;
//     }
//   }
// }
