/**
 * Auto-layout algorithm for ERD nodes.
 * Simple grid layout matching the Visual Builder pattern.
 */

import type { ErdNode } from "./erd-types";

const COLUMNS = 3;
const SPACING_X = 400;
const SPACING_Y = 300;
const START_X = 50;
const START_Y = 50;

/**
 * Arrange nodes in a grid layout.
 * Returns new nodes array with updated positions (immutable).
 */
export function autoLayoutNodes(nodes: ErdNode[]): ErdNode[] {
  return nodes.map((node, index) => ({
    ...node,
    position: {
      x: START_X + (index % COLUMNS) * SPACING_X,
      y: START_Y + Math.floor(index / COLUMNS) * SPACING_Y,
    },
  }));
}

/**
 * Calculate the next available position for a newly added node.
 */
export function nextNodePosition(existingNodes: ErdNode[]): { x: number; y: number } {
  if (existingNodes.length === 0) {
    return { x: START_X, y: START_Y };
  }

  const index = existingNodes.length;
  return {
    x: START_X + (index % COLUMNS) * SPACING_X,
    y: START_Y + Math.floor(index / COLUMNS) * SPACING_Y,
  };
}
