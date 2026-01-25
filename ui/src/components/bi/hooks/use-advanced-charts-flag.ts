"use client";

/**
 * Hook to check if advanced BI charts are enabled via feature flag
 */

import { useState, useEffect, useCallback } from "react";
import { getFeatureFlag } from "@/lib/api";

const FLAG_BI_ADVANCED_CHARTS = "bi_advanced_charts";

interface AdvancedChartsFlag {
  enabled: boolean;
  loading: boolean;
  error: string | null;
}

// Cache the flag to avoid refetching on every render
let cachedEnabled: boolean | null = null;
let cacheTimestamp: number = 0;
const CACHE_TTL = 60000; // 1 minute cache

export function useAdvancedChartsFlag(): AdvancedChartsFlag {
  const [enabled, setEnabled] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const fetchFlag = useCallback(async () => {
    // Check cache first
    const now = Date.now();
    if (cachedEnabled !== null && now - cacheTimestamp < CACHE_TTL) {
      setEnabled(cachedEnabled);
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);

    try {
      const result = await getFeatureFlag(FLAG_BI_ADVANCED_CHARTS);
      // If flag doesn't exist, default to disabled
      const isEnabled = result.data?.enabled ?? false;
      setEnabled(isEnabled);

      // Update cache
      cachedEnabled = isEnabled;
      cacheTimestamp = now;
    } catch (err) {
      // On error, default to disabled
      setError(String(err));
      setEnabled(false);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchFlag();
  }, [fetchFlag]);

  return {
    enabled,
    loading,
    error,
  };
}

/**
 * Invalidate the cached flag (call when flag is updated elsewhere)
 */
export function invalidateAdvancedChartsFlagCache() {
  cachedEnabled = null;
  cacheTimestamp = 0;
}
