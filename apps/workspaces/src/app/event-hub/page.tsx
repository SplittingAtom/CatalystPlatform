"use client";

import { useState } from "react";
import { BookOpen, GitBranch, Radio, Zap } from "lucide-react";
import { SettingsShell } from "@/components/settings-nav";
import { Firehose } from "@/components/event-hub/firehose";
import { Catalog } from "@/components/event-hub/catalog";
import { CascadeView } from "@/components/event-hub/cascade-view";

type Tab = "firehose" | "cascade" | "catalog";

const TABS: Array<{ key: Tab; label: string; icon: typeof Zap }> = [
  { key: "firehose", label: "Firehose", icon: Radio },
  { key: "cascade", label: "Cascade", icon: GitBranch },
  { key: "catalog", label: "Catalog", icon: BookOpen },
];

export default function EventHubPage() {
  const [tab, setTab] = useState<Tab>("firehose");

  return (
    <SettingsShell active="event-hub">
      <div className="flex items-center justify-between mb-4">
        <h1 className="text-2xl font-semibold flex items-center gap-2">
          <Zap className="h-6 w-6 text-primary" /> Event Hub Console
        </h1>
        <p className="text-sm text-muted-foreground hidden md:block">
          live platform events, the chain behind any one of them, and what each type means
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
      {tab === "cascade" && <CascadeView />}
      {tab === "catalog" && <Catalog />}
    </SettingsShell>
  );
}
