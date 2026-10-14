"use client";

import { Brain, MessageSquare, Plug, Puzzle, Settings as SettingsIcon, Sparkles } from "lucide-react";

export type AgentsSubnavKey = "chat" | "agents" | "skills" | "connections" | "memory" | "settings";

export const AGENTS_SUBNAV: ReadonlyArray<{ key: AgentsSubnavKey; label: string; href: string; icon: typeof Brain; hint: string }> = [
  { key: "chat", label: "Chat", href: "/agents", icon: MessageSquare, hint: "Sessions with your agent" },
  { key: "agents", label: "Agents", href: "/agents/editor", icon: Sparkles, hint: "Create, edit, fork and publish agent definitions" },
  { key: "skills", label: "Skills", href: "/agents/skills", icon: Puzzle, hint: "Skill bundles: enable, edit, create" },
  { key: "connections", label: "Connections", href: "/agents/connections", icon: Plug, hint: "Remote MCP servers" },
  { key: "memory", label: "Memory", href: "/agents/memory", icon: Brain, hint: "MEMORY.md and topic files" },
  { key: "settings", label: "Settings", href: "/agents/settings", icon: SettingsIcon, hint: "Model, approval mode, defaults" },
];

/** The Agents section's own navigation: one labeled tab per surface, shown at
 * the top of every /agents page so editing agents, skills, connections,
 * memory and settings is one obvious click away from the chat. */
export function AgentsSubnav({ active }: { active: AgentsSubnavKey }) {
  return (
    <nav aria-label="Agents section" data-testid="agents-subnav" className="mb-4 flex flex-wrap items-center gap-1 border-b border-border">
      {AGENTS_SUBNAV.map(({ key, label, href, icon: Icon, hint }) => (
        <a
          key={key}
          href={href}
          title={hint}
          aria-current={active === key ? "page" : undefined}
          className={`-mb-px inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm font-medium whitespace-nowrap transition-colors ${
            active === key ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground hover:border-border"
          }`}
        >
          <Icon className="h-4 w-4" /> {label}
        </a>
      ))}
    </nav>
  );
}
