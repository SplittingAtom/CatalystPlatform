/**
 * Convert ERD canvas state to Mermaid erDiagram syntax.
 */

import type { ErdCanvasState, ErdRelationship } from "./erd-types";
import { CARDINALITY_MERMAID } from "./erd-types";

// Map Iceberg types to short Mermaid-friendly names
const TYPE_MAP: Record<string, string> = {
  string: "string",
  long: "long",
  int: "int",
  integer: "int",
  double: "double",
  float: "float",
  boolean: "boolean",
  timestamp: "timestamp",
  timestamptz: "timestamp",
  date: "date",
  binary: "binary",
  decimal: "decimal",
  uuid: "uuid",
  fixed: "fixed",
};

function shortType(icebergType: string): string {
  const lower = icebergType.toLowerCase();
  return TYPE_MAP[lower] || lower;
}

/**
 * Generate Mermaid ERD string from canvas state.
 */
export function erdToMermaid(state: ErdCanvasState): string {
  const lines: string[] = ["erDiagram"];

  // Build sets of PK/FK columns per node
  const pkMap = new Map<string, Set<string>>();
  const fkMap = new Map<string, Set<string>>();

  for (const rel of state.relationships) {
    if (!fkMap.has(rel.source)) fkMap.set(rel.source, new Set());
    fkMap.get(rel.source)!.add(rel.sourceField);

    if (!pkMap.has(rel.target)) pkMap.set(rel.target, new Set());
    pkMap.get(rel.target)!.add(rel.targetField);
  }

  // Entity blocks
  for (const node of state.nodes) {
    const nodeFK = fkMap.get(node.id) || new Set();
    const nodePK = pkMap.get(node.id) || new Set();

    lines.push(`    ${sanitizeName(node.id)} {`);
    for (const col of node.schema) {
      const annotations: string[] = [];
      if (nodePK.has(col.name)) annotations.push("PK");
      if (nodeFK.has(col.name)) annotations.push("FK");
      const annotStr = annotations.length > 0 ? ` ${annotations.join(",")}` : "";
      lines.push(`        ${shortType(col.type)} ${sanitizeName(col.name)}${annotStr}`);
    }
    lines.push("    }");
  }

  // Blank line before relationships
  if (state.relationships.length > 0) {
    lines.push("");
  }

  // Relationship lines
  for (const rel of state.relationships) {
    const notation = CARDINALITY_MERMAID[rel.cardinality];
    const label = `"${rel.sourceField} -> ${rel.targetField}"`;
    lines.push(
      `    ${sanitizeName(rel.source)} ${notation} ${sanitizeName(rel.target)} : ${label}`
    );
  }

  return lines.join("\n");
}

/**
 * Sanitize entity/column names for Mermaid (must be valid identifiers).
 */
function sanitizeName(name: string): string {
  if (!name) return "unnamed";
  let sanitized = name.replace(/[^a-zA-Z0-9_]/g, "_");
  // Ensure starts with letter or underscore
  if (!/^[a-zA-Z_]/.test(sanitized)) {
    sanitized = `_${sanitized}`;
  }
  return sanitized.slice(0, 100);
}
