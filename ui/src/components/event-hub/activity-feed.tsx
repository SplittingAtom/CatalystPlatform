"use client";

import { X, Trash2, Wifi, WifiOff } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { useEventHub } from "./event-hub-provider";
import { EventCard } from "./event-card";

export function ActivityFeedPanel() {
  const { events, feedOpen, setFeedOpen, connectionStatus, clearEvents, enabled } =
    useEventHub();

  if (!enabled || !feedOpen) return null;

  return (
    <div className="fixed right-0 top-0 bottom-0 w-[400px] bg-background border-l shadow-lg z-50 flex flex-col">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-3 border-b">
        <div className="flex items-center gap-2">
          <h3 className="font-semibold text-sm">Activity Feed</h3>
          {connectionStatus === "connected" ? (
            <Wifi className="h-3 w-3 text-green-500" aria-label="Connected" />
          ) : (
            <WifiOff
              className="h-3 w-3 text-muted-foreground"
              aria-label="Disconnected"
            />
          )}
        </div>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            className="h-7 w-7 p-0"
            onClick={clearEvents}
            aria-label="Clear events"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </Button>
          <Button
            variant="ghost"
            size="sm"
            className="h-7 w-7 p-0"
            onClick={() => setFeedOpen(false)}
            aria-label="Close activity feed"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>
      </div>

      {/* Events List */}
      <ScrollArea className="flex-1">
        {events.length === 0 ? (
          <div className="py-12 text-center text-sm text-muted-foreground">
            <p>No events yet</p>
            <p className="text-xs mt-1">Events will appear here in real-time</p>
          </div>
        ) : (
          <div>
            {events.map((item) => (
              <EventCard key={item.entry_id} item={item} />
            ))}
          </div>
        )}
      </ScrollArea>

      {/* Footer */}
      <div className="border-t px-4 py-2">
        <p className="text-xs text-muted-foreground">
          {events.length} events &middot; {connectionStatus}
        </p>
      </div>
    </div>
  );
}
