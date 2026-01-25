/**
 * Pipeline State Reducer
 * Manages pipeline state with immutable updates
 */

import { PipelineState, PipelineNode, ColumnInfo, OperationType, WranglingEngine } from "../types";
import { generateNodeId, getOperationMeta } from "../utils/operation-registry";

// ============================================================================
// Initial State
// ============================================================================

export const initialPipelineState: PipelineState = {
  sourceTable: null,
  sessionId: null,
  engine: "polars",
  nodes: [],
  selectedNodeId: null,
  sourceSchema: [],
  previewData: null,
  previewRowCount: 0,
  loading: false,
  error: null,
};

// ============================================================================
// Action Types
// ============================================================================

export type PipelineAction =
  | { type: "SET_SOURCE"; payload: { table: string; sessionId: string; schema: ColumnInfo[]; data: Record<string, unknown[]>; rowCount: number; engine: WranglingEngine } }
  | { type: "RECOVER_SESSION"; payload: { sessionId: string; schema: ColumnInfo[]; data: Record<string, unknown[]>; rowCount: number } }
  | { type: "CLEAR_SOURCE" }
  | { type: "SET_ENGINE"; payload: { engine: WranglingEngine } }
  | { type: "ADD_NODE"; payload: { operationType: OperationType; afterNodeId?: string } }
  | { type: "REMOVE_NODE"; payload: { nodeId: string } }
  | { type: "UPDATE_NODE_CONFIG"; payload: { nodeId: string; config: Record<string, unknown> } }
  | { type: "TOGGLE_NODE"; payload: { nodeId: string } }
  | { type: "SELECT_NODE"; payload: { nodeId: string | null } }
  | { type: "MOVE_NODE"; payload: { nodeId: string; newIndex: number } }
  | { type: "SET_NODE_ERROR"; payload: { nodeId: string; error: string | null } }
  | { type: "UPDATE_PREVIEW"; payload: { schema: ColumnInfo[]; data: Record<string, unknown[]>; rowCount: number } }
  | { type: "SET_LOADING"; payload: boolean }
  | { type: "SET_ERROR"; payload: string | null }
  | { type: "CLEAR_PIPELINE" }
  | { type: "LOAD_PIPELINE"; payload: { nodes: PipelineNode[] } };

// ============================================================================
// Reducer
// ============================================================================

