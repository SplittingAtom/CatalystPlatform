import { StatusDot } from "@catalyst/ui";
import { ageFrom } from "@/lib/age";
import { connectionLabel, NOT_RECORDED, type DeployEntry } from "@/lib/deployments";

const TONE: Record<string, "success" | "warning" | "error" | "neutral"> = {
  succeeded: "success", failed: "error", queued: "warning", running: "warning", started: "warning",
};

/** Every deploy with its commit, the person, and where it came from. Client,
 * agent and conversation are the caller's own words and are labelled so. */
export function DeployEntries({ entries }: { entries: DeployEntry[] }) {
  if (entries.length === 0) {
    return <p className="mt-2 text-xs text-muted-foreground">No deploys recorded.</p>;
  }
  return (
    <ul className="mt-2 space-y-2">
      {entries.map((e) => {
        const connection = connectionLabel(e.connection);
        const reported = [
          e.client && `client ${e.client}`,
          e.agent && `agent ${e.agent}`,
          e.conversation && `conversation ${e.conversation}`,
        ].filter(Boolean).join(" · ");
        return (
          <li key={e.key} className="text-xs">
            <div className="flex flex-wrap items-center gap-x-2">
              <StatusDot status={TONE[e.status] ?? "neutral"} label={e.status} />
              <span className="font-medium">{e.what}</span>
              {e.version != null && <span>v{e.version}</span>}
              <span>commit {e.commit
                ? <span className="font-mono">{e.commit.slice(0, 10)}</span> : NOT_RECORDED}</span>
              <span>by {e.person ?? NOT_RECORDED}</span>
              {connection && <span className="text-muted-foreground">({connection})</span>}
              <span className="ml-auto text-muted-foreground" title={new Date(e.at).toLocaleString()}>
                {ageFrom(e.at)}
              </span>
            </div>
            <p className="break-words pl-4 text-muted-foreground">
              {reported ? `Reported by the caller: ${reported}` : `Client ${NOT_RECORDED}`}
            </p>
            {e.status === "failed" && e.message && (
              <p className="break-words pl-4 text-status-error">{e.message}</p>
            )}
          </li>
        );
      })}
    </ul>
  );
}
