/**
 * Migration utilities for converting localStorage saved queries to Gists.
 */

import { createGist } from "@/lib/gists-api";
import type { GistCreate } from "@/types/gists";
import { FOLDER_TAG_PREFIX } from "@/types/gists";

import { STORAGE_KEYS } from "@/lib/constants";

const SAVED_QUERIES_KEY = STORAGE_KEYS.SAVED_QUERIES;
const MIGRATION_COMPLETE_KEY = STORAGE_KEYS.QUERIES_MIGRATED;

/**
 * Legacy saved query structure from localStorage.
 */
export interface LegacySavedQuery {
  id: string;
  name: string;
  description?: string;
  sql: string;
  folder?: string;
  createdAt: string;
  updatedAt: string;
}

/**
 * Check if there are legacy queries that need migration.
 */
export function hasLegacyQueries(): boolean {
  if (typeof window === "undefined") return false;

  const migrated = localStorage.getItem(MIGRATION_COMPLETE_KEY);
  if (migrated === "true") return false;

  const stored = localStorage.getItem(SAVED_QUERIES_KEY);
  if (!stored) return false;

  try {
    const parsed = JSON.parse(stored);
    return Array.isArray(parsed) && parsed.length > 0;
  } catch {
    return false;
  }
}

/**
 * Get legacy queries from localStorage.
 */
export function getLegacyQueries(): LegacySavedQuery[] {
  if (typeof window === "undefined") return [];

  const stored = localStorage.getItem(SAVED_QUERIES_KEY);
  if (!stored) return [];

  try {
    const parsed = JSON.parse(stored);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

/**
 * Migrate legacy queries from localStorage to Gists.
 * Returns the count of successfully migrated and failed queries.
 */
export async function migrateLegacyQueries(): Promise<{
  success: number;
  failed: number;
  errors: string[];
}> {
  const queries = getLegacyQueries();
  let success = 0;
  let failed = 0;
  const errors: string[] = [];

  for (const query of queries) {
    const tags: string[] = [];

    // Convert folder to tag
    if (query.folder) {
      tags.push(
        `${FOLDER_TAG_PREFIX}${query.folder.toLowerCase().replace(/\s+/g, "-")}`
      );
    }

    // Add a migration tag for tracking
    tags.push("migrated-from-local");

    const gistCreate: GistCreate = {
      title: query.name,
      description: query.description,
      language: "sql",
      content: query.sql,
      visibility: "private",
      tags,
    };

    const result = await createGist(gistCreate);

    if (result.error) {
      failed++;
      errors.push(`Failed to migrate "${query.name}": ${result.error}`);
    } else {
      success++;
    }
  }

  // Mark migration as complete if all queries were migrated successfully
  if (failed === 0 && success > 0) {
    localStorage.setItem(MIGRATION_COMPLETE_KEY, "true");
  }

  return { success, failed, errors };
}

/**
 * Mark migration as complete without actually migrating.
 * Use this when the user chooses to skip migration.
 */
export function skipMigration(): void {
  if (typeof window === "undefined") return;
  localStorage.setItem(MIGRATION_COMPLETE_KEY, "true");
}

/**
 * Clear the migration flag to allow re-migration.
 * Useful for testing or if the user wants to retry.
 */
export function resetMigrationFlag(): void {
  if (typeof window === "undefined") return;
  localStorage.removeItem(MIGRATION_COMPLETE_KEY);
}

/**
 * Clear legacy queries from localStorage after successful migration.
 */
export function clearLegacyQueries(): void {
  if (typeof window === "undefined") return;
  localStorage.removeItem(SAVED_QUERIES_KEY);
}
