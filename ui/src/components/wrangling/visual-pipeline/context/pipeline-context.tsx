"use client";

/**
 * Pipeline Context
 * Provides pipeline state and actions to child components
 */

import {
  createContext,
  useContext,
  useReducer,
  useCallback,
  useRef,
  useMemo,
  ReactNode,
} from "react";
import {
  PipelineState,
  PipelineNode,
  OperationType,
  ColumnInfo,
  WranglingEngine,
} from "../types";
import {
  pipelineReducer,
  initialPipelineState,
  PipelineAction,
  getEnabledOperations,
} from "../state/pipeline-reducer";
import {
  startSession,
  executeOperations,
  undoOperation,
  resetSession,
  generateCode,
  logWorkload,
} from "@/lib/api";

// ============================================================================
// Context Types
// ============================================================================

interface PipelineContextValue {
  // State
  state: PipelineState;

  // Derived state
  sourceSchema: ColumnInfo[];
  currentSchema: ColumnInfo[];
  selectedNode: PipelineNode | null;
  enabledNodeCount: number;

  // Source actions
  setSourceTable: (table: string) => Promise<void>;
  clearSource: () => void;

  // Engine actions
  setEngine: (engine: WranglingEngine) => void;

  // Node actions
  addNode: (operationType: OperationType, afterNodeId?: string) => void;
  removeNode: (nodeId: string) => void;
  updateNodeConfig: (nodeId: string, config: Record<string, unknown>) => void;
  toggleNode: (nodeId: string) => void;
  selectNode: (nodeId: string | null) => void;
  moveNode: (nodeId: string, newIndex: number) => void;

  // Pipeline actions
  clearPipeline: () => void;
  executePreview: () => Promise<void>;
  applyOperations: () => Promise<void>;
  undo: () => Promise<void>;
  reset: () => Promise<void>;
  getCode: () => Promise<string>;
  getFunctionCode: (functionName?: string) => Promise<string>;

  // Utility
  getOperationsForApi: () => Array<{ type: string; config: Record<string, unknown>; enabled: boolean }>;
}

const PipelineContext = createContext<PipelineContextValue | null>(null);

// ============================================================================
// Provider
// ============================================================================

interface PipelineProviderProps {
  children: ReactNode;
  onSessionChange?: (sessionId: string | null) => void;
  onPreviewUpdate?: (data: Record<string, unknown[]>, rowCount: number) => void;
}