export function pipelineReducer(state: PipelineState, action: PipelineAction): PipelineState {
  switch (action.type) {
    case "SET_SOURCE": {
      const { table, sessionId, schema, data, rowCount, engine } = action.payload;
      return {
        ...state,
        sourceTable: table,
        sessionId,
        engine,
        sourceSchema: schema,
        previewData: data,
        previewRowCount: rowCount,
        nodes: [],
        selectedNodeId: null,
        error: null,
      };
    }

    case "RECOVER_SESSION": {
      // Update session without clearing nodes (for session expiry recovery)
      const { sessionId, schema, data, rowCount } = action.payload;
      return {
        ...state,
        sessionId,
        sourceSchema: schema,
        previewData: data,
        previewRowCount: rowCount,
        error: null,
      };
    }

    case "CLEAR_SOURCE": {
      return initialPipelineState;
    }

    case "SET_ENGINE": {
      const { engine } = action.payload;
      // Only allow changing engine when no operations have been added
      if (state.nodes.length > 0) {
        return state;
      }
      return {
        ...state,
        engine,
      };
    }

    case "ADD_NODE": {
      const { operationType, afterNodeId } = action.payload;
      const meta = getOperationMeta(operationType);

      const newNode: PipelineNode = {
        id: generateNodeId(),
        type: operationType,
        config: { ...meta.defaultConfig },
        enabled: true,
        position: { x: 0, y: 0 }, // Will be calculated by layout
      };

      let newNodes: PipelineNode[];
      if (afterNodeId) {
        const index = state.nodes.findIndex((n) => n.id === afterNodeId);
        if (index >= 0) {
          newNodes = [
            ...state.nodes.slice(0, index + 1),
            newNode,
            ...state.nodes.slice(index + 1),
          ];
        } else {
          newNodes = [...state.nodes, newNode];
        }
      } else {
        newNodes = [...state.nodes, newNode];
      }

      // Recalculate positions
      newNodes = repositionNodes(newNodes);

      return {
        ...state,
        nodes: newNodes,
        selectedNodeId: newNode.id,
      };
    }

    case "REMOVE_NODE": {
      const { nodeId } = action.payload;
      const newNodes = repositionNodes(
        state.nodes.filter((n) => n.id !== nodeId)
      );

      return {
        ...state,
        nodes: newNodes,
        selectedNodeId: state.selectedNodeId === nodeId ? null : state.selectedNodeId,
      };
    }

    case "UPDATE_NODE_CONFIG": {
      const { nodeId, config } = action.payload;
      return {
        ...state,
        nodes: state.nodes.map((n) =>
          n.id === nodeId ? { ...n, config: { ...n.config, ...config } } : n
        ),
      };
    }

    case "TOGGLE_NODE": {
      const { nodeId } = action.payload;
      return {
        ...state,
        nodes: state.nodes.map((n) =>
          n.id === nodeId ? { ...n, enabled: !n.enabled } : n
        ),
      };
    }

    case "SELECT_NODE": {
      return {
        ...state,
        selectedNodeId: action.payload.nodeId,
      };
    }

    case "MOVE_NODE": {
      const { nodeId, newIndex } = action.payload;
      const currentIndex = state.nodes.findIndex((n) => n.id === nodeId);
      if (currentIndex < 0 || currentIndex === newIndex) return state;

      const newNodes = [...state.nodes];
      const [movedNode] = newNodes.splice(currentIndex, 1);
      newNodes.splice(newIndex, 0, movedNode);

      return {
        ...state,
        nodes: repositionNodes(newNodes),
      };
    }

    case "SET_NODE_ERROR": {
      const { nodeId, error } = action.payload;
      return {
        ...state,
        nodes: state.nodes.map((n) =>
          n.id === nodeId ? { ...n, error } : n
        ),
      };
    }

    case "UPDATE_PREVIEW": {
      const { schema, data, rowCount } = action.payload;
      return {
        ...state,
        previewData: data,
        previewRowCount: rowCount,
        // Update node schemas if needed
        nodes: state.nodes.map((n, i) => ({
          ...n,
          outputSchema: i === state.nodes.length - 1 ? schema : n.outputSchema,
        })),
      };
    }

    case "SET_LOADING": {
      return {
        ...state,
        loading: action.payload,
      };
    }

    case "SET_ERROR": {
      return {
        ...state,
        error: action.payload,
        loading: false,
      };
    }

    case "CLEAR_PIPELINE": {
      return {
        ...state,
        nodes: [],
        selectedNodeId: null,
        previewData: state.sourceSchema.length > 0 ? state.previewData : null,
        error: null,
      };
    }

    case "LOAD_PIPELINE": {
      return {
        ...state,
        nodes: repositionNodes(action.payload.nodes),
        selectedNodeId: null,
      };
    }

    default:
      return state;
  }
}

// ============================================================================
// Helper Functions
// ============================================================================

/**
 * Recalculate node positions for vertical layout
 */
function repositionNodes(nodes: PipelineNode[]): PipelineNode[] {
  const startX = 20;
  const startY = 20;
  const nodeHeight = 80;
  const nodeSpacing = 20;

  return nodes.map((node, index) => ({
    ...node,
    position: {
      x: startX,
      y: startY + index * (nodeHeight + nodeSpacing),
    },
  }));
}

/**
 * Get enabled operations for API execution
 */
export function getEnabledOperations(nodes: PipelineNode[]): Array<{
  type: string;
  config: Record<string, unknown>;
  enabled: boolean;
}> {
  return nodes
    .filter((n) => n.enabled)
    .map((n) => ({
      type: n.type,
      config: n.config,
      enabled: true,
    }));
}

/**
 * Validate pipeline configuration
 */
export function validatePipeline(nodes: PipelineNode[], schema: ColumnInfo[]): string[] {
  const errors: string[] = [];
  const columnNames = new Set(schema.map((c) => c.name));

  for (const node of nodes) {
    if (!node.enabled) continue;

    // Check column references are valid
    const meta = getOperationMeta(node.type);
    if (meta.requiresColumns) {
      const configStr = JSON.stringify(node.config);
      // Simple check - look for column references in config
      // More sophisticated validation would parse the config structure
      if (node.type === "filter" && node.config.column) {
        if (!columnNames.has(node.config.column as string)) {
          errors.push(`Filter: Column "${node.config.column}" not found`);
        }
      }
      if (node.type === "select" && Array.isArray(node.config.columns)) {
        for (const col of node.config.columns as string[]) {
          if (!columnNames.has(col)) {
            errors.push(`Select: Column "${col}" not found`);
          }
        }
      }
      // Add more validation as needed
    }
  }

  return errors;
}
