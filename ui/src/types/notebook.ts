/**
 * TypeScript types for the Notebook module
 */

// =============================================================================
// Cell Output Types
// =============================================================================

export interface OutputData {
  "text/plain"?: string;
  "text/html"?: string;
  "application/json"?: unknown;
  "image/png"?: string;
  "image/svg+xml"?: string;
}

export interface StreamOutput {
  output_type: "stream";
  name: "stdout" | "stderr";
  text: string;
}

export interface ExecuteResultOutput {
  output_type: "execute_result";
  execution_count: number;
  data: OutputData;
  metadata?: Record<string, unknown>;
}

export interface DisplayDataOutput {
  output_type: "display_data";
  data: OutputData;
  metadata?: Record<string, unknown>;
}

export interface ErrorOutput {
  output_type: "error";
  ename: string;
  evalue: string;
  traceback: string[];
}

export type CellOutput =
  | StreamOutput
  | ExecuteResultOutput
  | DisplayDataOutput
  | ErrorOutput;

// =============================================================================
// Cell Types
// =============================================================================

export interface CodeCell {
  id: string;
  cell_type: "code";
  source: string;
  execution_count: number | null;
  outputs: CellOutput[];
  metadata?: Record<string, unknown>;
}

export interface MarkdownCell {
  id: string;
  cell_type: "markdown";
  source: string;
  metadata?: Record<string, unknown>;
}

export type Cell = CodeCell | MarkdownCell;

// =============================================================================
// Notebook Types
// =============================================================================

export interface NotebookMetadata {
  name: string;
  created_at: string;
  updated_at: string;
  source_module?: "wrangling" | "query" | "bi";
  source_table?: string;
  tags?: string[];
  kernel_name?: string;
  language_info?: {
    name: string;
    version?: string;
    mimetype?: string;
    file_extension?: string;
  };
}

export interface Notebook {
  nbformat: number;
  nbformat_minor: number;
  metadata: NotebookMetadata;
  cells: Cell[];
}

// =============================================================================
// File Browser Types
// =============================================================================

export interface NotebookFileInfo {
  path: string;
  name: string;
  size: number;
  modified_at: string;
  cell_count: number;
  source_module?: string;
}

export interface FolderInfo {
  path: string;
  name: string;
  is_folder: true;
}

export type FileItem = NotebookFileInfo | FolderInfo;

export interface FileListResponse {
  path: string;
  items: FileItem[];
}

// =============================================================================
// Kernel Types
// =============================================================================

export type KernelState =
  | "idle"
  | "busy"
  | "starting"
  | "error"
  | "disconnected";

export interface KernelStatus {
  state: KernelState;
  execution_count: number;
  kernel_alive: boolean;
  last_activity?: string;
}

export interface ExecuteRequest {
  cell_id: string;
  code: string;
}

export interface ExecuteResponse {
  cell_id: string;
  status: "ok" | "error";
  execution_count: number;
  outputs: CellOutput[];
}

export interface CompleteResponse {
  matches: string[];
  cursor_start: number;
  cursor_end: number;
}

// =============================================================================
// WebSocket Message Types
// =============================================================================

export type WsClientMessage =
  | { type: "execute"; cell_id: string; code: string }
  | { type: "interrupt" }
  | { type: "restart" }
  | { type: "complete"; code: string; cursor_pos: number }
  | { type: "status" };

export type WsServerMessage =
  | { type: "status"; state: KernelState; execution_count: number; kernel_alive: boolean }
  | { type: "execute_input"; cell_id: string; execution_count: number }
  | { type: "stream"; cell_id: string; name: "stdout" | "stderr"; text: string }
  | {
      type: "execute_result";
      cell_id: string;
      execution_count: number;
      data: OutputData;
      metadata?: Record<string, unknown>;
    }
  | { type: "display_data"; cell_id: string; data: OutputData; metadata?: Record<string, unknown> }
  | { type: "error"; cell_id: string; ename: string; evalue: string; traceback: string[] }
  | { type: "execute_reply"; cell_id: string; status: "ok" | "error"; execution_count: number }
  | { type: "interrupt_reply"; status: "ok" }
  | { type: "restart_reply"; status: "ok"; state: KernelState; execution_count: number }
  | { type: "complete_reply"; matches: string[]; cursor_start: number; cursor_end: number };

// =============================================================================
// Integration Types
// =============================================================================

export interface NewNotebookConfig {
  name: string;
  folder: string;
}

export interface SendToNotebookRequest {
  code: string;
  source_module: "wrangling" | "query" | "bi";
  source_table?: string;
  notebook_path?: string;
  new_notebook?: NewNotebookConfig;
  include_context?: boolean;
  open_after?: boolean;
}

export interface SendToNotebookResponse {
  notebook_path: string;
  cell_id: string;
  message: string;
}

export interface CodeTemplate {
  id: string;
  name: string;
  description: string;
  code: string;
}

// =============================================================================
// API Request/Response Types
// =============================================================================

export interface CreateNotebookRequest {
  name: string;
  folder?: string;
  source_module?: "wrangling" | "query" | "bi";
  source_table?: string;
}

export interface RenameNotebookRequest {
  new_name: string;
}

export interface CreateFolderRequest {
  name: string;
  parent?: string;
}

// =============================================================================
// UI State Types
// =============================================================================

export interface NotebookEditorState {
  notebook: Notebook | null;
  path: string | null;
  isDirty: boolean;
  activeCellId: string | null;
  isExecuting: boolean;
  executingCellId: string | null;
}

export interface NotebookContextType {
  // State
  notebook: Notebook | null;
  path: string | null;
  isDirty: boolean;
  activeCellId: string | null;
  kernelStatus: KernelStatus;

  // File operations
  openNotebook: (path: string) => Promise<void>;
  saveNotebook: () => Promise<void>;
  createNotebook: (request: CreateNotebookRequest) => Promise<string>;

  // Cell operations
  addCell: (type: "code" | "markdown", afterId?: string) => void;
  deleteCell: (id: string) => void;
  updateCellSource: (id: string, source: string) => void;
  moveCell: (id: string, direction: "up" | "down") => void;
  setActiveCell: (id: string | null) => void;

  // Execution
  executeCell: (id: string) => Promise<void>;
  executeAllCells: () => Promise<void>;
  interruptKernel: () => Promise<void>;
  restartKernel: () => Promise<void>;
}
