"use client";

import {
  createContext,
  useContext,
  useState,
  useCallback,
  useEffect,
  type ReactNode,
} from "react";
import { useEventStream } from "@/hooks/use-event-stream";
import { getEventHubHealth } from "@/lib/event-hub-api";
import { ALL_STREAMS } from "./event-utils";
import type { EventItem } from "@/types/events";

interface EventHubContextValue {
  events: EventItem[];
  unreadCount: number;
  connectionStatus: string;
  error: string | null;
  feedOpen: boolean;
  enabled: boolean;
  setFeedOpen: (open: boolean) => void;
  markAllRead: () => void;
  clearEvents: () => void;
}

const EventHubContext = createContext<EventHubContextValue | null>(null);

export function useEventHub() {
  const ctx = useContext(EventHubContext);
  if (!ctx) throw new Error("useEventHub must be used within EventHubProvider");
  return ctx;
}

interface EventHubProviderProps {
  children: ReactNode;
}

export function EventHubProvider({ children }: EventHubProviderProps) {
  const [enabled, setEnabled] = useState(false);
  const [feedOpen, setFeedOpen] = useState(false);
  const [readIds, setReadIds] = useState<Set<string>>(new Set());

  // Check if event hub is available
  useEffect(() => {
    let cancelled = false;
    const check = async () => {
      try {
        const result = await getEventHubHealth();
        if (!cancelled && result.data && result.data.status !== "unavailable") {
          setEnabled(true);
        }
      } catch {
        // Event Hub not available
      }
    };
    check();
    return () => {
      cancelled = true;
    };
  }, []);

  const { events, connectionStatus, error, clearEvents } = useEventStream(
    ALL_STREAMS,
    undefined,
    enabled
  );

  const unreadCount = events.filter((e) => !readIds.has(e.entry_id)).length;

  const markAllRead = useCallback(() => {
    setReadIds(new Set(events.map((e) => e.entry_id)));
  }, [events]);

  const eventsWithReadState = events.map((e) => ({
    ...e,
    read: readIds.has(e.entry_id),
  }));

  return (
    <EventHubContext.Provider
      value={{
        events: eventsWithReadState,
        unreadCount,
        connectionStatus,
        error,
        feedOpen,
        enabled,
        setFeedOpen,
        markAllRead,
        clearEvents,
      }}
    >
      {children}
    </EventHubContext.Provider>
  );
}
