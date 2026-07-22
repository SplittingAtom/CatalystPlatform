"use client";

import { useState } from "react";
import { Activity, Boxes, GitBranch, Radio, Workflow, Zap } from "lucide-react";
import { useToast } from "@catalyst/ui";
import { SettingsShell } from "@/components/settings-nav";
import { Firehose } from "@/components/event-hub/firehose";
import { ReactionCanvas } from "@/components/event-hub/reaction-canvas";
import { ReactionGallery } from "@/components/event-hub/reaction-gallery";
import { CascadeView } from "@/components/event-hub/cascade-view";
import { FleetPanel } from "@/components/event-hub/fleet-panel";
import type { ReactionCreate } from "@/lib/reactions";

type Tab = "firehose" | "reactions" | "gallery" | "cascade" | "fleet";

const TABS: Array<{ key: Tab; label: string; icon: typeof Zap }> = [
  { key: "firehose", label: "Firehose", icon: Radio },
  { key: "reactions", label: "Reactions", icon: Workflow },
  { key: "gallery", label: "Gallery", icon: Boxes },
  { key: "cascade", label: "Cascade", icon: GitBranch },
  { key: "fleet", label: "Fleet & Budget", icon: Activity },
];

export default function EventHubPage() {
  const [tab, setTab] = useState<Tab>("firehose");
  // A recipe forked from the gallery seeds the canvas builder.
  const [draft, setDraft] = useState<ReactionCreate | null>(null);
  const toast = useToast();

  const fork = (recipe: ReactionCreate) => {
    setDraft(recipe);
    setTab("reactions");
    toast.success(`Forked “${recipe.name}” into the builder`);
  };

  return (
    <SettingsShell active="event-hub">
      <div className="flex items-center justify-between mb-4">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <Zap className="h-6 w-6 text-primary" /> Event Hub Console
        </h1>
        <p className="text-sm text-muted-foreground hidden md:block">
          when this event happens, wake this agent — event-driven agents, made visible
        </p>
      </div>

      <div className="flex gap-1 border-b border-border mb-5 overflow-x-auto">
        {TABS.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            className={`flex items-center gap-2 px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors whitespace-nowrap ${
              tab === key
                ? "border-primary text-primary"
                : "border-transparent text-muted-foreground hover:text-foreground"
            }`}
          >
            <Icon className="h-4 w-4" /> {label}
          </button>
        ))}
      </div>

      {tab === "firehose" && <Firehose />}
      {tab === "reactions" && (
        <ReactionCanvas seed={draft} onSeedConsumed={() => setDraft(null)} />
      )}
      {tab === "gallery" && <ReactionGallery onFork={fork} />}
      {tab === "cascade" && <CascadeView />}
      {tab === "fleet" && <FleetPanel />}
    </SettingsShell>
  );
}
