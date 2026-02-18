/**
 * Parser for DuckDB and DataFusion EXPLAIN plan text output.
 * Converts raw text plans into structured tree nodes for visualization.
 */

export interface PlanNode {
  id: string;
  operator: string;
  details: string[];
  rows?: number;
  actualRows?: number;
  time?: number; // ms
  cost?: number;
  children: PlanNode[];
}

export interface PlanSummary {
  totalTime?: number;
  totalRows?: number;
  rowsScanned?: number;
  nodeCount: number;
  maxNodeTime?: number;
}

function createIdGenerator(): () => string {
  let counter = 0;
  return () => `node-${counter++}`;
}

// Module-level reference set per parse invocation — avoids shared mutable state
let nextId: () => string = createIdGenerator();

// ---------------------------------------------------------------------------
// DuckDB EXPLAIN parser
// ---------------------------------------------------------------------------
// DuckDB produces box-drawing plans like:
//
// ┌───────────────────────────┐
// │         HASH_JOIN         │
// │   ─ ─ ─ ─ ─ ─ ─ ─ ─ ─   │
// │           INNER           │
// │        id = id            │
// │   ─ ─ ─ ─ ─ ─ ─ ─ ─ ─   │
// │           EC: 5           │
// ├──────────────┬────────────┤
// │    SEQ_SCAN  │  SEQ_SCAN  │
// │     ─ ─ ─   │     ─ ─ ─  │
// │      t1      │      t2    │
// │   ─ ─ ─ ─   │   ─ ─ ─    │
// │    EC: 100   │   EC: 50   │
// └──────────────┴────────────┘
//
// Or an indented text style:
//
// ┌─────────────────────────────────────────────┐
// │┌───────────────────────────────────────────┐│
// ││    Query Profiling Information             ││
// │└───────────────────────────────────────────┘│
// └─────────────────────────────────────────────┘
// ...
// UNGROUPED_AGGREGATE
// │   ...
// └── SEQ_SCAN
//     ├── Table: batting
//     ├── Rows: 113799
//     └── EC: 113799

/**
 * Parse DuckDB EXPLAIN or EXPLAIN ANALYZE output into a tree.
 */
export function parseDuckDBPlan(text: string): PlanNode | null {
  nextId = createIdGenerator();
  const trimmed = text.trim();
  if (!trimmed) return null;

  // DuckDB has two output modes:
  // 1. Box-drawing (graphical) mode — contains ┌ ┐ └ ┘ box chars
  // 2. Tree-indent mode — uses │ ├── └── (typical for EXPLAIN ANALYZE)
  const hasBoxDrawing = /┌[─]+┐/.test(trimmed);
  const hasTreeIndent = /^[A-Z_]+$/m.test(trimmed) && /[├└]──/.test(trimmed);

  if (hasTreeIndent && !hasBoxDrawing) {
    return parseDuckDBTreeIndent(trimmed);
  }

  // For box-drawing or unrecognized, fall back to line-based heuristic
  return parseDuckDBGeneric(trimmed);
}

/**
 * Parse DuckDB tree-indent format (typical EXPLAIN ANALYZE output):
 *
 * UNGROUPED_AGGREGATE
 * │   Rows: 1
 * │   EC: 1
 * └── SEQ_SCAN
 *     ├── Table: batting
 *     ├── Rows: 113799
 *     └── EC: 113799
 */
function parseDuckDBTreeIndent(text: string): PlanNode | null {
  const lines = text.split("\n");

  // Skip header/profiling blocks (box-drawn info blocks)
  let startIdx = 0;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^[A-Z][A-Z_0-9]*/.test(line.trim()) && !line.trim().startsWith("┌") && !line.trim().startsWith("│") && !line.trim().startsWith("└")) {
      startIdx = i;
      break;
    }
  }

  const relevantLines = lines.slice(startIdx);
  if (relevantLines.length === 0) return null;

  return parseDuckDBTreeLines(relevantLines, 0).node;
}

interface ParseResult {
  node: PlanNode | null;
  nextIndex: number;
}

