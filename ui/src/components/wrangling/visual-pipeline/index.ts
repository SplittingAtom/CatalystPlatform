/**
 * Visual Pipeline Builder Module
 *
 * A drag-and-drop interface for building data transformation pipelines
 * using Polars operations.
 *
 * @example
 * ```tsx
 * import { VisualPipeline } from "@/components/wrangling/visual-pipeline";
 *
 * function MyComponent() {
 *   return (
 *     <VisualPipeline
 *       onSessionChange={(sessionId) => console.log("Session:", sessionId)}
 *       onPreviewUpdate={(data, count) => console.log("Preview:", count, "rows")}
 *     />
 *   );
 * }
 * ```
 */

// Main component
export { VisualPipeline } from "./visual-pipeline";

// Types
export type {
  VisualPipelineRef,
  VisualPipelineProps,
  PipelineState,
  PipelineNode,
  OperationType,
  OperationCategory,
  OperationMeta,
  ColumnInfo,
} from "./types";

// Context (for advanced usage)
export { PipelineProvider, usePipeline } from "./context/pipeline-context";

// Utilities
export {
  OPERATION_REGISTRY,
  getOperationMeta,
  getPhase1Operations,
  getOperationsGroupedByCategory,
  CATEGORY_LABELS,
} from "./utils/operation-registry";
