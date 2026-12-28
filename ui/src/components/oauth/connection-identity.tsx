import { ShieldCheck, ShieldQuestion, UserCog } from "lucide-react";
import { connectionLabel } from "@/lib/oauth-connections";

type Client = Parameters<typeof connectionLabel>[0];

/**
 * How an application is named in a list: the verified address first, the name
 * it gives itself second and labelled as its own.
 */
export function ConnectionIdentity({ client }: { client: Client }) {
  const label = connectionLabel(client);
  const Icon = label.trust === "verified" ? ShieldCheck : label.trust === "administrator" ? UserCog : ShieldQuestion;
  return (
    <div className="min-w-0" data-testid="connection-client" data-trust={label.trust}>
      <div className="flex items-center gap-1.5 font-medium">
        <Icon
          className={`h-4 w-4 shrink-0 ${label.trust === "verified" ? "text-emerald-600" : "text-muted-foreground"}`}
          aria-hidden
        />
        <span className="truncate" data-testid="connection-client-identity">
          {label.heading}
        </span>
      </div>
      {label.trust === "verified" && (
        <div className="truncate text-xs text-muted-foreground" title={client.client_id} data-testid="connection-client-address">
          {client.client_id}
        </div>
      )}
      {label.claimedName && (
        <div className="truncate text-xs text-muted-foreground">
          Calls itself <span data-testid="connection-client-name">{label.claimedName}</span>
        </div>
      )}
    </div>
  );
}