function parseDuckDBTreeLines(lines: string[], startIdx: number): ParseResult {
  if (startIdx >= lines.length) return { node: null, nextIndex: startIdx };

  // Strip tree-drawing connectors to get pure content
  const firstLine = lines[startIdx].replace(/^[\s│├└─┬┤┌┐┘┴]+/, "").trim();
  // Skip empty lines and connector-only lines
  if (!firstLine) {
    return parseDuckDBTreeLines(lines, startIdx + 1);
  }

  // The operator name is the first line (all-caps with possible underscores)
  const operatorMatch = firstLine.match(/^([A-Z][A-Z_0-9]*(?:\s+[A-Z_0-9]+)*)/);
  if (!operatorMatch) {
    return { node: null, nextIndex: startIdx + 1 };
  }

  const node: PlanNode = {
    id: nextId(),
    operator: operatorMatch[1],
    details: [],
    children: [],
  };

  let i = startIdx + 1;

  // Collect detail lines and children
  while (i < lines.length) {
    const rawLine = lines[i];
    const stripped = rawLine.replace(/^[\s│├└─┬┤]+/, "").trim();

    if (!stripped) {
      i++;
      continue;
    }

    // Check if this line starts a child operator (all caps name after tree connector)
    const childOperatorMatch = stripped.match(/^([A-Z][A-Z_0-9]*(?:\s+[A-Z_0-9]+)*)\s*$/);
    if (childOperatorMatch && !stripped.includes(":")) {
      const childResult = parseDuckDBTreeLines(lines, i);
      if (childResult.node) {
        node.children.push(childResult.node);
      }
      // Guard against no progress to prevent infinite loop
      i = childResult.nextIndex > i ? childResult.nextIndex : i + 1;
      continue;
    }

    // Check if we've moved to a sibling (same or less indent than parent)
    const indent = rawLine.match(/^(\s*)/)?.[1].length ?? 0;
    const parentIndent = lines[startIdx].match(/^(\s*)/)?.[1].length ?? 0;
    if (indent <= parentIndent && i > startIdx + 1 && /^[A-Z]/.test(stripped)) {
      break;
    }

    // Detail line (e.g., "Table: batting", "Rows: 113799")
    node.details.push(stripped);
    extractMetrics(node, stripped);
    i++;
  }

  return { node, nextIndex: i };
}

/**
 * Generic DuckDB parser for box-drawing format.
 * Extracts operators and structure from the plan text.
 */
function parseDuckDBGeneric(text: string): PlanNode | null {
  const lines = text.split("\n");

  // Strategy: Find operator names (UPPERCASE words) and build a flat list,
  // then reconstruct tree from indentation/position.
  const operators: Array<{
    name: string;
    details: string[];
    indent: number;
    lineIndex: number;
  }> = [];

  let currentOp: (typeof operators)[number] | null = null;

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    // Strip box-drawing characters to get content
    const content = line
      .replace(/[┌┐└┘├┤┬┴─│╞╡╤╧═╔╗╚╝╠╣╦╩]/g, " ")
      .trim();

    if (!content) continue;

    // Detect operator names: sequences of uppercase + underscores
    const opMatch = content.match(/^([A-Z][A-Z_0-9]+(?:\s+[A-Z_0-9]+)*)$/);
    if (opMatch) {
      const indent = line.search(/[^\s┌┐└┘├┤┬┴─│]/);
      currentOp = {
        name: opMatch[1],
        details: [],
        indent: indent >= 0 ? indent : 0,
        lineIndex: i,
      };
      operators.push(currentOp);
      continue;
    }

    // Separator lines (box-drawing dashes and spaces only)
    if (/^[\s\u2500-\u257F]+$/.test(content)) continue;

    // Detail lines go to current operator
    if (currentOp && content) {
      currentOp.details.push(content);
    }
  }

  if (operators.length === 0) {
    // Fallback: create a single node with the entire text
    return {
      id: nextId(),
      operator: "Query Plan",
      details: lines.filter((l) => l.trim()).slice(0, 20),
      children: [],
    };
  }

  // Build tree from operators using indentation
  const root = buildTreeFromIndent(operators);
  return root;
}

