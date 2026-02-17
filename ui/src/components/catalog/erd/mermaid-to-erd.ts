/**
 * Parse Mermaid erDiagram syntax into partial ErdLayoutData.
 * Used for importing existing Mermaid ERDs.
 */

import type { ErdLayoutData, ErdRelationship, Cardinality } from "./erd-types";

// Reverse mapping: Mermaid notation -> cardinality
const NOTATION_TO_CARDINALITY: Record<string, Cardinality> = {
  "||--||": "one-to-one",
  "||--o{": "one-to-many",
  "}o--||": "many-to-one",
  "}o--o{": "many-to-many",
  // Also handle with spaces
  "|| -- ||": "one-to-one",
  "|| -- o{": "one-to-many",
  "}o -- ||": "many-to-one",
  "}o -- o{": "many-to-many",
};

/**
 * Parse a Mermaid erDiagram string into partial layout data.
 * Returns nodes (with grid positions) and relationships.
 * Schema data must be fetched separately.
 */
export function mermaidToErd(mermaid: string): Partial<ErdLayoutData> {
  const lines = mermaid.split("\n").map((l) => l.trim()).filter(Boolean);

  const entityNames = new Set<string>();
  const relationships: ErdRelationship[] = [];

  let insideEntity = false;
  let currentEntity = "";

  for (const line of lines) {
    if (line === "erDiagram") continue;

    // Start of entity block: "tableName {"
    const entityStart = line.match(/^(\w+)\s*\{$/);
    if (entityStart) {
      currentEntity = entityStart[1];
      entityNames.add(currentEntity);
      insideEntity = true;
      continue;
    }

    // End of entity block
    if (line === "}" && insideEntity) {
      insideEntity = false;
      currentEntity = "";
      continue;
    }

    // Skip entity content (field definitions)
    if (insideEntity) continue;

    // Relationship line: "source notation target : "label""
    const relMatch = line.match(
      /^(\w+)\s+(\|\|--\|\||\|\|--o\{|\}o--\|\||\}o--o\{)\s+(\w+)\s*:\s*"?([^"]*)"?$/
    );
    if (relMatch) {
      const [, source, notation, target, label] = relMatch;
      entityNames.add(source);
      entityNames.add(target);

      // Parse field mapping from label (e.g., "player_id -> id")
      const fieldMatch = label.match(/(\w+)\s*->\s*(\w+)/);
      const sourceField = fieldMatch ? fieldMatch[1] : "";
      const targetField = fieldMatch ? fieldMatch[2] : "";

      const cardinality = NOTATION_TO_CARDINALITY[notation] || "many-to-one";

      relationships.push({
        id: `rel-${relationships.length + 1}`,
        source,
        sourceField,
        target,
        targetField,
        cardinality,
      });
    }
  }

  // Assign grid positions
  const columns = 3;
  const spacingX = 400;
  const spacingY = 300;
  const startX = 50;
  const startY = 50;

  const nodes = Array.from(entityNames).map((name, i) => ({
    id: name,
    type: "table" as const,
    position: {
      x: startX + (i % columns) * spacingX,
      y: startY + Math.floor(i / columns) * spacingY,
    },
    collapsed: false,
  }));

  return {
    version: 1,
    nodes,
    relationships,
    zoom: 100,
    pan: { x: 0, y: 0 },
  };
}
