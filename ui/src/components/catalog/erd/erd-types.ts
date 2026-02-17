/**
 * Type definitions for the Namespace ERD Builder
 */

// Cardinality types for ER relationships
export type Cardinality = "one-to-one" | "one-to-many" | "many-to-one" | "many-to-many";

// Mermaid notation for each cardinality
export const CARDINALITY_MERMAID: Record<Cardinality, string> = {
  "one-to-one": "||--||",
  "one-to-many": "||--o{",
  "many-to-one": "}o--||",
  "many-to-many": "}o--o{",
};

// Display labels
export const CARDINALITY_LABELS: Record<Cardinality, string> = {
  "one-to-one": "1:1",
  "one-to-many": "1:N",
  "many-to-one": "N:1",
  "many-to-many": "N:N",
};

// Colors for each cardinality type
export const CARDINALITY_COLORS: Record<Cardinality, { bg: string; border: string; text: string }> = {
  "one-to-one": { bg: "#1e3a5f", border: "#3b82f6", text: "#93c5fd" },
  "one-to-many": { bg: "#14532d", border: "#22c55e", text: "#86efac" },
  "many-to-one": { bg: "#451a03", border: "#f59e0b", text: "#fcd34d" },
  "many-to-many": { bg: "#2e1065", border: "#8b5cf6", text: "#c4b5fd" },
};

// Right-click cycle order
export const CARDINALITY_CYCLE: Cardinality[] = [
  "one-to-one",
  "one-to-many",
  "many-to-one",
  "many-to-many",
];

// Column in an ERD node
export interface ErdColumn {
  field_id: number;
  name: string;
  type: string;
  nullable: boolean;
}

// A table/view node on the ERD canvas
export interface ErdNode {
  id: string;
  type: "table" | "view";
  position: { x: number; y: number };
  collapsed: boolean;
  schema: ErdColumn[];
  warning?: string; // Set if table/view no longer exists
}

// A relationship edge between two nodes
export interface ErdRelationship {
  id: string;
  source: string;
  sourceField: string;
  target: string;
  targetField: string;
  cardinality: Cardinality;
}

// Full canvas state (runtime, includes schema data)
export interface ErdCanvasState {
  version: number;
  nodes: ErdNode[];
  relationships: ErdRelationship[];
  zoom: number;
  pan: { x: number; y: number };
}

// Persisted layout data (without runtime schema data)
export interface ErdLayoutData {
  version: number;
  nodes: Array<{
    id: string;
    type: "table" | "view";
    position: { x: number; y: number };
    collapsed: boolean;
  }>;
  relationships: ErdRelationship[];
  zoom: number;
  pan: { x: number; y: number };
}

// Drag-and-drop types for ERD
export const ERD_DRAG_TYPES = {
  SIDEBAR_TABLE: "erd-sidebar-table",
  SIDEBAR_VIEW: "erd-sidebar-view",
  ERD_COLUMN: "erd-column",
} as const;

export interface ErdDragSidebarData {
  type: typeof ERD_DRAG_TYPES.SIDEBAR_TABLE | typeof ERD_DRAG_TYPES.SIDEBAR_VIEW;
  name: string;
}

export interface ErdDragColumnData {
  type: typeof ERD_DRAG_TYPES.ERD_COLUMN;
  nodeId: string;
  column: string;
}

export type ErdDragData = ErdDragSidebarData | ErdDragColumnData;

// ERD canvas dimensions
export const ERD_CARD_WIDTH = 224; // w-56
export const ERD_CARD_HEADER_HEIGHT = 40;
