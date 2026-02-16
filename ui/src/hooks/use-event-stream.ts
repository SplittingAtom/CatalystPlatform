"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import { getEventHubSseUrl } from "@/lib/event-hub-api";
import type { EventItem, EventEnvelope } from "@/types/events";

type ConnectionStatus = "connecting" | "connected" | "disconnected" | "error";

const MAX_EVENTS = 200;

export function useEventStream(
  streams: string[],
  eventTypes?: string[],
  enabled: boolean = true
) {
  const [events, setEvents] = useState<EventItem[]>([]);
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>("disconnected");
  const [error, setError] = useState<string | null>(null);
  const reconnectTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reconnectAttemptRef = useRef(0);

  const clearEvents = useCallback(() => setEvents([]), []);

  const streamsKey = streams.join(",");
  const typesKey = eventTypes?.join(",") || "";

  useEffect(() => {
    if (!enabled || streams.length === 0) {
      setConnectionStatus("disconnected");
      return;
    }

    const abortController = new AbortController();

    const connect = async () => {
      const url = getEventHubSseUrl({ streams, eventTypes });
      setConnectionStatus("connecting");
      setError(null);

      try {
        const response = await fetch(url, {
          signal: abortController.signal,
          headers: { Accept: "text/event-stream" },
        });

        if (!response.ok) {
          throw new Error(`SSE connection failed: ${response.status}`);
        }

        setConnectionStatus("connected");
        reconnectAttemptRef.current = 0;

        const reader = response.body?.getReader();
        if (!reader) throw new Error("No response body");

        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
          const { done, value } = await reader.read();
          if (done) break;

          buffer += decoder.decode(value, { stream: true });
          const parts = buffer.split("\n\n");
          buffer = parts.pop() || "";

          for (const part of parts) {
            const lines = part.split("\n");
            let eventType = "";
            let dataStr = "";

            for (const line of lines) {
              if (line.startsWith("event: ")) {
                eventType = line.slice(7).trim();
              } else if (line.startsWith("data: ")) {
                dataStr = line.slice(6);
              }
            }

            if (eventType && dataStr) {
              try {
                const data = JSON.parse(dataStr);
                const item: EventItem = {
                  entry_id: data.entry_id || `${Date.now()}`,
                  event: {
                    event_type: data.event_type || eventType,
                    source: data.source || "",
                    timestamp: data.timestamp || new Date().toISOString(),
                    correlation_id: data.correlation_id || "",
                    actor: data.actor || { type: "system", id: "", name: "" },
                    subject: data.subject || { type: "", identifier: "" },
                    data: data.data || {},
                    metadata: data.metadata || { module: "" },
                  },
                  read: false,
                };
                setEvents((prev) => {
                  const next = [item, ...prev];
                  return next.length > MAX_EVENTS ? next.slice(0, MAX_EVENTS) : next;
                });
              } catch {
                // Skip malformed events
              }
            }
          }
        }

        // Stream ended naturally, reconnect
        if (!abortController.signal.aborted) {
          setConnectionStatus("disconnected");
          reconnectTimeoutRef.current = setTimeout(connect, 1000);
        }
      } catch (err: unknown) {
        if (err instanceof Error && err.name === "AbortError") return;
        setConnectionStatus("error");
        setError(err instanceof Error ? err.message : "Connection failed");

        const attempt = reconnectAttemptRef.current++;
        const delay = Math.min(1000 * Math.pow(2, attempt), 30000);
        reconnectTimeoutRef.current = setTimeout(connect, delay);
      }
    };

    connect();

    return () => {
      abortController.abort();
      if (reconnectTimeoutRef.current) {
        clearTimeout(reconnectTimeoutRef.current);
      }
    };
  }, [enabled, streamsKey, typesKey]);

  return { events, connectionStatus, error, clearEvents };
}
