/**
 * Join Detection Algorithm (shared)
 *
 * Extracted from components/query/visual-builder/join-detection.ts to be
 * reused by the ERD builder without coupling to CanvasTable types.
 */

// Minimal table interface both CanvasTable and ErdNode can satisfy
export interface JoinDetectionTable {
  id: string;
  columns: Array<{ name: string; type: string }>;
  tableName: string; // just the short table name
}

export interface JoinSuggestion {
  leftTableId: string;
  rightTableId: string;
  leftColumn: string;
  rightColumn: string;
  confidence: "high" | "medium" | "low";
  reason: string;
}

const ID_PATTERNS = ["id", "_id", "key", "_key", "pk", "_pk"];
const FK_SUFFIXES = ["_id", "_key", "_fk", "_pk"];

const TYPE_GROUPS: Record<string, string[]> = {
  integer: ["int", "integer", "long", "bigint", "smallint", "tinyint"],
  string: ["string", "varchar", "char", "text"],
  uuid: ["uuid", "guid"],
  timestamp: ["timestamp", "datetime", "date"],
};

function getTypeGroup(type: string): string | null {
  const lowerType = type.toLowerCase();
  for (const [group, types] of Object.entries(TYPE_GROUPS)) {
    if (types.some((t) => lowerType.includes(t))) {
      return group;
    }
  }
  return null;
}

function areTypesCompatible(type1: string, type2: string): boolean {
  if (type1.toLowerCase() === type2.toLowerCase()) return true;
  const group1 = getTypeGroup(type1);
  const group2 = getTypeGroup(type2);
  if (group1 && group2 && group1 === group2) return true;
  return false;
}

function isIdColumn(columnName: string): boolean {
  const lowerName = columnName.toLowerCase();
  return ID_PATTERNS.some(
    (pattern) => lowerName === pattern || lowerName.endsWith(pattern)
  );
}

function singularize(word: string): string {
  if (word.endsWith("ies")) return word.slice(0, -3) + "y";
  if (word.endsWith("es")) return word.slice(0, -2);
  if (word.endsWith("s") && !word.endsWith("ss")) return word.slice(0, -1);
  return word;
}

/**
 * Detect potential join/relationship opportunities between two tables.
 */
export function detectJoinSuggestions(
  table1: JoinDetectionTable,
  table2: JoinDetectionTable
): JoinSuggestion[] {
  const suggestions: JoinSuggestion[] = [];

  if (!table1?.columns || !table2?.columns) return suggestions;

  const seen = new Set<string>();
  const cols1 = table1.columns;
  const cols2 = table2.columns;
  const tableName1 = table1.tableName.toLowerCase();
  const tableName2 = table2.tableName.toLowerCase();
  const singular1 = singularize(tableName1);
  const singular2 = singularize(tableName2);

  for (const col1 of cols1) {
    for (const col2 of cols2) {
      const key = `${col1.name}-${col2.name}`;
      if (seen.has(key)) continue;

      if (!areTypesCompatible(col1.type, col2.type)) continue;

      // HIGH confidence: exact column name match for ID columns
      if (col1.name.toLowerCase() === col2.name.toLowerCase() && isIdColumn(col1.name)) {
        suggestions.push({
          leftTableId: table1.id,
          rightTableId: table2.id,
          leftColumn: col1.name,
          rightColumn: col2.name,
          confidence: "high",
          reason: `Matching ID columns: ${col1.name}`,
        });
        seen.add(key);
        continue;
      }

      // HIGH: FK pattern table2.table1_id -> table1.id
      if (
        (col1.name.toLowerCase() === "id" || col1.name.toLowerCase() === `${singular1}_id`) &&
        (col2.name.toLowerCase() === `${singular1}_id` ||
          col2.name.toLowerCase() === `${tableName1}_id`)
      ) {
        suggestions.push({
          leftTableId: table1.id,
          rightTableId: table2.id,
          leftColumn: col1.name,
          rightColumn: col2.name,
          confidence: "high",
          reason: `FK pattern: ${table2.tableName}.${col2.name} -> ${table1.tableName}.${col1.name}`,
        });
        seen.add(key);
        continue;
      }

      // HIGH: FK pattern table1.table2_id -> table2.id
      if (
        (col2.name.toLowerCase() === "id" || col2.name.toLowerCase() === `${singular2}_id`) &&
        (col1.name.toLowerCase() === `${singular2}_id` ||
          col1.name.toLowerCase() === `${tableName2}_id`)
      ) {
        suggestions.push({
          leftTableId: table1.id,
          rightTableId: table2.id,
          leftColumn: col1.name,
          rightColumn: col2.name,
          confidence: "high",
          reason: `FK pattern: ${table1.tableName}.${col1.name} -> ${table2.tableName}.${col2.name}`,
        });
        seen.add(key);
        continue;
      }

      // MEDIUM: Similar FK-style names
      const col1Lower = col1.name.toLowerCase();
      const col2Lower = col2.name.toLowerCase();
      if (
        FK_SUFFIXES.some((s) => col1Lower.endsWith(s)) &&
        FK_SUFFIXES.some((s) => col2Lower.endsWith(s)) &&
        col1Lower === col2Lower
      ) {
        suggestions.push({
          leftTableId: table1.id,
          rightTableId: table2.id,
          leftColumn: col1.name,
          rightColumn: col2.name,
          confidence: "medium",
          reason: `Matching FK columns: ${col1.name}`,
        });
        seen.add(key);
        continue;
      }

      // MEDIUM: Exact name match for non-ID columns
      if (col1Lower === col2Lower && col1Lower.length > 2) {
        suggestions.push({
          leftTableId: table1.id,
          rightTableId: table2.id,
          leftColumn: col1.name,
          rightColumn: col2.name,
          confidence: "medium",
          reason: `Matching columns: ${col1.name}`,
        });
        seen.add(key);
        continue;
      }
    }
  }

  const confidenceOrder = { high: 0, medium: 1, low: 2 };
  suggestions.sort((a, b) => confidenceOrder[a.confidence] - confidenceOrder[b.confidence]);
  return suggestions;
}

/**
 * Get all join suggestions for a newly added table against existing tables.
 */
export function detectAllJoinSuggestions(
  newTable: JoinDetectionTable,
  existingTables: JoinDetectionTable[]
): JoinSuggestion[] {
  const allSuggestions: JoinSuggestion[] = [];

  if (!newTable?.columns || !existingTables) return allSuggestions;

  for (const existing of existingTables) {
    if (!existing?.columns) continue;
    if (existing.id === newTable.id) continue;
    allSuggestions.push(...detectJoinSuggestions(newTable, existing));
  }

  return allSuggestions;
}