function buildTreeFromIndent(
  operators: Array<{
    name: string;
    details: string[];
    indent: number;
    lineIndex: number;
  }>
): PlanNode {
  if (operators.length === 0) {
    return {
      id: nextId(),
      operator: "Unknown",
      details: [],
      children: [],
    };
  }

  const nodes: PlanNode[] = operators.map((op) => {
    const node: PlanNode = {
      id: nextId(),
      operator: op.name,
      details: op.details,
      children: [],
    };
    for (const detail of op.details) {
      extractMetrics(node, detail);
    }
    return node;
  });

  // Simple tree construction: each node's parent is the previous node with less indent
  const stack: Array<{ node: PlanNode; indent: number }> = [
    { node: nodes[0], indent: operators[0].indent },
  ];

  for (let i = 1; i < nodes.length; i++) {
    const indent = operators[i].indent;

    // Pop until we find a parent with less indent
    while (stack.length > 1 && stack[stack.length - 1].indent >= indent) {
      stack.pop();
    }

    stack[stack.length - 1].node.children.push(nodes[i]);
    stack.push({ node: nodes[i], indent });
  }

  return nodes[0];
}

// ---------------------------------------------------------------------------
// DataFusion EXPLAIN parser
// ---------------------------------------------------------------------------
// DataFusion output is indentation-based:
//
// ProjectionExec: expr=[player_id@0 as player_id, year@1 as year]
//   CoalesceBatchesExec: target_batch_size=8192
//     FilterExec: year@1 > 2000
//       RepartitionExec: partitioning=RoundRobinBatch(8)
//         ParquetExec: file_groups=..., projection=[player_id, year]
//
// Or with section headers:
// logical_plan:
//   ...
// physical_plan:
//   ...

export function parseDataFusionPlan(text: string): PlanNode | null {
  nextId = createIdGenerator();
  const trimmed = text.trim();
  if (!trimmed) return null;

  const lines = trimmed.split("\n");

  // Check for section headers (logical_plan / physical_plan)
  // Prefer physical plan if available
  let planLines = lines;
  const physicalIdx = lines.findIndex((l) =>
    /^physical_plan/i.test(l.trim())
  );
  if (physicalIdx >= 0) {
    planLines = lines.slice(physicalIdx + 1);
  } else {
    const logicalIdx = lines.findIndex((l) =>
      /^logical_plan/i.test(l.trim())
    );
    if (logicalIdx >= 0) {
      planLines = lines.slice(logicalIdx + 1);
      // Stop at next section header
      const nextSection = planLines.findIndex(
        (l) => /^\w+_plan/i.test(l.trim()) && l.trim().endsWith(":")
      );
      if (nextSection >= 0) {
        planLines = planLines.slice(0, nextSection);
      }
    }
  }

  // Filter empty lines
  planLines = planLines.filter((l) => l.trim());
  if (planLines.length === 0) return null;

  return parseDataFusionLines(planLines, 0, -1).node;
}

function parseDataFusionLines(
  lines: string[],
  startIdx: number,
  parentIndent: number
): { node: PlanNode | null; nextIndex: number } {
  if (startIdx >= lines.length) return { node: null, nextIndex: startIdx };

  const line = lines[startIdx];
  const indent = line.search(/\S/);
  if (indent < 0) return { node: null, nextIndex: startIdx + 1 };
  if (indent <= parentIndent && startIdx > 0) {
    return { node: null, nextIndex: startIdx };
  }

  // Extract operator name and details
  const content = line.trim();
  const colonIdx = content.indexOf(":");
  let operator: string;
  const details: string[] = [];

  if (colonIdx > 0) {
    operator = content.substring(0, colonIdx).trim();
    const detail = content.substring(colonIdx + 1).trim();
    if (detail) details.push(detail);
  } else {
    operator = content;
  }

  const node: PlanNode = {
    id: nextId(),
    operator,
    details,
    children: [],
  };

  for (const detail of details) {
    extractMetrics(node, detail);
  }

  // Parse children (lines with greater indent)
  let i = startIdx + 1;
  while (i < lines.length) {
    const childIndent = lines[i].search(/\S/);
    if (childIndent < 0) {
      i++;
      continue;
    }
    if (childIndent <= indent) break;

    const childResult = parseDataFusionLines(lines, i, indent);
    if (childResult.node) {
      node.children.push(childResult.node);
    }
    i = childResult.nextIndex;
  }

  return { node, nextIndex: i };
}

