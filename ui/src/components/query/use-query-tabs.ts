import { useState, useEffect, useRef, useCallback } from "react";
import { arrayMove } from "@dnd-kit/sortable";
import { toast } from "sonner";
import { STORAGE_KEYS } from "@/lib/constants";
import {
  QueryTabState,
  QueryTabsState,
  MAX_TABS,
  createDefaultTab,
  deriveTabTitle,
} from "./query-tab-types";

const PERSIST_DEBOUNCE_MS = 500;

function loadFromStorage(): QueryTabsState {
  if (typeof window === "undefined") {
    const tab = createDefaultTab();
    return { tabs: [tab], activeTabId: tab.id };
  }

  try {
    const raw = localStorage.getItem(STORAGE_KEYS.QUERY_TABS);
    if (raw) {
      const parsed = JSON.parse(raw) as QueryTabsState;
      if (parsed.tabs && parsed.tabs.length > 0 && parsed.activeTabId) {
        // Ensure activeTabId points to an existing tab
        const activeExists = parsed.tabs.some((t) => t.id === parsed.activeTabId);
        if (!activeExists) {
          parsed.activeTabId = parsed.tabs[0].id;
        }
        return parsed;
      }
    }
  } catch {
    // Corrupted storage — fall through
  }

  // Migrate legacy query mode if present
  const baseTab = createDefaultTab();
  const legacyMode = localStorage.getItem(STORAGE_KEYS.QUERY_MODE);
  const tab = legacyMode === "visual" ? { ...baseTab, mode: "visual" as const } : baseTab;
  // Remove legacy key after migration
  localStorage.removeItem(STORAGE_KEYS.QUERY_MODE);

  return { tabs: [tab], activeTabId: tab.id };
}

export function useQueryTabs() {
  const [state, setState] = useState<QueryTabsState>(loadFromStorage);
  const persistTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Keep a ref to latest state for beforeunload flush
  const stateRef = useRef(state);
  stateRef.current = state;

  // Debounced localStorage persistence
  useEffect(() => {
    if (persistTimerRef.current) {
      clearTimeout(persistTimerRef.current);
    }
    persistTimerRef.current = setTimeout(() => {
      try {
        localStorage.setItem(STORAGE_KEYS.QUERY_TABS, JSON.stringify(state));
      } catch {
        // Storage full or unavailable
      }
    }, PERSIST_DEBOUNCE_MS);

    return () => {
      if (persistTimerRef.current) {
        clearTimeout(persistTimerRef.current);
      }
    };
  }, [state]);

  // Flush to localStorage on page close to prevent data loss
  useEffect(() => {
    function handleBeforeUnload() {
      if (persistTimerRef.current) {
        clearTimeout(persistTimerRef.current);
        persistTimerRef.current = null;
      }
      try {
        localStorage.setItem(STORAGE_KEYS.QUERY_TABS, JSON.stringify(stateRef.current));
      } catch {
        // Storage full or unavailable
      }
    }
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, []);

  const activeTab = state.tabs.find((t) => t.id === state.activeTabId) ?? state.tabs[0];

  const createTab = useCallback((initialSql?: string) => {
    setState((prev) => {
      if (prev.tabs.length >= MAX_TABS) {
        toast.warning(`Maximum ${MAX_TABS} tabs allowed`);
        return prev;
      }
      const baseTab = createDefaultTab();
      const newTab = initialSql
        ? { ...baseTab, sql: initialSql, title: deriveTabTitle(initialSql) }
        : baseTab;
      return {
        tabs: [...prev.tabs, newTab],
        activeTabId: newTab.id,
      };
    });
  }, []);

  const closeTab = useCallback((tabId: string) => {
    setState((prev) => {
      if (prev.tabs.length <= 1) {
        // Replace last tab with fresh empty tab
        const freshTab = createDefaultTab();
        return { tabs: [freshTab], activeTabId: freshTab.id };
      }

      const index = prev.tabs.findIndex((t) => t.id === tabId);
      const newTabs = prev.tabs.filter((t) => t.id !== tabId);

      let newActiveId = prev.activeTabId;
      if (prev.activeTabId === tabId) {
        // Prefer right neighbor, then left
        const nextIndex = Math.min(index, newTabs.length - 1);
        newActiveId = newTabs[nextIndex].id;
      }

      return { tabs: newTabs, activeTabId: newActiveId };
    });
  }, []);

  const switchTab = useCallback((tabId: string) => {
    setState((prev) => {
      if (prev.activeTabId === tabId) return prev;
      return { ...prev, activeTabId: tabId };
    });
  }, []);

  const updateTabState = useCallback((tabId: string, patch: Partial<QueryTabState>) => {
    setState((prev) => {
      const tabs = prev.tabs.map((tab) => {
        if (tab.id !== tabId) return tab;

        const updated = { ...tab, ...patch };

        // Auto-derive title when SQL changes and title not manually set
        if (
          patch.sql !== undefined &&
          !updated.titleManuallySet
        ) {
          updated.title = deriveTabTitle(updated.sql);
        }

        return updated;
      });
      return { ...prev, tabs };
    });
  }, []);

  const renameTab = useCallback((tabId: string, title: string) => {
    setState((prev) => ({
      ...prev,
      tabs: prev.tabs.map((tab) =>
        tab.id === tabId
          ? { ...tab, title: title || "New Query", titleManuallySet: true }
          : tab
      ),
    }));
  }, []);

  const reorderTabs = useCallback((activeId: string, overId: string) => {
    setState((prev) => {
      const oldIndex = prev.tabs.findIndex((t) => t.id === activeId);
      const newIndex = prev.tabs.findIndex((t) => t.id === overId);
      if (oldIndex === -1 || newIndex === -1) return prev;
      return { ...prev, tabs: arrayMove(prev.tabs, oldIndex, newIndex) };
    });
  }, []);

  const closeOtherTabs = useCallback((keepTabId: string) => {
    setState((prev) => {
      const kept = prev.tabs.find((t) => t.id === keepTabId);
      if (!kept) return prev;
      return { tabs: [kept], activeTabId: kept.id };
    });
  }, []);

  const closeAllTabs = useCallback(() => {
    const freshTab = createDefaultTab();
    setState({ tabs: [freshTab], activeTabId: freshTab.id });
  }, []);

  const duplicateTab = useCallback((tabId: string) => {
    setState((prev) => {
      if (prev.tabs.length >= MAX_TABS) {
        toast.warning(`Maximum ${MAX_TABS} tabs allowed`);
        return prev;
      }
      const source = prev.tabs.find((t) => t.id === tabId);
      if (!source) return prev;

      const newTab: QueryTabState = {
        ...source,
        id: `tab-${Date.now()}-${Math.random().toString(36).slice(2, 11)}`,
        title: source.title + " (Copy)",
        titleManuallySet: source.titleManuallySet,
        createdAt: Date.now(),
      };

      const sourceIndex = prev.tabs.findIndex((t) => t.id === tabId);
      const newTabs = [...prev.tabs];
      newTabs.splice(sourceIndex + 1, 0, newTab);

      return { tabs: newTabs, activeTabId: newTab.id };
    });
  }, []);

  return {
    tabs: state.tabs,
    activeTab,
    createTab,
    closeTab,
    switchTab,
    updateTabState,
    renameTab,
    reorderTabs,
    duplicateTab,
    closeOtherTabs,
    closeAllTabs,
  };
}
