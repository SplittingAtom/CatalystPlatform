"use client";

import { useState, useEffect, useCallback, useRef, useMemo } from "react";
import CodeMirror from "@uiw/react-codemirror";
import { StreamLanguage } from "@codemirror/language";
import { dockerFile } from "@codemirror/legacy-modes/mode/dockerfile";
import { shell } from "@codemirror/legacy-modes/mode/shell";
import { EditorView } from "@codemirror/view";
import { useTheme } from "next-themes";
import { Loader2, RefreshCw, Save, Undo2, AlertTriangle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { BuildLogPanel } from "./build-log-panel";
import {
  getTerminalFiles,
  updateTerminalFile,
  triggerRebuild,
  getBuildStatus,
  type TerminalFile,
  type TerminalFiles,
  type BuildStatus,
} from "@/lib/terminal-config-api";

const FILE_TABS: { key: TerminalFile; label: string }[] = [
  { key: "dockerfile", label: "Dockerfile" },
  { key: "entrypoint", label: "Entrypoint" },
  { key: "bashrc", label: "Shell Profile" },
];

const FILE_EXTENSIONS: Record<TerminalFile, ReturnType<typeof StreamLanguage.define>> = {
  dockerfile: StreamLanguage.define(dockerFile),
  entrypoint: StreamLanguage.define(shell),
  bashrc: StreamLanguage.define(shell),
};

interface ContainerStatus {
  enabled: boolean;
  status: "online" | "offline" | "disabled" | "checking";
}

export function TerminalConfigSection() {
  const { resolvedTheme } = useTheme();

  // File state
  const [originalFiles, setOriginalFiles] = useState<TerminalFiles | null>(null);
  const [editedFiles, setEditedFiles] = useState<TerminalFiles | null>(null);
  const [activeFile, setActiveFile] = useState<TerminalFile>("dockerfile");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Container status
  const [containerStatus, setContainerStatus] = useState<ContainerStatus>({
    enabled: false,
    status: "checking",
  });

  // Build state
  const [buildStatus, setBuildStatus] = useState<BuildStatus | null>(null);
  const [buildLogExpanded, setBuildLogExpanded] = useState(false);
  const [rebuilding, setRebuilding] = useState(false);
  const [confirmDialogOpen, setConfirmDialogOpen] = useState(false);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const hasUnsavedChanges = useMemo(() => {
    if (!originalFiles || !editedFiles) return false;
    return (
      originalFiles.dockerfile !== editedFiles.dockerfile ||
      originalFiles.entrypoint !== editedFiles.entrypoint ||
      originalFiles.bashrc !== editedFiles.bashrc
    );
  }, [originalFiles, editedFiles]);

  const currentFileChanged = useMemo(() => {
    if (!originalFiles || !editedFiles) return false;
    return originalFiles[activeFile] !== editedFiles[activeFile];
  }, [originalFiles, editedFiles, activeFile]);

  const loadFiles = useCallback(async () => {
    setLoading(true);
    setError(null);
    const result = await getTerminalFiles();
    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setOriginalFiles(result.data);
      setEditedFiles(result.data);
    }
    setLoading(false);
  }, []);

  const checkContainerStatus = useCallback(async () => {
    setContainerStatus((prev) => ({ ...prev, status: "checking" }));
    try {
      const apiBase = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
      const resp = await fetch(`${apiBase}/terminal/status`);
      const data = await resp.json();
      setContainerStatus({
        enabled: data.enabled ?? false,
        status: data.status ?? "offline",
      });
    } catch {
      setContainerStatus({ enabled: false, status: "offline" });
    }
  }, []);

  // Load files and status on mount
  useEffect(() => {
    loadFiles();
    checkContainerStatus();
  }, [loadFiles, checkContainerStatus]);

  // Cleanup poll on unmount
  useEffect(() => {
    return () => {
      if (pollRef.current) {
        clearInterval(pollRef.current);
      }
    };
  }, []);

  const handleEditorChange = useCallback(
    (value: string) => {
      setEditedFiles((prev) =>
        prev ? { ...prev, [activeFile]: value } : null
      );
    },
    [activeFile]
  );

  async function handleSave() {
    if (!editedFiles || !originalFiles) return;
    setSaving(true);
    setError(null);

    // Save only the files that changed
    const filesToSave: TerminalFile[] = (["dockerfile", "entrypoint", "bashrc"] as const).filter(
      (f) => originalFiles[f] !== editedFiles[f]
    );

    for (const file of filesToSave) {
      const result = await updateTerminalFile(file, editedFiles[file]);
      if (result.error) {
        setError(`Failed to save ${file}: ${result.error}`);
        setSaving(false);
        return;
      }
    }

    setOriginalFiles(editedFiles);
    setSaving(false);
  }

  function handleRevert() {
    if (originalFiles) {
      setEditedFiles(originalFiles);
    }
  }

  async function handleRebuild() {
    setConfirmDialogOpen(false);
    setRebuilding(true);
    setBuildLogExpanded(true);
    setError(null);

    const result = await triggerRebuild();
    if (result.error) {
      setError(result.error);
      setRebuilding(false);
      return;
    }

    if (!result.data) {
      setRebuilding(false);
      return;
    }

    const buildId = result.data.build_id;
    setBuildStatus({
      build_id: buildId,
      status: "building",
      logs: "",
      started_at: Date.now() / 1000,
      completed_at: null,
      duration_seconds: null,
    });

    // Clear any previous poll before starting a new one
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
    // Poll for build status
    pollRef.current = setInterval(async () => {
      const statusResult = await getBuildStatus(buildId);
      if (statusResult.data) {
        setBuildStatus(statusResult.data);
        if (statusResult.data.status !== "building") {
          if (pollRef.current) {
            clearInterval(pollRef.current);
            pollRef.current = null;
          }
          setRebuilding(false);
          checkContainerStatus();
        }
      }
    }, 2000);
  }

  const cmTheme = resolvedTheme === "dark" || resolvedTheme === "tokyo-night" ? "dark" : "light";

  const extensions = useMemo(
    () => [EditorView.lineWrapping, FILE_EXTENSIONS[activeFile]],
    [activeFile]
  );

  const statusDot = {
    online: "bg-green-500",
    offline: "bg-red-500",
    disabled: "bg-zinc-400",
    checking: "bg-yellow-500",
  }[containerStatus.status];

  const statusLabel = {
    online: "Online",
    offline: "Offline",
    disabled: "Disabled",
    checking: "Checking...",
  }[containerStatus.status];

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12 text-muted-foreground">
        <Loader2 className="h-5 w-5 animate-spin mr-2" />
        Loading terminal configuration...
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Header bar: container status + rebuild button */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <span className="text-sm font-medium">Container:</span>
          <span className={`h-2 w-2 rounded-full ${statusDot}`} />
          <span className="text-sm text-muted-foreground">{statusLabel}</span>
        </div>
        <Button
          onClick={() => setConfirmDialogOpen(true)}
          disabled={rebuilding}
          variant="default"
          size="sm"
        >
          {rebuilding ? (
            <Loader2 className="h-4 w-4 animate-spin mr-2" />
          ) : (
            <RefreshCw className="h-4 w-4 mr-2" />
          )}
          Rebuild & Restart
        </Button>
      </div>

      {/* Error display */}
      {error && (
        <div className="flex items-start gap-2 p-3 rounded-md bg-destructive/10 text-destructive text-sm">
          <AlertTriangle className="h-4 w-4 mt-0.5 flex-shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* File tabs */}
      <Tabs value={activeFile} onValueChange={(v) => setActiveFile(v as TerminalFile)}>
        <TabsList>
          {FILE_TABS.map((tab) => (
            <TabsTrigger key={tab.key} value={tab.key}>
              {tab.label}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>

      {/* CodeMirror editor */}
      <div className="border rounded-md overflow-hidden">
        <CodeMirror
          value={editedFiles?.[activeFile] ?? ""}
          height="400px"
          extensions={extensions}
          onChange={handleEditorChange}
          theme={cmTheme}
          basicSetup={{
            lineNumbers: true,
            highlightActiveLineGutter: true,
            highlightActiveLine: true,
            foldGutter: true,
            bracketMatching: true,
            closeBrackets: true,
            indentOnInput: true,
            searchKeymap: true,
            foldKeymap: true,
          }}
          className="text-sm"
        />
      </div>

      {/* Save / Revert bar */}
      <div className="flex items-center gap-2">
        <Button
          onClick={handleSave}
          disabled={!hasUnsavedChanges || saving}
          size="sm"
        >
          {saving ? (
            <Loader2 className="h-4 w-4 animate-spin mr-2" />
          ) : (
            <Save className="h-4 w-4 mr-2" />
          )}
          Save
        </Button>
        <Button
          onClick={handleRevert}
          disabled={!hasUnsavedChanges}
          variant="outline"
          size="sm"
        >
          <Undo2 className="h-4 w-4 mr-2" />
          Revert
        </Button>
        {hasUnsavedChanges && (
          <Badge variant="secondary" className="ml-2 text-xs">
            {currentFileChanged ? "Unsaved changes" : "Unsaved changes (other files)"}
          </Badge>
        )}
      </div>

      {/* Build output */}
      <BuildLogPanel
        buildStatus={buildStatus}
        expanded={buildLogExpanded}
        onToggle={() => setBuildLogExpanded((v) => !v)}
      />

      {/* Confirm rebuild dialog */}
      <AlertDialog open={confirmDialogOpen} onOpenChange={setConfirmDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Rebuild Terminal Container?</AlertDialogTitle>
            <AlertDialogDescription>
              This will rebuild and restart the terminal container. Active terminal
              sessions will be disconnected. The build may take a few minutes.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={handleRebuild}>
              Rebuild & Restart
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
