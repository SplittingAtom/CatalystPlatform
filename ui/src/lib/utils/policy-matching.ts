import type { DataPolicy } from "@/types/data-policies";

/**
 * Check if a value matches a glob-like pattern.
 * Supports: "*" (match all), "prefix*", "*suffix", "pre*suf", exact match.
 */
export function matchesPattern(pattern: string, value: string): boolean {
  if (pattern === "*") return true;
  if (!pattern.includes("*")) return pattern === value;

  // Convert glob pattern to regex: escape regex special chars, replace * with .*
  const escaped = pattern.replace(/[.+^${}()|[\]\\]/g, "\\$&");
  const regexStr = `^${escaped.replace(/\*/g, ".*")}$`;
  return new RegExp(regexStr).test(value);
}

/**
 * Filter policies that apply to a specific catalog node.
 * - catalog level: matches catalog_pattern
 * - namespace level: matches catalog + namespace patterns
 * - table/view level: matches all 3 patterns
 */
export function filterPoliciesForNode(
  policies: DataPolicy[],
  catalog: string,
  namespace?: string,
  table?: string
): DataPolicy[] {
  return policies.filter((policy) => {
    if (!matchesPattern(policy.catalog_pattern, catalog)) return false;
    if (namespace !== undefined && !matchesPattern(policy.namespace_pattern, namespace)) return false;
    if (table !== undefined && !matchesPattern(policy.table_pattern, table)) return false;
    return true;
  });
}
