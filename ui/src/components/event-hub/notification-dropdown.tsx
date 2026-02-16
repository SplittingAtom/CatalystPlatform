"use client";

import { Check, Activity } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { useEventHub } from "./event-hub-provider";
import { EventCard } from "./event-card";

export function NotificationDropdown() {
  const { events, unreadCount, markAllRead, setFeedOpen } = useEventHub();
  const recentEvents = events.slice(0, 10);

  return (
    <div>
      <div className="flex items-center justify-between px-3 py-2">
        <h4 className="text-sm font-semibold">Notifications</h4>
        {unreadCount > 0 && (
          <Button
            variant="ghost"
            size="sm"
            className="h-7 text-xs"
            onClick={markAllRead}
          >
            <Check className="h-3 w-3 mr-1" />
            Mark all read
          </Button>
        )}
      </div>
      <Separator />
      <ScrollArea className="max-h-[400px]">
        {recentEvents.length === 0 ? (
          <div className="py-8 text-center text-sm text-muted-foreground">
            No events yet
          </div>
        ) : (
          <div className="divide-y">
            {recentEvents.map((item) => (
              <EventCard key={item.entry_id} item={item} compact />
            ))}
          </div>
        )}
      </ScrollArea>
      <Separator />
      <div className="p-2">
        <Button
          variant="ghost"
          size="sm"
          className="w-full text-xs"
          onClick={() => setFeedOpen(true)}
        >
          <Activity className="h-3 w-3 mr-1" />
          View Activity Feed
        </Button>
      </div>
    </div>
  );
}
