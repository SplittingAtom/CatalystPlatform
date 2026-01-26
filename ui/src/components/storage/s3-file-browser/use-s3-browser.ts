"use client";

import { useState, useCallback } from "react";
import { browseBucket } from "@/lib/api";
import type { BrowseBucketResponse, BucketFolder, BucketObject } from "@/types/storage";

interface UseS3BrowserState {
  data: BrowseBucketResponse | null;
  isLoading: boolean;
  error: string | null;
  currentPrefix: string;
  history: string[]; // Stack of previous prefixes for back navigation
}

interface UseS3BrowserReturn extends UseS3BrowserState {
  navigateTo: (prefix: string) => Promise<void>;
  navigateUp: () => Promise<void>;
  navigateHome: () => Promise<void>;
  navigateBack: () => Promise<void>;
  refresh: () => Promise<void>;
  loadMore: () => Promise<void>;
  canGoBack: boolean;
  canGoUp: boolean;
}

export function useS3Browser(bucketId: string): UseS3BrowserReturn {
  const [state, setState] = useState<UseS3BrowserState>({
    data: null,
    isLoading: false,
    error: null,
    currentPrefix: "",
    history: [],
  });

  const fetchData = useCallback(
    async (prefix: string, continuationToken?: string) => {
      setState((prev) => ({ ...prev, isLoading: true, error: null }));

      const result = await browseBucket(bucketId, {
        prefix,
        continuation_token: continuationToken,
      });

      if (result.error) {
        setState((prev) => ({
          ...prev,
          isLoading: false,
          error: result.error || "Failed to browse bucket",
        }));
        return;
      }

      setState((prev) => {
        // If loading more, append to existing data
        if (continuationToken && prev.data && result.data) {
          return {
            ...prev,
            isLoading: false,
            data: {
              ...result.data,
              folders: [...prev.data.folders, ...result.data.folders],
              objects: [...prev.data.objects, ...result.data.objects],
            },
          };
        }

        // Otherwise replace data
        return {
          ...prev,
          isLoading: false,
          data: result.data ?? null,
          currentPrefix: prefix,
        };
      });
    },
    [bucketId]
  );

  const navigateTo = useCallback(
    async (prefix: string) => {
      setState((prev) => ({
        ...prev,
        history: [...prev.history, prev.currentPrefix],
      }));
      await fetchData(prefix);
    },
    [fetchData]
  );

  const navigateUp = useCallback(async () => {
    const segments = state.currentPrefix.split("/").filter(Boolean);
    segments.pop();
    const newPrefix = segments.length > 0 ? segments.join("/") + "/" : "";

    setState((prev) => ({
      ...prev,
      history: [...prev.history, prev.currentPrefix],
    }));
    await fetchData(newPrefix);
  }, [state.currentPrefix, fetchData]);

  const navigateHome = useCallback(async () => {
    if (state.currentPrefix === "") return;

    setState((prev) => ({
      ...prev,
      history: [...prev.history, prev.currentPrefix],
    }));
    await fetchData("");
  }, [state.currentPrefix, fetchData]);

  const navigateBack = useCallback(async () => {
    if (state.history.length === 0) return;

    const newHistory = [...state.history];
    const previousPrefix = newHistory.pop() || "";

    setState((prev) => ({
      ...prev,
      history: newHistory,
    }));
    await fetchData(previousPrefix);
  }, [state.history, fetchData]);

  const refresh = useCallback(async () => {
    await fetchData(state.currentPrefix);
  }, [state.currentPrefix, fetchData]);

  const loadMore = useCallback(async () => {
    if (!state.data?.next_continuation_token) return;
    await fetchData(state.currentPrefix, state.data.next_continuation_token);
  }, [state.currentPrefix, state.data?.next_continuation_token, fetchData]);

  // Calculate navigation abilities
  const canGoBack = state.history.length > 0;
  const canGoUp = state.currentPrefix !== "";

  return {
    ...state,
    navigateTo,
    navigateUp,
    navigateHome,
    navigateBack,
    refresh,
    loadMore,
    canGoBack,
    canGoUp,
  };
}