export function PipelineProvider({
  children,
  onSessionChange,
  onPreviewUpdate,
}: PipelineProviderProps) {
  const [state, dispatch] = useReducer(pipelineReducer, initialPipelineState);

  // Ref to track debounce timer
  const previewTimerRef = useRef<NodeJS.Timeout | null>(null);

  // Derived state
  const sourceSchema = state.sourceSchema;

  const currentSchema = useMemo(() => {
    // Return the output schema of the last node, or source schema if no nodes
    if (state.nodes.length === 0) return state.sourceSchema;
    const lastNode = state.nodes[state.nodes.length - 1];
    return lastNode.outputSchema || state.sourceSchema;
  }, [state.nodes, state.sourceSchema]);

  const selectedNode = useMemo(() => {
    if (!state.selectedNodeId) return null;
    return state.nodes.find((n) => n.id === state.selectedNodeId) || null;
  }, [state.nodes, state.selectedNodeId]);

  const enabledNodeCount = useMemo(
    () => state.nodes.filter((n) => n.enabled).length,
    [state.nodes]
  );

  // -------------------------------------------------------------------------
  // Source Actions
  // -------------------------------------------------------------------------

  const setSourceTable = useCallback(async (table: string) => {
    dispatch({ type: "SET_LOADING", payload: true });
    dispatch({ type: "SET_ERROR", payload: null });

    try {
      // Use the current engine from state
      const result = await startSession(table, state.engine);

      if (result.error) {
        dispatch({ type: "SET_ERROR", payload: result.error });
        return;
      }

      if (result.data) {
        dispatch({
          type: "SET_SOURCE",
          payload: {
            table,
            sessionId: result.data.session_id,
            schema: result.data.schema,
            data: result.data.data,
            rowCount: result.data.row_count,
            engine: result.data.engine,
          },
        });

        onSessionChange?.(result.data.session_id);
        onPreviewUpdate?.(result.data.data, result.data.row_count);

        logWorkload("wrangling", "visual_session_started", {
          table,
          rows: result.data.row_count,
          engine: result.data.engine,
        });
      }
    } catch (err) {
      dispatch({ type: "SET_ERROR", payload: String(err) });
    } finally {
      dispatch({ type: "SET_LOADING", payload: false });
    }
  }, [onSessionChange, onPreviewUpdate, state.engine]);

  const clearSource = useCallback(() => {
    dispatch({ type: "CLEAR_SOURCE" });
    onSessionChange?.(null);
  }, [onSessionChange]);

  const setEngine = useCallback((engine: WranglingEngine) => {
    dispatch({ type: "SET_ENGINE", payload: { engine } });
  }, []);

  // -------------------------------------------------------------------------
  // Node Actions
  // -------------------------------------------------------------------------

  const addNode = useCallback((operationType: OperationType, afterNodeId?: string) => {
    dispatch({ type: "ADD_NODE", payload: { operationType, afterNodeId } });
    // Trigger debounced preview
    schedulePreview();
  }, []);

  const removeNode = useCallback((nodeId: string) => {
    dispatch({ type: "REMOVE_NODE", payload: { nodeId } });
    schedulePreview();
  }, []);

  const updateNodeConfig = useCallback((nodeId: string, config: Record<string, unknown>) => {
    dispatch({ type: "UPDATE_NODE_CONFIG", payload: { nodeId, config } });
    schedulePreview();
  }, []);

  const toggleNode = useCallback((nodeId: string) => {
    dispatch({ type: "TOGGLE_NODE", payload: { nodeId } });
    schedulePreview();
  }, []);

  const selectNode = useCallback((nodeId: string | null) => {
    dispatch({ type: "SELECT_NODE", payload: { nodeId } });
  }, []);

  const moveNode = useCallback((nodeId: string, newIndex: number) => {
    dispatch({ type: "MOVE_NODE", payload: { nodeId, newIndex } });
    schedulePreview();
  }, []);

  // -------------------------------------------------------------------------
  // Pipeline Actions
  // -------------------------------------------------------------------------

  const clearPipeline = useCallback(() => {
    dispatch({ type: "CLEAR_PIPELINE" });
  }, []);

  // Debounced preview execution
  const schedulePreview = useCallback(() => {
    if (previewTimerRef.current) {
      clearTimeout(previewTimerRef.current);
    }
    previewTimerRef.current = setTimeout(() => {
      executePreviewInternal();
    }, 500); // 500ms debounce
  }, []);

  const executePreviewInternal = useCallback(async (sessionIdOverride?: string) => {
    const sessionId = sessionIdOverride || state.sessionId;
    if (!sessionId || state.nodes.length === 0) return;

    const operations = getEnabledOperations(state.nodes);
    if (operations.length === 0) {
      // No enabled operations, reset to source data
      if (state.sourceSchema.length > 0) {
        // Would need to fetch original data again or cache it
        return;
      }
      return;
    }

    dispatch({ type: "SET_LOADING", payload: true });

    try {
      const result = await executeOperations(sessionId, operations, true, 1000);

      // Check for session expiry error
      const errorMessage = result.error || result.data?.error || "";
      const isSessionExpired =
        errorMessage.toLowerCase().includes("session not found") ||
        errorMessage.includes("404");

      // Auto-recover from session expiry (only if we haven't already retried)
      if (isSessionExpired && !sessionIdOverride && state.sourceTable) {
        console.log("Session expired, recreating...");

        const newSession = await startSession(state.sourceTable, state.engine);
        if (newSession.data) {
          // Update state with new session (preserving nodes)
          dispatch({
            type: "RECOVER_SESSION",
            payload: {
              sessionId: newSession.data.session_id,
              schema: newSession.data.schema,
              data: newSession.data.data,
              rowCount: newSession.data.row_count,
            },
          });

          // Retry with the new session ID directly
          const retryResult = await executeOperations(newSession.data.session_id, operations, true, 1000);

          if (retryResult.data && !retryResult.error && !retryResult.data.error) {
            dispatch({
              type: "UPDATE_PREVIEW",
              payload: {
                schema: retryResult.data.schema,
                data: retryResult.data.data,
                rowCount: retryResult.data.row_count,
              },
            });
            onPreviewUpdate?.(retryResult.data.data, retryResult.data.row_count);
          } else {
            dispatch({ type: "SET_ERROR", payload: retryResult.error || retryResult.data?.error || "Failed to execute after session recovery" });
          }
          return;
        }
      }

      if (result.error || result.data?.error) {
        dispatch({ type: "SET_ERROR", payload: result.error || result.data?.error || "Unknown error" });
        return;
      }

      if (result.data) {
        dispatch({
          type: "UPDATE_PREVIEW",
          payload: {
            schema: result.data.schema,
            data: result.data.data,
            rowCount: result.data.row_count,
          },
        });

        onPreviewUpdate?.(result.data.data, result.data.row_count);
      }
    } catch (err) {
      dispatch({ type: "SET_ERROR", payload: String(err) });
    } finally {
      dispatch({ type: "SET_LOADING", payload: false });
    }
  }, [state.sessionId, state.nodes, state.sourceSchema, state.sourceTable, state.engine, onPreviewUpdate]);

  const executePreview = useCallback(async () => {
    await executePreviewInternal();
  }, [executePreviewInternal]);

  const applyOperations = useCallback(async () => {
    if (!state.sessionId || state.nodes.length === 0) return;

    const operations = getEnabledOperations(state.nodes);
    if (operations.length === 0) return;

    dispatch({ type: "SET_LOADING", payload: true });

    try {
      const result = await executeOperations(state.sessionId, operations, false, 1000);

      if (result.error || result.data?.error) {
        dispatch({ type: "SET_ERROR", payload: result.error || result.data?.error || "Unknown error" });
        return;
      }

      if (result.data) {
        dispatch({
          type: "UPDATE_PREVIEW",
          payload: {
            schema: result.data.schema,
            data: result.data.data,
            rowCount: result.data.row_count,
          },
        });

        logWorkload("wrangling", "visual_operations_applied", {
          operation_count: operations.length,
          result_rows: result.data.row_count,
        });
      }
    } catch (err) {
      dispatch({ type: "SET_ERROR", payload: String(err) });
    } finally {
      dispatch({ type: "SET_LOADING", payload: false });
    }
  }, [state.sessionId, state.nodes]);

  const undo = useCallback(async () => {
    if (!state.sessionId) return;

    dispatch({ type: "SET_LOADING", payload: true });

    try {
      const result = await undoOperation(state.sessionId);

      if (result.data?.success) {
        dispatch({
          type: "UPDATE_PREVIEW",
          payload: {
            schema: result.data.schema || state.sourceSchema,
            data: result.data.data || {},
            rowCount: result.data.row_count || 0,
          },
        });

        logWorkload("wrangling", "visual_undo", {});
      }
    } catch (err) {
      dispatch({ type: "SET_ERROR", payload: String(err) });
    } finally {
      dispatch({ type: "SET_LOADING", payload: false });
    }
  }, [state.sessionId, state.sourceSchema]);

  const reset = useCallback(async () => {
    if (!state.sessionId) return;

    dispatch({ type: "SET_LOADING", payload: true });

    try {
      const result = await resetSession(state.sessionId);

      if (result.data?.success) {
        dispatch({
          type: "UPDATE_PREVIEW",
          payload: {
            schema: result.data.schema,
            data: result.data.data,
            rowCount: result.data.row_count,
          },
        });

        dispatch({ type: "CLEAR_PIPELINE" });

        logWorkload("wrangling", "visual_reset", {
          rows: result.data.row_count,
        });
      }
    } catch (err) {
      dispatch({ type: "SET_ERROR", payload: String(err) });
    } finally {
      dispatch({ type: "SET_LOADING", payload: false });
    }
  }, [state.sessionId]);

  // Helper to recover session if expired
  const recoverSessionIfNeeded = useCallback(async (error: string): Promise<string | null> => {
    const isSessionExpired =
      error.toLowerCase().includes("session not found") ||
      error.includes("404");

    if (isSessionExpired && state.sourceTable) {
      console.log("Session expired, recreating for code generation...");
      const newSession = await startSession(state.sourceTable, state.engine);
      if (newSession.data) {
        // Use RECOVER_SESSION to preserve nodes
        dispatch({
          type: "RECOVER_SESSION",
          payload: {
            sessionId: newSession.data.session_id,
            schema: newSession.data.schema,
            data: newSession.data.data,
            rowCount: newSession.data.row_count,
          },
        });
        return newSession.data.session_id;
      }
    }
    return null;
  }, [state.sourceTable, state.engine]);

  const getCode = useCallback(async (): Promise<string> => {
    if (!state.sessionId) return "# No session active";

    const operations = getEnabledOperations(state.nodes);
    if (operations.length === 0) return "# No operations to generate";

    try {
      const result = await generateCode(state.sessionId, operations);

      // Check for session expiry and retry
      if (result.error) {
        const newSessionId = await recoverSessionIfNeeded(result.error);
        if (newSessionId) {
          const retryResult = await generateCode(newSessionId, operations);
          if (retryResult.data?.code) {
            return retryResult.data.code;
          }
        }
      }

      if (result.data?.code) {
        return result.data.code;
      }
      return "# Error generating code";
    } catch (err) {
      return `# Error: ${String(err)}`;
    }
  }, [state.sessionId, state.nodes, recoverSessionIfNeeded]);

  const getFunctionCode = useCallback(
    async (functionName?: string): Promise<string> => {
      if (!state.sessionId) return "# No session active";

      const operations = getEnabledOperations(state.nodes);
      if (operations.length === 0) return "# No operations to generate";

      try {
        const result = await generateCode(state.sessionId, operations, {
          format: "function",
          functionName,
        });

        // Check for session expiry and retry
        if (result.error) {
          const newSessionId = await recoverSessionIfNeeded(result.error);
          if (newSessionId) {
            const retryResult = await generateCode(newSessionId, operations, {
              format: "function",
              functionName,
            });
            if (retryResult.data?.code) {
              return retryResult.data.code;
            }
          }
        }

        if (result.data?.code) {
          return result.data.code;
        }
        return "# Error generating code";
      } catch (err) {
        return `# Error: ${String(err)}`;
      }
    },
    [state.sessionId, state.nodes, recoverSessionIfNeeded]
  );

  // -------------------------------------------------------------------------
  // Utility
  // -------------------------------------------------------------------------

  const getOperationsForApi = useCallback(() => {
    return getEnabledOperations(state.nodes);
  }, [state.nodes]);

  // -------------------------------------------------------------------------
  // Context Value
  // -------------------------------------------------------------------------

  const value: PipelineContextValue = {
    state,
    sourceSchema,
    currentSchema,
    selectedNode,
    enabledNodeCount,
    setSourceTable,
    clearSource,
    setEngine,
    addNode,
    removeNode,
    updateNodeConfig,
    toggleNode,
    selectNode,
    moveNode,
    clearPipeline,
    executePreview,
    applyOperations,
    undo,
    reset,
    getCode,
    getFunctionCode,
    getOperationsForApi,
  };

  return (
    <PipelineContext.Provider value={value}>
      {children}
    </PipelineContext.Provider>
  );
}

// ============================================================================
// Hook
// ============================================================================

export function usePipeline(): PipelineContextValue {
  const context = useContext(PipelineContext);
  if (!context) {
    throw new Error("usePipeline must be used within a PipelineProvider");
  }
  return context;
}
