"use client";

import { useState, useEffect, useCallback } from "react";
import { DndContext, useSensor, useSensors, PointerSensor } from "@dnd-kit/core";
import { FunctionList } from "./function-list";
import { FunctionEditor } from "./function-editor";
import { FunctionTester } from "./function-tester";
import { FunctionResultDialog } from "./function-result-dialog";
import { GistsPalette } from "./gists-palette";
import { CreateFunctionDialog } from "./create-function-dialog";
import { Code2, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  listFunctions,
  getFunction,
  updateFunction,
  deleteFunction,
  testFunction,
} from "@/lib/functions-api";
import type {
  Function,
  FunctionSummary,
  FunctionInvokeResponse,
  FunctionStatus,
} from "@/types/functions";

export function FunctionsTab() {
  // DnD sensors
  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: {
        distance: 8,
      },
    })
  );

  // Function list state
  const [functions, setFunctions] = useState<FunctionSummary[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [hasMore, setHasMore] = useState(false);

  // Selected function state
  const [selectedFunction, setSelectedFunction] = useState<Function | null>(
    null
  );
  const [isLoadingFunction, setIsLoadingFunction] = useState(false);
  const [code, setCode] = useState("");
  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
  const [isSaving, setIsSaving] = useState(false);

  // Test/result state
  const [isTesting, setIsTesting] = useState(false);
  const [testResult, setTestResult] = useState<FunctionInvokeResponse | null>(
    null
  );
  const [resultDialogOpen, setResultDialogOpen] = useState(false);

  // Create dialog state
  const [createDialogOpen, setCreateDialogOpen] = useState(false);

  // Fetch functions list
  const fetchFunctions = useCallback(async () => {
    setIsLoading(true);
    setError(null);

    const result = await listFunctions({
      scope: "my",
      search: search || undefined,
      page,
      limit: 20,
      sort_by: "updated",
      sort_order: "desc",
    });

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setFunctions(result.data.functions);
      setTotalCount(result.data.total);
      setHasMore(result.data.has_more);
    }

    setIsLoading(false);
  }, [search, page]);

  useEffect(() => {
    fetchFunctions();
  }, [fetchFunctions]);

  // Load selected function details
  const handleSelectFunction = async (func: FunctionSummary) => {
    // Warn about unsaved changes
    if (hasUnsavedChanges) {
      const confirm = window.confirm(
        "You have unsaved changes. Discard them?"
      );
      if (!confirm) return;
    }

    setIsLoadingFunction(true);
    setSelectedFunction(null);
    setCode("");
    setHasUnsavedChanges(false);
    setTestResult(null);

    const result = await getFunction(func.id);

    if (result.error) {
      console.error("Error loading function:", result.error);
    } else if (result.data) {
      setSelectedFunction(result.data);
      setCode(result.data.code);
    }

    setIsLoadingFunction(false);
  };

  // Handle code changes
  const handleCodeChange = (newCode: string) => {
    setCode(newCode);
    setHasUnsavedChanges(newCode !== selectedFunction?.code);
  };

  // Save function
  const handleSave = async () => {
    if (!selectedFunction) return;

    setIsSaving(true);

    const result = await updateFunction(selectedFunction.id, {
      code,
      change_reason: "Code update from editor",
    });

    if (result.error) {
      console.error("Save failed:", result.error);
    } else if (result.data) {
      setSelectedFunction(result.data);
      setHasUnsavedChanges(false);
      // Refresh list to show updated timestamp
      fetchFunctions();
    }

    setIsSaving(false);
  };

  // Toggle function status
  const handleToggleStatus = async (
    func: FunctionSummary,
    newStatus: FunctionStatus
  ) => {
    const result = await updateFunction(func.id, { status: newStatus });

    if (result.error) {
      console.error("Error updating status:", result.error);
    } else {
      // Refresh list
      fetchFunctions();
      // Update selected if it's the same function
      if (selectedFunction?.id === func.id && result.data) {
        setSelectedFunction(result.data);
      }
    }
  };

  // Delete function
  const handleDelete = async (func: FunctionSummary) => {
    const confirm = window.confirm(
      `Are you sure you want to delete "${func.name}"? This cannot be undone.`
    );
    if (!confirm) return;

    const result = await deleteFunction(func.id);

    if (result.error) {
      console.error("Delete failed:", result.error);
    } else {
      // Clear selection if this was the selected function
      if (selectedFunction?.id === func.id) {
        setSelectedFunction(null);
        setCode("");
        setHasUnsavedChanges(false);
      }
      // Refresh list
      fetchFunctions();
    }
  };

  // Test function
  const handleTest = async (parameters: Record<string, unknown>) => {
    if (!selectedFunction) return;

    setIsTesting(true);
    setTestResult(null);

    const result = await testFunction(selectedFunction.id, { parameters });

    if (result.error) {
      console.error("Test failed:", result.error);
    } else if (result.data) {
      setTestResult(result.data);
      setResultDialogOpen(true);
    }

    setIsTesting(false);
  };

  // Handle function created
  const handleFunctionCreated = (func: Function) => {
    fetchFunctions();
    setSelectedFunction(func);
    setCode(func.code);
    setHasUnsavedChanges(false);
  };

  // Insert table reference from drag-drop
  const handleInsertTable = (tablePath: string) => {
    const insertText = `load_table("${tablePath}")`;
    // Insert at cursor or append
    setCode((prev) => {
      if (!prev) return insertText;
      return prev + "\n" + insertText;
    });
    setHasUnsavedChanges(true);
  };

  // Insert gist code
  const handleInsertGist = (gistCode: string) => {
    setCode((prev) => {
      if (!prev) return gistCode;
      // Insert as a comment showing it was imported
      return prev + "\n\n# --- Imported from Gist ---\n" + gistCode;
    });
    setHasUnsavedChanges(true);
  };

  return (
    <DndContext sensors={sensors}>
      <div className="h-full flex flex-col">
        <div className="flex-1 flex min-h-0">
          {/* Left Panel: Function List */}
          <div className="w-64 flex-shrink-0">
            <FunctionList
            functions={functions}
            isLoading={isLoading}
            error={error}
            search={search}
            onSearchChange={(value) => {
              setSearch(value);
              setPage(1);
            }}
            selectedId={selectedFunction?.id}
            onSelect={handleSelectFunction}
            onToggleStatus={handleToggleStatus}
            onDelete={handleDelete}
            onCreateNew={() => setCreateDialogOpen(true)}
            totalCount={totalCount}
            page={page}
            hasMore={hasMore}
            onPageChange={setPage}
          />
        </div>

        {/* Center Panel: Code Editor + Tester OR Playground */}
        <div className="flex-1 min-w-0 flex flex-col">
          {selectedFunction || isLoadingFunction ? (
            <>
              {/* Code Editor */}
              <div className="flex-1 min-h-0">
                <FunctionEditor
                  func={selectedFunction}
                  code={code}
                  onCodeChange={handleCodeChange}
                  isLoading={isLoadingFunction}
                  hasUnsavedChanges={hasUnsavedChanges}
                  onSave={handleSave}
                  isSaving={isSaving}
                  onInsertTable={handleInsertTable}
                />
              </div>

              {/* Test Panel */}
              {selectedFunction && (
                <div className="border-t h-[200px] flex-shrink-0">
                  <FunctionTester
                    func={selectedFunction}
                    onTest={handleTest}
                    isTesting={isTesting}
                  />
                </div>
              )}
            </>
          ) : (
            /* Empty State - shown when no function selected */
            <div className="flex-1 flex items-center justify-center bg-muted/30">
              <div className="text-center space-y-4 max-w-md px-8">
                <div className="mx-auto w-16 h-16 rounded-full bg-muted flex items-center justify-center">
                  <Code2 className="h-8 w-8 text-muted-foreground" />
                </div>
                <div className="space-y-2">
                  <h3 className="text-lg font-medium">No function selected</h3>
                  <p className="text-sm text-muted-foreground">
                    Select a function from the list to view and edit its code,
                    or create a new function to get started.
                  </p>
                </div>
                <Button onClick={() => setCreateDialogOpen(true)}>
                  <Plus className="h-4 w-4 mr-2" />
                  New Function
                </Button>
              </div>
            </div>
          )}
        </div>

        {/* Right Panel: Database Tree + Python Gists */}
        <div className="w-72 flex-shrink-0">
          <GistsPalette
            onInsertCode={handleInsertGist}
            onInsertTable={handleInsertTable}
          />
          </div>
        </div>

        {/* Result Dialog */}
        <FunctionResultDialog
          open={resultDialogOpen}
          onOpenChange={setResultDialogOpen}
          result={testResult}
          functionName={selectedFunction?.name}
        />

        {/* Create Function Dialog */}
        <CreateFunctionDialog
          open={createDialogOpen}
          onOpenChange={setCreateDialogOpen}
          onCreated={handleFunctionCreated}
        />
      </div>
    </DndContext>
  );
}
