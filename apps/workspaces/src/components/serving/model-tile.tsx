"use client";

import { ArrowUpCircle, ExternalLink, Globe, KeyRound, Trash2 } from "lucide-react";
import {
  Card, CardAction, CardContent, CardDescription, CardFooter, CardHeader, CardTitle,
  Sparkline, StatusDot, Tooltip,
} from "@catalyst/ui";
import type { ServedModel } from "@/lib/api";
import {
  DEPLOYMENT_STATUS_STYLE, servingExternalBase, type DeploymentStatusStyle,
} from "@/lib/serving";
import { ageFrom } from "@/lib/age";
import { CopyButton } from "@/components/serving/copy-button";

const NO_DEPLOYMENT_STYLE: DeploymentStatusStyle = {
  label: "Not deployed", tone: "neutral", rail: "bg-muted-foreground", pulse: false,
};

/** Flat placeholder series until request metrics land in phase 2. */
const FLAT_LINE = Array.from({ length: 24 }, () => 0.5);

export interface ModelTileActions {
  open: (m: ServedModel) => void;
  promote: (m: ServedModel) => void;
  remove: (m: ServedModel) => void;
}

/**
 * One Deployed Model, one frame — same anatomy as WorkloadTile (status rail,
 * dot + name header, type-aware band, fixed footer) so the Models tab reads
 * as part of the same grid family.
 */
export function ModelTile({ model, owner, repo, actions }: {
  model: ServedModel;
  owner: string;
  repo: string;
  actions: ModelTileActions;
}) {
  const d = model.deployment ?? null;
  const style = d ? DEPLOYMENT_STATUS_STYLE[d.status] : NO_DEPLOYMENT_STYLE;
  const externalUrl = servingExternalBase(owner, repo, model.slug);
  const isPublic = d?.auth_mode === "public";

  return (
    <Card role="button" tabIndex={0}
      onClick={() => actions.open(model)}
      onKeyDown={(e) => { if (e.key === "Enter") actions.open(model); }}
      className="relative min-h-[240px] py-4 gap-3 overflow-hidden cursor-pointer text-left">
      {/* Status rail: state readable from peripheral vision, never colour alone. */}
      <span aria-hidden
        className={`absolute left-0 top-0 bottom-0 w-[3px] ${style.rail} ${style.pulse ? "animate-pulse" : ""}`} />

      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 min-w-0">
          <Tooltip label={style.label} align="left" side="bottom">
            <span className="flex items-center text-xs shrink-0 py-1">
              <StatusDot status={style.tone} pulse={style.pulse} label={style.label} />
            </span>
          </Tooltip>
          <span className="truncate" title={model.name}>{model.name}</span>
          {d?.active_version != null && (
            <span className="shrink-0 rounded-full border px-1.5 text-xs font-normal text-muted-foreground"
              title="Active version">
              v{d.active_version}
            </span>
          )}
        </CardTitle>
        {d && (
          <CardAction>
            {isPublic ? (
              <Tooltip label="Publicly reachable — no API key required" align="right" side="bottom">
                <span className="inline-flex items-center gap-1 rounded-full border border-status-warning/60 bg-status-warning/10 px-1.5 py-0.5 text-[10px] text-status-warning">
                  <Globe className="h-3 w-3" /> Public
                </span>
              </Tooltip>
            ) : (
              <Tooltip label="Callers authenticate with an X-API-Key header" align="right" side="bottom">
                <span className="inline-flex items-center gap-1 rounded-full border px-1.5 py-0.5 text-[10px] text-muted-foreground">
                  <KeyRound className="h-3 w-3" /> API key
                </span>
              </Tooltip>
            )}
          </CardAction>
        )}
        <CardDescription className="text-xs truncate" title={model.description ?? undefined}>
          {model.description || model.slug}
          {d && <> · {d.resource_profile}</>}
        </CardDescription>
      </CardHeader>

      <CardContent className="flex-1 px-4 space-y-2">
        {/* Band: status detail, or a placeholder sparkline while healthy. */}
        {d ? (
          d.status === "healthy" ? (
            <Tooltip label="Request metrics arrive in phase 2 — placeholder for now" align="left">
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <span className="w-8">REQ</span>
                <Sparkline data={FLAT_LINE} max={1} width={110} height={18} color="var(--muted-foreground)" />
              </div>
            </Tooltip>
          ) : (
            <p className={`text-xs ${d.status === "failed" ? "text-status-error" : "text-muted-foreground"}`}>
              {style.label}{d.status_message ? ` — ${d.status_message}` : "…"}
            </p>
          )
        ) : (
          <p className="text-xs text-muted-foreground">
            Registered, no deployment yet — open to deploy a version.
          </p>
        )}
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          <span title={model.created_at}>registered {ageFrom(model.created_at)} ago</span>
        </div>
      </CardContent>

      {/* Footer: identical geometry on every tile. */}
      <CardFooter className="border-t px-4 pt-3 gap-2"
        onClick={(e) => e.stopPropagation()}>
        <Tooltip label="Open the model page" align="left">
          <button onClick={() => actions.open(model)} aria-label="Open"
            className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90">
            <ExternalLink className="h-4 w-4" /> Open
          </button>
        </Tooltip>

        <div className="ml-auto flex items-center gap-0.5">
          <span onClick={(e) => e.stopPropagation()}>
            <CopyButton text={externalUrl} label="Endpoint" title={`Copy ${externalUrl}`} />
          </span>
          <Tooltip label={d ? "Promote a version…" : "No deployment to promote"} align="right">
            <button onClick={() => actions.promote(model)} disabled={!d} aria-label="Promote"
              className="p-1.5 rounded hover:bg-secondary disabled:opacity-40 disabled:hover:bg-transparent disabled:cursor-not-allowed">
              <ArrowUpCircle className="h-4 w-4" />
            </button>
          </Tooltip>
          <Tooltip label="Delete" align="right">
            <button onClick={() => actions.remove(model)} aria-label="Delete"
              className="p-1.5 rounded text-status-error hover:bg-status-error/10">
              <Trash2 className="h-4 w-4" />
            </button>
          </Tooltip>
        </div>
      </CardFooter>
    </Card>
  );
}
