export interface Actor {
  type: "user" | "system" | "service";
  id: string;
  name: string;
}

export interface Subject {
  type: string;
  identifier: string;
  catalog?: string;
  namespace?: string;
}

export interface EventMetadata {
  module: string;
  correlation_id?: string;
  trace_id?: string;
}

export interface EventEnvelope {
  event_type: string;
  source: string;
  timestamp: string;
  correlation_id: string;
  actor: Actor;
  subject: Subject;
  data: Record<string, unknown>;
  metadata: EventMetadata;
}

export interface EventItem {
  entry_id: string;
  event: EventEnvelope;
  read: boolean;
}

export interface StreamInfo {
  max_length: number;
  max_age_days: number;
  current_length: number;
}

export interface EventHubHealth {
  status: string;
  valkey_connected: boolean;
  streams: Record<string, { length: number; groups?: number }>;
}

export interface EventStreamFilters {
  streams: string[];
  eventTypes?: string[];
}
