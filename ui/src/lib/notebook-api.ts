/**
 * API client for Notebook module
 */

import type {
  CodeTemplate,
  CompleteResponse,
  CreateFolderRequest,
  CreateNotebookRequest,
  ExecuteResponse,
  FileListResponse,
  KernelStatus,
  Notebook,
  NotebookFileInfo,
  SendToNotebookRequest,
  SendToNotebookResponse,
  WsClientMessage,
  WsServerMessage,
} from "@/types/notebook";
import { getAuthToken } from "./api";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const WS_BASE = API_BASE.replace(/^http/, "ws");

// =============================================================================
// Helper Functions
// =============================================================================

async function fetchApi<T>(
  endpoint: string,
  options?: RequestInit
): Promise<T> {
  // Build headers with auth token if available
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };

  const authToken = getAuthToken();
  if (authToken && !options?.headers?.hasOwnProperty("Authorization")) {
    headers["Authorization"] = `Bearer ${authToken}`;
  }

  const response = await fetch(`${API_BASE}${endpoint}`, {
    ...options,
    headers: {
      ...headers,
      ...options?.headers,
    },
  });

  if (!response.ok) {
    const error = await response.text();
    throw new Error(error || `HTTP ${response.status}`);
  }

  // Handle text responses (like Python script export)
  const contentType = response.headers.get("content-type");
  if (contentType?.includes("text/plain")) {
    return (await response.text()) as unknown as T;
  }

  return response.json();
}

// =============================================================================
// File Management
// =============================================================================

export async function listFiles(folder: string = ""): Promise<FileListResponse> {
  const params = folder ? `?folder=${encodeURIComponent(folder)}` : "";
  return fetchApi<FileListResponse>(`/notebook/files${params}`);
}

export async function getNotebook(path: string): Promise<Notebook> {
  return fetchApi<Notebook>(`/notebook/files/${encodeURIComponent(path)}`);
}

export async function createNotebook(
  request: CreateNotebookRequest
): Promise<{ path: string; message: string }> {
  return fetchApi(`/notebook/files`, {
    method: "POST",
    body: JSON.stringify(request),
  });
}

export async function saveNotebook(path: string, notebook: Notebook): Promise<void> {
  await fetchApi(`/notebook/files/${encodeURIComponent(path)}`, {
    method: "PUT",
    body: JSON.stringify(notebook),
  });
}

export async function deleteNotebook(path: string): Promise<void> {
  await fetchApi(`/notebook/files/${encodeURIComponent(path)}`, {
    method: "DELETE",
  });
}

export async function renameNotebook(
  path: string,
  newName: string
): Promise<{ path: string; message: string }> {
  return fetchApi(`/notebook/files/${encodeURIComponent(path)}/rename`, {
    method: "POST",
    body: JSON.stringify({ new_name: newName }),
  });
}

export async function createFolder(request: CreateFolderRequest): Promise<{ path: string }> {
  return fetchApi(`/notebook/folders`, {
    method: "POST",
    body: JSON.stringify(request),
  });
}

export async function deleteFolder(path: string): Promise<void> {
  await fetchApi(`/notebook/folders/${encodeURIComponent(path)}`, {
    method: "DELETE",
  });
}

export async function searchNotebooks(query: string): Promise<NotebookFileInfo[]> {
  return fetchApi<NotebookFileInfo[]>(`/notebook/search?q=${encodeURIComponent(query)}`);
}

export async function exportNotebook(path: string): Promise<string> {
  return fetchApi<string>(`/notebook/export/${encodeURIComponent(path)}`);
}

// =============================================================================
// Kernel Operations (REST)
// =============================================================================

export async function getKernelStatus(): Promise<KernelStatus> {
  return fetchApi<KernelStatus>(`/notebook/kernel/status`);
}

export async function executeCode(cellId: string, code: string): Promise<ExecuteResponse> {
  return fetchApi<ExecuteResponse>(`/notebook/kernel/execute`, {
    method: "POST",
    body: JSON.stringify({ cell_id: cellId, code }),
  });
}

export async function interruptKernel(): Promise<void> {
  await fetchApi(`/notebook/kernel/interrupt`, { method: "POST" });
}

export async function restartKernel(): Promise<KernelStatus> {
  return fetchApi<KernelStatus>(`/notebook/kernel/restart`, { method: "POST" });
}

