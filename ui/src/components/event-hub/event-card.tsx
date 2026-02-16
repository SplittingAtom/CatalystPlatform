"use client";

import type { EventItem } from "@/types/events";
import { EventTypeBadge } from "./event-type-badge";
import { getEventSummary, getRelativeTime } from "./event-utils";

interface EventCardProps {
  item: EventItem;
  compact?: boolean;
}

export function EventCard({ item, compact }: EventCardProps) {
  const { event } = item;
  const summary = getEventSummary(event);
  const time = getRelativeTime(event.timestamp);

  if (compact) {
    return (
      <div
        className={`px-3 py-2 hover:bg-muted/50 transition-colors ${
          !item.read ? "border-l-2 border-l-primary" : ""
        }`}
      >
        <div className="flex items-center justify-between gap-2">
          <EventTypeBadge eventType={event.event_type} />
          <span className="text-xs text-muted-foreground flex-shrink-0">
            {time}
          </span>
        </div>
        <p className="text-sm mt-1 text-foreground truncate">{summary}</p>
      </div>
    );
  }

  return (
    <div
      className={`px-4 py-3 border-b hover:bg-muted/50 transition-colors ${
        !item.read ? "bg-primary/5" : ""
      }`}
    >
      <div className="flex items-center justify-between gap-2 mb-1">
        <EventTypeBadge eventType={event.event_type} />
        <span className="text-xs text-muted-foreground">{time}</span>
      </div>
      <p className="text-sm text-foreground">{summary}</p>
      <p className="text-xs text-muted-foreground mt-1">
        {event.source} &middot; {event.actor.name || event.actor.id}
      </p>
    </div>
  );
}
