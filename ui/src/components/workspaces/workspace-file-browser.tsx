"use client";

import { useCallback, useEffect, useState } from "react";
import { ArrowUp, FileText, Folder, Home, RefreshCw } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import {
  listWorkspaceFiles,
  readWorkspaceFile,
  type WorkspaceFileEntry,
} from "@/lib/api/compute";

const ROOT = "/home/workspace";

interface Props {
  workspaceId: string;
  workspaceName: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function WorkspaceFileBrowser({
  workspaceId,
  workspaceName,
  open,
  onOpenChange,
}: Props) {
  const [path, setPath] = useState(ROOT);
  const [entries, setEntries] = useState<WorkspaceFileEntry[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedFile, setSelectedFile] = useState<string | null>(null);
  const [fileContent, setFileContent] = useState<string>("");
  const [fileLoading, setFileLoading] = useState(false);

  const loadDir = useCallback(
    async (target: string) => {
      setLoading(true);
      setError(null);
      const r = await listWorkspaceFiles(workspaceId, target);
      setLoading(false);
      if (r.error) {
        setError(r.error);
        setEntries([]);
        return;
      }
      if (r.data) {
        setPath(r.data.path);
        setEntries(r.data.entries);
      }
    },
    [workspaceId],
  );

  useEffect(() => {
    if (open) {
      setSelectedFile(null);
      setFileContent("");
      loadDir(ROOT);
    }
  }, [open, loadDir]);

  function navigateInto(entry: WorkspaceFileEntry) {
    if (entry.type === "dir") {
      setSelectedFile(null);
      setFileContent("");
      loadDir(`${path}/${entry.name}`);
    } else {
      openFile(`${path}/${entry.name}`);
    }
  }

  async function openFile(filePath: string) {
    setSelectedFile(filePath);
    setFileContent("");
    setFileLoading(true);
    const r = await readWorkspaceFile(workspaceId, filePath);
    setFileLoading(false);
    if (r.error) {
      setFileContent(`[error] ${r.error}`);
      return;
    }
    if (r.data) setFileContent(r.data.content);
  }

  function goUp() {
    if (path === ROOT || !path.includes("/")) return;
    const parent = path.slice(0, path.lastIndexOf("/")) || ROOT;
    loadDir(parent.startsWith(ROOT) ? parent : ROOT);
  }

  function formatSize(bytes: number): string {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-5xl h-[80vh] flex flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Folder className="h-4 w-4" /> Files — {workspaceName}
          </DialogTitle>
        </DialogHeader>

        <div className="flex items-center gap-2 text-xs">
          <Button
            size="sm"
            variant="ghost"
            onClick={goUp}
            disabled={path === ROOT}
          >
            <ArrowUp className="h-3.5 w-3.5" />
          </Button>
          <Button size="sm" variant="ghost" onClick={() => loadDir(ROOT)}>
            <Home className="h-3.5 w-3.5" />
          </Button>
          <Button size="sm" variant="ghost" onClick={() => loadDir(path)}>
            <RefreshCw className="h-3.5 w-3.5" />
          </Button>
          <span className="font-mono text-muted-foreground truncate flex-1">
            {path}
          </span>
        </div>

        {error && (
          <div className="rounded-md bg-red-500/10 border border-red-500/40 p-2 text-xs text-red-700 dark:text-red-400">
            {error}
          </div>
        )}

        <div className="grid grid-cols-2 gap-3 flex-1 overflow-hidden">
          {/* Directory list */}
          <div className="border rounded-md overflow-y-auto">
            {loading ? (
              <div className="p-3 text-xs text-muted-foreground">Loading…</div>
            ) : entries.length === 0 ? (
              <div className="p-3 text-xs text-muted-foreground">
                (empty directory)
              </div>
            ) : (
              <table className="w-full text-xs">
                <tbody>
                  {entries.map((entry) => (
                    <tr
                      key={entry.name}
                      className="hover:bg-muted cursor-pointer border-b last:border-b-0"
                      onClick={() => navigateInto(entry)}
                    >
                      <td className="p-2 w-6">
                        {entry.type === "dir" ? (
                          <Folder className="h-3.5 w-3.5 text-blue-500" />
                        ) : (
                          <FileText className="h-3.5 w-3.5 text-muted-foreground" />
                        )}
                      </td>
                      <td className="p-2 font-mono truncate">{entry.name}</td>
                      <td className="p-2 text-right text-muted-foreground">
                        {entry.type === "file" ? formatSize(entry.size) : ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>

          {/* File preview */}
          <div className="border rounded-md overflow-hidden flex flex-col">
            {selectedFile ? (
              <>
                <div className="p-2 text-xs text-muted-foreground font-mono truncate border-b bg-muted">
                  {selectedFile}
                </div>
                {fileLoading ? (
                  <div className="p-3 text-xs text-muted-foreground">
                    Loading…
                  </div>
                ) : (
                  <pre className="p-3 text-xs font-mono overflow-auto flex-1 whitespace-pre-wrap">
                    {fileContent}
                  </pre>
                )}
              </>
            ) : (
              <div className="flex items-center justify-center h-full text-xs text-muted-foreground p-6 text-center">
                Select a file to preview (max 1 MB).
              </div>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
