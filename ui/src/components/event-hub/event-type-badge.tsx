"use client";

import { getEventTypeColor } from "./event-utils";

interface EventTypeBadgeProps {
  eventType: string;
}

export function EventTypeBadge({ eventType }: EventTypeBadgeProps) {
  const colorClass = getEventTypeColor(eventType);
  return (
    <span
      className={`inline-flex items-center px-1.5 py-0.5 rounded text-xs font-medium ${colorClass}`}
    >
      {eventType}
    </span>
  );
}
