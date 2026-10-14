import type { EventEnvelope } from "@/types/events";

/** Human-readable stream labels */
const STREAM_LABELS: Record<string, string> = {
  "events:catalog": "Catalog",
  "events:schema": "Schema",
  "events:auth": "Auth",
  "events:query": "Query",
  "events:ingestion": "Ingestion",
  "events:config": "Config",
  "events:scheduler": "Scheduler",
  "events:workloads": "Workloads",
  "events:storage": "Storage",
  "events:system": "System",
};

export function getStreamLabel(stream: string): string {
  return STREAM_LABELS[stream] || stream.replace("events:", "");
}

/** All available streams */
export const ALL_STREAMS = Object.keys(STREAM_LABELS);

/** Event type to summary text */
export function getEventSummary(event: EventEnvelope): string {
  const { event_type, subject, actor } = event;
  const actorName = actor.name || actor.id || "System";
  const subjectId = subject.identifier || "";

  const summaries: Record<string, string> = {
    "table.created": `${actorName} created table ${subjectId}`,
    "table.dropped": `${actorName} dropped table ${subjectId}`,
    "table.updated": `${actorName} updated table ${subjectId}`,
    "namespace.created": `${actorName} created namespace ${subjectId}`,
    "namespace.dropped": `${actorName} dropped namespace ${subjectId}`,
    "query.executed": `${actorName} executed a query`,
    "query.failed": `Query failed for ${actorName}`,
    "ingestion.completed": `Ingestion completed: ${subjectId}`,
    "ingestion.failed": `Ingestion failed: ${subjectId}`,
    "user.login": `${actorName} logged in`,
    "user.created": `${actorName} created a user`,
    "user.deleted": `${actorName} deleted a user`,
    "user.deactivated": `${actorName} deactivated a user`,
    "user.reactivated": `${actorName} reactivated a user`,
    "user.password_reset": `${actorName} reset a user's password`,
    "user.groups_synced": `Group memberships synced for a user`,
    "permission.changed": `${actorName} changed ${subjectId}'s permissions`,
    "group.role_assigned": `${actorName} assigned a role to group ${subjectId}`,
    "group.role_removed": `${actorName} removed the role from group ${subjectId}`,
    "group.synced": `Group ${subjectId} synced from the identity provider`,
    "apikey.revoked": `${actorName} revoked a service account key`,
    "apikey.rotated": `${actorName} rotated a service account key`,
    "personal_key.revoked": `A personal API key was revoked`,
    "personal_key.rotated": `${actorName} rotated a personal API key`,
    "flag.toggled": `${actorName} toggled flag ${subjectId}`,
    "config.updated": `${actorName} updated config ${subjectId}`,
  };

  return summaries[event_type] || `${actorName}: ${event_type}`;
}

/** Relative time string */
export function getRelativeTime(timestamp: string): string {
  const now = Date.now();
  const then = new Date(timestamp).getTime();
  const diff = now - then;
  const seconds = Math.floor(diff / 1000);

  if (seconds < 5) return "just now";
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

/** Color class for event type category */
export function getEventTypeColor(eventType: string): string {
  const category = eventType.split(".")[0];
  const colors: Record<string, string> = {
    table: "bg-blue-500/10 text-blue-600 dark:text-blue-400",
    namespace: "bg-purple-500/10 text-purple-600 dark:text-purple-400",
    query: "bg-green-500/10 text-green-600 dark:text-green-400",
    ingestion: "bg-amber-500/10 text-amber-600 dark:text-amber-400",
    user: "bg-rose-500/10 text-rose-600 dark:text-rose-400",
    flag: "bg-cyan-500/10 text-cyan-600 dark:text-cyan-400",
    config: "bg-cyan-500/10 text-cyan-600 dark:text-cyan-400",
    schema: "bg-indigo-500/10 text-indigo-600 dark:text-indigo-400",
  };
  return colors[category] || "bg-muted text-muted-foreground";
}
