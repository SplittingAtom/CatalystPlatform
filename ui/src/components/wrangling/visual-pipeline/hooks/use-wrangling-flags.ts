"use client";

/**
 * Hook to fetch and cache wrangling engine feature flags
 */

import { useState, useEffect, useCallback } from "react";
import { getFeatureFlag } from "@/lib/api";
import type { WranglingEngine } from "../types";

// Feature flag keys
const FLAG_WRANGLER_POLARS = "wrangler_polars";
const FLAG_WRANGLER_PANDAS = "wrangler_pandas";

interface WranglingFlags {
  polarsEnabled: boolean;
  pandasEnabled: boolean;
  loading: boolean;
  error: string | null;
  // Computed properties
  showToggle: boolean;
  defaultEngine: WranglingEngine | null;
  availableEngines: WranglingEngine[];
}

// Cache the flags to avoid refetching on every render
let cachedFlags: { polars: boolean; pandas: boolean } | null = null;
let cacheTimestamp: number = 0;
const CACHE_TTL = 60000; // 1 minute cache

export function useWranglingFlags(): WranglingFlags {
  const [polarsEnabled, setPolarsEnabled] = useState(true); // Default to true
  const [pandasEnabled, setPandasEnabled] = useState(true); // Default to true
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchFlags = useCallback(async () => {
    // Check cache first
    const now = Date.now();
    if (cachedFlags && now - cacheTimestamp < CACHE_TTL) {
      setPolarsEnabled(cachedFlags.polars);
      setPandasEnabled(cachedFlags.pandas);
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);

    try {
      // Fetch both flags in parallel
      const [polarsResult, pandasResult] = await Promise.all([
        getFeatureFlag(FLAG_WRANGLER_POLARS),
        getFeatureFlag(FLAG_WRANGLER_PANDAS),
      ]);

      // If flag doesn't exist, default to enabled
      const polars = polarsResult.data?.enabled ?? true;
      const pandas = pandasResult.data?.enabled ?? true;

      setPolarsEnabled(polars);
      setPandasEnabled(pandas);

      // Update cache
      cachedFlags = { polars, pandas };
      cacheTimestamp = now;
    } catch (err) {
      // On error, default to both enabled
      setError(String(err));
      setPolarsEnabled(true);
      setPandasEnabled(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchFlags();
  }, [fetchFlags]);

  // Show toggle only if both engines are enabled
  const showToggle = polarsEnabled && pandasEnabled;

  // Determine available engines
  const availableEngines: WranglingEngine[] = [];
  if (polarsEnabled) availableEngines.push("polars");
  if (pandasEnabled) availableEngines.push("pandas");

  // Determine default engine (prefer polars if both enabled)
  let defaultEngine: WranglingEngine | null = null;
  if (polarsEnabled) {
    defaultEngine = "polars";
  } else if (pandasEnabled) {
    defaultEngine = "pandas";
  }

  return {
    polarsEnabled,
    pandasEnabled,
    loading,
    error,
    showToggle,
    defaultEngine,
    availableEngines,
  };
}

/**
 * Invalidate the cached flags (call when flags are updated elsewhere)
 */
export function invalidateWranglingFlagsCache() {
  cachedFlags = null;
  cacheTimestamp = 0;
}
