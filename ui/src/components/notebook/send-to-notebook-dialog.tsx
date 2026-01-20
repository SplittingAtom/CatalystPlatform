"use client";

import { useState, useEffect } from "react";
import { Folder, FileText, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Checkbox } from "@/components/ui/checkbox";
import { ScrollArea } from "@/components/ui/scroll-area";
import { cn } from "@/lib/utils";
import { listFiles, sendToNotebook } from "@/lib/notebook-api";
import type { FileListResponse, NotebookFileInfo, SendToNotebookRequest } from "@/types/notebook";

interface SendToNotebookDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  code: string;
  sourceModule: "wrangling" | "query" | "bi";
  sourceTable?: string;
  onSuccess?: (notebookPath: string) => void;
}

export function SendToNotebookDialog({
  open,
  onOpenChange,
  code,
  sourceModule,
  sourceTable,
  onSuccess,
}: SendToNotebookDialogProps) {
  const [mode, setMode] = useState<"new" | "existing">("new");
  const [newName, setNewName] = useState("");
  const [selectedFolder, setSelectedFolder] = useState("");
  const [selectedNotebook, setSelectedNotebook] = useState<string | null>(null);
  const [includeContext, setIncludeContext] = useState(true);
  const [openAfter, setOpenAfter] = useState(true);
  const [files, setFiles] = useState<FileListResponse | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Load files when dialog opens
  useEffect(() => {
    if (open) {
      loadFiles("");
      // Generate a default name based on source
      const timestamp = new Date().toISOString().slice(0, 10).replace(/-/g, "");
      setNewName(`${sourceModule}_${timestamp}`);
    }
  }, [open, sourceModule]);

  const loadFiles = async (folder: string) => {
    try {
      const response = await listFiles(folder);
      setFiles(response);
      setSelectedFolder(folder);
    } catch (error) {
      console.error("Failed to load files:", error);
    }
  };

  const handleSend = async () => {
    setIsLoading(true);
    setError(null);

    try {
      const request: SendToNotebookRequest = {
        code,
        source_module: sourceModule,
        source_table: sourceTable,
        include_context: includeContext,
        open_after: openAfter,
      };

      if (mode === "new") {
        if (!newName.trim()) {
          setError("Please enter a notebook name");
          setIsLoading(false);
          return;
        }
        request.new_notebook = {
          name: newName,
          folder: selectedFolder,
        };
      } else {
        if (!selectedNotebook) {
          setError("Please select a notebook");
          setIsLoading(false);
          return;
        }
        request.notebook_path = selectedNotebook;
      }

      const result = await sendToNotebook(request);
      onOpenChange(false);
      onSuccess?.(result.notebook_path);
    } catch (error) {
      setError(String(error));
    } finally {
      setIsLoading(false);
    }
  };

  // Get notebooks from files
  const notebooks =
    files?.items.filter(
      (item): item is NotebookFileInfo => !("is_folder" in item)
    ) || [];

  const folders =
    files?.items.filter((item) => "is_folder" in item && item.is_folder) || [];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>Send to Notebook</DialogTitle>
        </DialogHeader>

        <div className="space-y-4 py-4">
          {/* Mode selection */}
          <RadioGroup
            value={mode}
            onValueChange={(v) => setMode(v as "new" | "existing")}
          >
            <div className="flex items-center space-x-2">
              <RadioGroupItem value="new" id="new" />
              <Label htmlFor="new">Create new notebook</Label>
            </div>
            <div className="flex items-center space-x-2">
              <RadioGroupItem value="existing" id="existing" />
              <Label htmlFor="existing">Add to existing notebook</Label>
            </div>
          </RadioGroup>

          {/* New notebook form */}
          {mode === "new" && (
            <div className="space-y-3 pl-6">
              <div>
                <Label htmlFor="name">Name</Label>
                <Input
                  id="name"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder="my_notebook"
                />
              </div>
              <div>
                <Label>Folder</Label>
                <div className="flex items-center gap-2 mt-1">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => loadFiles("")}
                    className={cn(!selectedFolder && "bg-accent")}
                  >
                    Root
                  </Button>
                  {folders.map((folder) => (
                    <Button
                      key={folder.path}
                      variant="outline"
                      size="sm"
                      onClick={() => loadFiles(folder.path)}
                      className={cn(
                        selectedFolder === folder.path && "bg-accent"
                      )}
                    >
                      <Folder className="h-3 w-3 mr-1" />
                      {folder.name}
                    </Button>
                  ))}
                </div>
                {selectedFolder && (
                  <p className="text-xs text-muted-foreground mt-1">
                    /{selectedFolder}/
                  </p>
                )}
              </div>
            </div>
          )}

          {/* Existing notebook selection */}
          {mode === "existing" && (
            <div className="pl-6">
              <Label>Select notebook</Label>
              <ScrollArea className="h-48 border rounded-md mt-1">
                <div className="p-2 space-y-1">
                  {/* Folder navigation */}
                  {selectedFolder && (
                    <button
                      className="w-full flex items-center gap-2 px-2 py-1.5 rounded text-left hover:bg-accent text-muted-foreground text-sm"
                      onClick={() => {
                        const parent = selectedFolder
                          .split("/")
                          .slice(0, -1)
                          .join("/");
                        loadFiles(parent);
                      }}
                    >
                      ← Back
                    </button>
                  )}

                  {/* Folders */}
                  {folders.map((folder) => (
                    <button
                      key={folder.path}
                      className="w-full flex items-center gap-2 px-2 py-1.5 rounded text-left hover:bg-accent"
                      onClick={() => loadFiles(folder.path)}
                    >
                      <Folder className="h-4 w-4 text-amber-500" />
                      <span>{folder.name}</span>
                    </button>
                  ))}

                  {/* Notebooks */}
                  {notebooks.map((nb) => (
                    <button
                      key={nb.path}
                      className={cn(
                        "w-full flex items-center gap-2 px-2 py-1.5 rounded text-left hover:bg-accent",
                        selectedNotebook === nb.path && "bg-accent"
                      )}
                      onClick={() => setSelectedNotebook(nb.path)}
                    >
                      <FileText className="h-4 w-4 text-blue-400" />
                      <span>{nb.name}</span>
                    </button>
                  ))}

                  {notebooks.length === 0 && folders.length === 0 && (
                    <p className="text-sm text-muted-foreground text-center py-4">
                      No notebooks found
                    </p>
                  )}
                </div>
              </ScrollArea>
            </div>
          )}

          {/* Options */}
          <div className="space-y-2 pt-2 border-t">
            <div className="flex items-center space-x-2">
              <Checkbox
                id="context"
                checked={includeContext}
                onCheckedChange={(v) => setIncludeContext(v === true)}
              />
              <Label htmlFor="context" className="font-normal">
                Include table context (auto-import)
              </Label>
            </div>
            <div className="flex items-center space-x-2">
              <Checkbox
                id="open"
                checked={openAfter}
                onCheckedChange={(v) => setOpenAfter(v === true)}
              />
              <Label htmlFor="open" className="font-normal">
                Open notebook after sending
              </Label>
            </div>
          </div>

          {/* Error */}
          {error && (
            <p className="text-sm text-destructive">{error}</p>
          )}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSend} disabled={isLoading}>
            {isLoading ? "Sending..." : "Send to Notebook"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
