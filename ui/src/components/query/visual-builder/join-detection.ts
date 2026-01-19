/**
 * Join Detection Algorithm
 * Automatically suggests joins between tables based on column names and types
 */

import { CanvasTable, JoinSuggestion, ColumnInfo } from "../types";

// Common column names that typically represent primary/foreign keys
const ID_PATTERNS = ["id", "_id", "key", "_key", "pk", "_pk"];
const FK_SUFFIXES = ["_id", "_key", "_fk", "_pk"];

// Type compatibility for joins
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
  // Same type is always compatible
  if (type1.toLowerCase() === type2.toLowerCase()) return true;

  // Check if they're in the same type group
  const group1 = getTypeGroup(type1);
  const group2 = getTypeGroup(type2);

  if (group1 && group2 && group1 === group2) return true;

  return false;
}

function isIdColumn(columnName: string): boolean {
  const lowerName = columnName.toLowerCase();
  return ID_PATTERNS.some((pattern) => lowerName === pattern || lowerName.endsWith(pattern));
}

function isForeignKeyPattern(columnName: string, tableName: string): boolean {
  const lowerColumn = columnName.toLowerCase();
  const lowerTable = tableName.toLowerCase();

  // Check if column looks like tableName_id
  return FK_SUFFIXES.some((suffix) => {
    const expectedFk = lowerTable + suffix;
    return lowerColumn === expectedFk;
  });
}

function singularize(word: string): string {
  // Simple singularization rules
  if (word.endsWith("ies")) return word.slice(0, -3) + "y";
  if (word.endsWith("es")) return word.slice(0, -2);
  if (word.endsWith("s") && !word.endsWith("ss")) return word.slice(0, -1);
  return word;
}

/**
 * Detect potential join opportunities between two tables
 */
export function detectJoinSuggestions(
  table1: CanvasTable,
  table2: CanvasTable
): JoinSuggestion[] {
  const suggestions: JoinSuggestion[] = [];

  // Safety checks - ensure tables and schemas exist
  if (!table1?.schema?.columns || !table2?.schema?.columns) {
    return suggestions;
  }

  const seen = new Set<string>();

  const cols1 = table1.schema.columns;
  const cols2 = table2.schema.columns;
  const tableName1 = table1.schema.table?.toLowerCase() || "";
  const tableName2 = table2.schema.table?.toLowerCase() || "";
  const singular1 = singularize(tableName1);
  const singular2 = singularize(tableName2);

  for (const col1 of cols1) {
    for (const col2 of cols2) {
      const key = `${col1.name}-${col2.name}`;
      if (seen.has(key)) continue;

      // Skip if types aren't compatible
      if (!areTypesCompatible(col1.type, col2.type)) continue;

      // Check for HIGH confidence matches

      // 1. Exact column name match for ID columns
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

      // 2. Foreign key pattern: table2.table1_id → table1.id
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
          reason: `FK pattern: ${table2.schema.table}.${col2.name} → ${table1.schema.table}.${col1.name}`,
        });
        seen.add(key);
        continue;
      }

      // 3. Foreign key pattern: table1.table2_id → table2.id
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
          reason: `FK pattern: ${table1.schema.table}.${col1.name} → ${table2.schema.table}.${col2.name}`,
        });
        seen.add(key);
        continue;
      }

      // MEDIUM confidence matches

      // 4. Similar names ending in _id
      const col1Lower = col1.name.toLowerCase();
      const col2Lower = col2.name.toLowerCase();
      if (
        FK_SUFFIXES.some((suffix) => col1Lower.endsWith(suffix)) &&
        FK_SUFFIXES.some((suffix) => col2Lower.endsWith(suffix)) &&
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

      // 5. Exact name match for non-ID columns (might be a natural key)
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

  // Sort by confidence (high first, then medium, then low)
  const confidenceOrder = { high: 0, medium: 1, low: 2 };
  suggestions.sort((a, b) => confidenceOrder[a.confidence] - confidenceOrder[b.confidence]);

  return suggestions;
}

/**
 * Get all join suggestions for a newly added table against existing tables
 */
export function detectAllJoinSuggestions(
  newTable: CanvasTable,
  existingTables: CanvasTable[]
): JoinSuggestion[] {
  const allSuggestions: JoinSuggestion[] = [];

  // Safety check
  if (!newTable?.schema || !existingTables) {
    return allSuggestions;
  }

  for (const existingTable of existingTables) {
    if (!existingTable?.schema) continue;
    if (existingTable.id === newTable.id) continue;
    const suggestions = detectJoinSuggestions(newTable, existingTable);
    allSuggestions.push(...suggestions);
  }

  return allSuggestions;
}
