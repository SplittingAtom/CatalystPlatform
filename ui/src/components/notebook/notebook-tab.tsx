"use client";

import { useState, useEffect, useCallback } from "react";
import { FileText, FolderPlus, Plus, Search, RefreshCw } from "lucide-react";

// Generate a short random ID (works in all browser contexts)
function generateCellId(): string {
  const chars = "abcdefghijklmnopqrstuvwxyz0123456789";
  let result = "";
  for (let i = 0; i < 8; i++) {
    result += chars.charAt(Math.floor(Math.random() * chars.length));
  }
  return result;
}
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { NotebookSidebar } from "./notebook-sidebar";
import { NotebookEditor } from "./notebook-editor";
import { KernelStatusIndicator } from "./kernel-status";
import {
  listFiles,
  getNotebook,
  createNotebook,
  saveNotebook,
  getKernelConnection,
  getKernelStatus,
} from "@/lib/notebook-api";
import type {
  Notebook,
  FileListResponse,
  KernelStatus,
  Cell,
  CellOutput,
  WsServerMessage,
} from "@/types/notebook";

export function NotebookTab() {
  // File browser state
  const [files, setFiles] = useState<FileListResponse | null>(null);
  const [currentFolder, setCurrentFolder] = useState("");
  const [isLoadingFiles, setIsLoadingFiles] = useState(false);

  // Notebook editor state
  const [notebook, setNotebook] = useState<Notebook | null>(null);
  const [notebookPath, setNotebookPath] = useState<string | null>(null);
  const [isDirty, setIsDirty] = useState(false);
  const [activeCellId, setActiveCellId] = useState<string | null>(null);

  // Kernel state
  const [kernelStatus, setKernelStatus] = useState<KernelStatus>({
    state: "disconnected",
    execution_count: 0,
    kernel_alive: false,
  });
  const [executingCellId, setExecutingCellId] = useState<string | null>(null);

  // Dialog state
  const [showNewNotebook, setShowNewNotebook] = useState(false);
  const [newNotebookName, setNewNotebookName] = useState("");

  // Load files on mount and folder change
  const loadFiles = useCallback(async () => {
    setIsLoadingFiles(true);
    try {
      const response = await listFiles(currentFolder);
      setFiles(response);
    } catch (error) {
      console.error("Failed to load files:", error);
    } finally {
      setIsLoadingFiles(false);
    }
  }, [currentFolder]);

  useEffect(() => {
    loadFiles();
  }, [loadFiles]);

  // Connect to kernel WebSocket
  useEffect(() => {
    const connection = getKernelConnection();

    const handleMessage = (message: WsServerMessage) => {
      if (message.type === "status") {
        setKernelStatus({
          state: message.state,
          execution_count: message.execution_count,
          kernel_alive: message.kernel_alive,
        });
      } else if (message.type === "execute_input") {
        setExecutingCellId(message.cell_id);
        setKernelStatus((prev) => ({ ...prev, state: "busy" }));
      } else if (message.type === "execute_reply") {
        setExecutingCellId(null);
        setKernelStatus((prev) => ({
          ...prev,
          state: "idle",
          execution_count: message.execution_count,
        }));
      } else if (
        message.type === "stream" ||
        message.type === "execute_result" ||
        message.type === "display_data" ||
        message.type === "error"
      ) {
        // Update cell outputs
        if (notebook && message.cell_id) {
          setNotebook((prev) => {
            if (!prev) return prev;
            return {
              ...prev,
              cells: prev.cells.map((cell) => {
                if (cell.id !== message.cell_id) return cell;
                if (cell.cell_type !== "code") return cell;

                const output: CellOutput =
                  message.type === "stream"
                    ? {
                        output_type: "stream",
                        name: message.name,
                        text: message.text,
                      }
                    : message.type === "execute_result"
                    ? {
                        output_type: "execute_result",
                        execution_count: message.execution_count,
                        data: message.data,
                        metadata: message.metadata,
                      }
                    : message.type === "display_data"
                    ? {
                        output_type: "display_data",
                        data: message.data,
                        metadata: message.metadata,
                      }
                    : {
                        output_type: "error",
                        ename: message.ename,
                        evalue: message.evalue,
                        traceback: message.traceback,
                      };

                return {
                  ...cell,
                  outputs: [...cell.outputs, output],
                };
              }),
            };
          });
          setIsDirty(true);
        }
      } else if (message.type === "restart_reply") {
        setKernelStatus({
          state: message.state,
          execution_count: message.execution_count,
          kernel_alive: true,
        });
      }
    };

    connection.addMessageHandler(handleMessage);

    // Get initial status
    getKernelStatus()
      .then(setKernelStatus)
      .catch(() => {
        // Kernel might not be started yet
      });

    return () => {
      connection.removeMessageHandler(handleMessage);
    };
  }, [notebook]);

  // Open a notebook
  const openNotebook = async (path: string) => {
    try {
      const nb = await getNotebook(path);
      setNotebook(nb);
      setNotebookPath(path);
      setIsDirty(false);
      if (nb.cells.length > 0) {
        setActiveCellId(nb.cells[0].id);
      }
    } catch (error) {
      console.error("Failed to open notebook:", error);
    }
  };

  // Create a new notebook
  const handleCreateNotebook = async () => {
    if (!newNotebookName.trim()) return;

    try {
      const result = await createNotebook({
        name: newNotebookName,
        folder: currentFolder,
      });
      setShowNewNotebook(false);
      setNewNotebookName("");
      loadFiles();
      openNotebook(result.path);
    } catch (error) {
      console.error("Failed to create notebook:", error);
    }
  };

  // Save the current notebook
  const handleSaveNotebook = async () => {
    if (!notebook || !notebookPath) return;

    try {
      await saveNotebook(notebookPath, notebook);
      setIsDirty(false);
    } catch (error) {
      console.error("Failed to save notebook:", error);
    }
  };

  // Cell operations
  const addCell = (type: "code" | "markdown", afterId?: string) => {
    if (!notebook) return;

    const newCell: Cell =
      type === "code"
        ? {
            id: generateCellId(),
            cell_type: "code",
            source: "",
            execution_count: null,
            outputs: [],
          }
        : {
            id: generateCellId(),
            cell_type: "markdown",
            source: "",
          };

    setNotebook((prev) => {
      if (!prev) return prev;

      const cells = [...prev.cells];
      if (afterId) {
        const index = cells.findIndex((c) => c.id === afterId);
        cells.splice(index + 1, 0, newCell);
      } else {
        cells.push(newCell);
      }

      return { ...prev, cells };
    });

    setActiveCellId(newCell.id);
    setIsDirty(true);
  };

  const deleteCell = (id: string) => {
    if (!notebook || notebook.cells.length <= 1) return;

    setNotebook((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        cells: prev.cells.filter((c) => c.id !== id),
      };
    });
    setIsDirty(true);
  };

  const updateCellSource = (id: string, source: string) => {
    setNotebook((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        cells: prev.cells.map((c) => (c.id === id ? { ...c, source } : c)),
      };
    });
    setIsDirty(true);
  };

  const moveCell = (id: string, direction: "up" | "down") => {
    if (!notebook) return;

    const index = notebook.cells.findIndex((c) => c.id === id);
    if (
      (direction === "up" && index === 0) ||
      (direction === "down" && index === notebook.cells.length - 1)
    ) {
      return;
    }

    setNotebook((prev) => {
      if (!prev) return prev;
      const cells = [...prev.cells];
      const newIndex = direction === "up" ? index - 1 : index + 1;
      [cells[index], cells[newIndex]] = [cells[newIndex], cells[index]];
      return { ...prev, cells };
    });
    setIsDirty(true);
  };

  // Reorder cells via drag-and-drop
  const reorderCells = (activeId: string, overId: string) => {
    if (!notebook) return;

    const oldIndex = notebook.cells.findIndex((c) => c.id === activeId);
    const newIndex = notebook.cells.findIndex((c) => c.id === overId);

    if (oldIndex === -1 || newIndex === -1 || oldIndex === newIndex) return;

    setNotebook((prev) => {
      if (!prev) return prev;
      const cells = [...prev.cells];
      const [removed] = cells.splice(oldIndex, 1);
      cells.splice(newIndex, 0, removed);
      return { ...prev, cells };
    });
    setIsDirty(true);
  };

  // Execute a cell
  const executeCell = (id: string) => {
    if (!notebook) return;

    const cell = notebook.cells.find((c) => c.id === id);
    if (!cell || cell.cell_type !== "code") return;

    // Clear previous outputs
    setNotebook((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        cells: prev.cells.map((c) =>
          c.id === id && c.cell_type === "code" ? { ...c, outputs: [] } : c
        ),
      };
    });

    // Send to kernel
    const connection = getKernelConnection();
    connection.execute(id, cell.source);
  };

  // Execute all cells
  const executeAllCells = async () => {
    if (!notebook) return;

    for (const cell of notebook.cells) {
      if (cell.cell_type === "code") {
        executeCell(cell.id);
        // Wait a bit between cells
        await new Promise((resolve) => setTimeout(resolve, 100));
      }
    }
  };

  // Interrupt kernel
  const interruptKernel = () => {
    const connection = getKernelConnection();
    connection.interrupt();
  };

  // Restart kernel
  const restartKernel = () => {
    const connection = getKernelConnection();
    connection.restart();
  };

  // Navigate folders
  const navigateToFolder = (path: string) => {
    setCurrentFolder(path);
  };

  // Go back to file list
  const closeNotebook = () => {
    if (isDirty) {
      // TODO: Prompt to save
    }
    setNotebook(null);
    setNotebookPath(null);
    setIsDirty(false);
    setActiveCellId(null);
  };

  return (
    <div className="flex h-full">
      {/* Sidebar */}
      <div className="w-64 border-r flex flex-col">
        <div className="p-2 border-b flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => setShowNewNotebook(true)}
            className="flex-1"
          >
            <Plus className="h-4 w-4 mr-1" />
            New
          </Button>
          <Button variant="outline" size="icon" onClick={loadFiles}>
            <RefreshCw className="h-4 w-4" />
          </Button>
        </div>

        <NotebookSidebar
          files={files}
          currentFolder={currentFolder}
          isLoading={isLoadingFiles}
          onNavigate={navigateToFolder}
          onOpenNotebook={openNotebook}
          onRefresh={loadFiles}
        />
      </div>

      {/* Main content */}
      <div className="flex-1 flex flex-col">
        {notebook && notebookPath ? (
          <NotebookEditor
            notebook={notebook}
            path={notebookPath}
            isDirty={isDirty}
            activeCellId={activeCellId}
            executingCellId={executingCellId}
            kernelStatus={kernelStatus}
            onClose={closeNotebook}
            onSave={handleSaveNotebook}
            onAddCell={addCell}
            onDeleteCell={deleteCell}
            onUpdateCellSource={updateCellSource}
            onMoveCell={moveCell}
            onReorderCells={reorderCells}
            onExecuteCell={executeCell}
            onExecuteAll={executeAllCells}
            onInterrupt={interruptKernel}
            onRestart={restartKernel}
            onSetActiveCell={setActiveCellId}
          />
        ) : (
          <div className="flex-1 flex items-center justify-center text-muted-foreground">
            <div className="text-center">
              <FileText className="h-12 w-12 mx-auto mb-4 opacity-50" />
              <p>Select a notebook or create a new one</p>
            </div>
          </div>
        )}
      </div>

      {/* New Notebook Dialog */}
      <Dialog open={showNewNotebook} onOpenChange={setShowNewNotebook}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>New Notebook</DialogTitle>
          </DialogHeader>
          <div className="py-4">
            <Label htmlFor="name">Name</Label>
            <Input
              id="name"
              value={newNotebookName}
              onChange={(e) => setNewNotebookName(e.target.value)}
              placeholder="my_notebook"
              onKeyDown={(e) => e.key === "Enter" && handleCreateNotebook()}
            />
            {currentFolder && (
              <p className="text-sm text-muted-foreground mt-2">
                Location: {currentFolder}/
              </p>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowNewNotebook(false)}>
              Cancel
            </Button>
            <Button onClick={handleCreateNotebook}>Create</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