// ---------------------------------------------------------------------------
// Shared helpers
// ---------------------------------------------------------------------------

function extractMetrics(node: PlanNode, detail: string): void {
  // Rows: 113799 or Actual Rows: 500
  const rowsMatch = detail.match(/(?:Actual\s+)?Rows:\s*([\d,]+)/i);
  if (rowsMatch) {
    const val = parseInt(rowsMatch[1].replace(/,/g, ""), 10);
    if (detail.toLowerCase().includes("actual")) {
      node.actualRows = val;
    } else {
      node.rows = val;
    }
  }

  // EC: 113799 (estimated cardinality)
  const ecMatch = detail.match(/EC:\s*([\d,]+)/i);
  if (ecMatch) {
    node.rows = parseInt(ecMatch[1].replace(/,/g, ""), 10);
  }

  // Time: 0.123ms or timing info
  const timeMatch = detail.match(
    /(?:Time|Timing|Duration):\s*([\d.]+)\s*(ms|s|µs|us)/i
  );
  if (timeMatch) {
    let val = parseFloat(timeMatch[1]);
    const unit = timeMatch[2].toLowerCase();
    if (unit === "s") val *= 1000;
    if (unit === "µs" || unit === "us") val /= 1000;
    node.time = val;
  }

  // Cost: 123.45
  const costMatch = detail.match(/Cost:\s*([\d.]+)/i);
  if (costMatch) {
    node.cost = parseFloat(costMatch[1]);
  }
}

/**
 * Auto-detect backend and parse the plan text.
 */
export function parsePlan(
  text: string,
  backend: "rest" | "rust"
): PlanNode | null {
  if (backend === "rust") {
    return parseDataFusionPlan(text);
  }
  return parseDuckDBPlan(text);
}

/**
 * Compute summary statistics from a plan tree.
 */
export function computeSummary(root: PlanNode | null): PlanSummary {
  if (!root) {
    return { nodeCount: 0 };
  }

  let nodeCount = 0;
  let totalTime: number | undefined;
  let maxNodeTime: number | undefined;
  let rowsScanned: number | undefined;

  function walk(node: PlanNode): void {
    nodeCount++;

    if (node.time !== undefined) {
      totalTime = (totalTime ?? 0) + node.time;
      if (maxNodeTime === undefined || node.time > maxNodeTime) {
        maxNodeTime = node.time;
      }
    }

    // Leaf nodes are scans — their rows represent data scanned
    if (node.children.length === 0) {
      const rows = node.actualRows ?? node.rows;
      if (rows !== undefined) {
        rowsScanned = (rowsScanned ?? 0) + rows;
      }
    }

    for (const child of node.children) {
      walk(child);
    }
  }

  walk(root);

  const totalRows = root.actualRows ?? root.rows;

  return {
    totalTime,
    totalRows,
    rowsScanned,
    nodeCount,
    maxNodeTime,
  };
}

/**
 * Compute relative cost for color coding (0-1 scale).
 * Returns the fraction of this node's time/cost relative to the max in the tree.
 */
export function computeRelativeCost(
  node: PlanNode,
  maxTime: number | undefined
): number {
  if (maxTime && maxTime > 0 && node.time !== undefined) {
    return node.time / maxTime;
  }
  return 0;
}

/**
 * Get color for a relative cost value (0=green, 1=red).
 */
export function getCostColor(relativeCost: number): string {
  if (relativeCost <= 0.33) return "#22c55e"; // green
  if (relativeCost <= 0.66) return "#eab308"; // yellow
  return "#ef4444"; // red
}

/**
 * Flatten tree to array for iteration.
 */
export function flattenTree(root: PlanNode): PlanNode[] {
  const result: PlanNode[] = [];
  function walk(node: PlanNode): void {
    result.push(node);
    for (const child of node.children) {
      walk(child);
    }
  }
  walk(root);
  return result;
}