export async function getCompletions(
  code: string,
  cursorPos: number
): Promise<CompleteResponse> {
  return fetchApi<CompleteResponse>(`/notebook/kernel/complete`, {
    method: "POST",
    body: JSON.stringify({ code, cursor_pos: cursorPos }),
  });
}

// Alias for code-cell autocompletion
export const kernelComplete = getCompletions;

// =============================================================================
// Integration
// =============================================================================

export async function sendToNotebook(
  request: SendToNotebookRequest
): Promise<SendToNotebookResponse> {
  return fetchApi<SendToNotebookResponse>(`/notebook/send`, {
    method: "POST",
    body: JSON.stringify(request),
  });
}

export async function listTemplates(): Promise<CodeTemplate[]> {
  return fetchApi<CodeTemplate[]>(`/notebook/templates`);
}

export async function getTemplate(id: string): Promise<CodeTemplate> {
  return fetchApi<CodeTemplate>(`/notebook/templates/${id}`);
}

// =============================================================================
// WebSocket Connection
// =============================================================================

export type MessageHandler = (message: WsServerMessage) => void;

export class NotebookKernelConnection {
  private ws: WebSocket | null = null;
  private messageHandlers: Set<MessageHandler> = new Set();
  private reconnectAttempts = 0;
  private maxReconnectAttempts = 5;
  private reconnectDelay = 1000;
  private isConnecting = false;

  constructor() {
    this.connect();
  }

  private connect(): void {
    if (this.isConnecting || this.ws?.readyState === WebSocket.OPEN) {
      return;
    }

    this.isConnecting = true;

    try {
      this.ws = new WebSocket(`${WS_BASE}/notebook/kernel/ws`);

      this.ws.onopen = () => {
        console.log("Kernel WebSocket connected");
        this.isConnecting = false;
        this.reconnectAttempts = 0;
      };

      this.ws.onclose = () => {
        console.log("Kernel WebSocket closed");
        this.isConnecting = false;
        this.scheduleReconnect();
      };

      this.ws.onerror = (error) => {
        console.error("Kernel WebSocket error:", error);
        this.isConnecting = false;
      };

      this.ws.onmessage = (event) => {
        try {
          const message = JSON.parse(event.data) as WsServerMessage;
          this.messageHandlers.forEach((handler) => handler(message));
        } catch (error) {
          console.error("Failed to parse WebSocket message:", error);
        }
      };
    } catch (error) {
      console.error("Failed to create WebSocket:", error);
      this.isConnecting = false;
      this.scheduleReconnect();
    }
  }

  private scheduleReconnect(): void {
    if (this.reconnectAttempts >= this.maxReconnectAttempts) {
      console.log("Max reconnect attempts reached");
      return;
    }

    this.reconnectAttempts++;
    const delay = this.reconnectDelay * Math.pow(2, this.reconnectAttempts - 1);
    console.log(`Reconnecting in ${delay}ms (attempt ${this.reconnectAttempts})`);

    setTimeout(() => this.connect(), delay);
  }

  send(message: WsClientMessage): void {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(message));
    } else {
      console.warn("WebSocket not connected, cannot send message");
    }
  }

  addMessageHandler(handler: MessageHandler): void {
    this.messageHandlers.add(handler);
  }

  removeMessageHandler(handler: MessageHandler): void {
    this.messageHandlers.delete(handler);
  }

  execute(cellId: string, code: string): void {
    this.send({ type: "execute", cell_id: cellId, code });
  }

  interrupt(): void {
    this.send({ type: "interrupt" });
  }

  restart(): void {
    this.send({ type: "restart" });
  }

  requestStatus(): void {
    this.send({ type: "status" });
  }

  requestComplete(code: string, cursorPos: number): void {
    this.send({ type: "complete", code, cursor_pos: cursorPos });
  }

  close(): void {
    if (this.ws) {
      this.ws.close();
      this.ws = null;
    }
  }

  get isConnected(): boolean {
    return this.ws?.readyState === WebSocket.OPEN;
  }
}

// Singleton connection
let kernelConnection: NotebookKernelConnection | null = null;

export function getKernelConnection(): NotebookKernelConnection {
  if (!kernelConnection) {
    kernelConnection = new NotebookKernelConnection();
  }
  return kernelConnection;
}
