"use client";

import { BookOpen, Boxes, BrainCircuit, Container, Database, FolderGit2, HardDrive, Package, Zap } from "lucide-react";
import { AppShell, ThemeToggle } from "@catalyst/ui";
import { CatalystLogo } from "@/components/catalyst-logo";
import { UserMenu } from "@/components/user-menu";

export type NavKey = "workspaces" | "runtimes" | "containers" | "packages" | "models" | "storage" | "event-hub" | "docs";

const NAV_ITEMS: Array<{ key: NavKey; label: string; href: string; icon: typeof Boxes }> = [
  { key: "workspaces", label: "Workspaces", href: "/", icon: FolderGit2 },
  { key: "runtimes", label: "Runtimes", href: "/runtimes", icon: Boxes },
  { key: "containers", label: "Containers", href: "/containers", icon: Container },
  { key: "packages", label: "Packages", href: "/packages", icon: Package },
  { key: "models", label: "Models", href: "/models", icon: BrainCircuit },
  { key: "storage", label: "Storage", href: "/storage", icon: HardDrive },
  { key: "event-hub", label: "Event Hub", href: "/event-hub", icon: Zap },
  { key: "docs", label: "Docs", href: "/docs", icon: BookOpen },
];

/** Top navigation styled to match the Catalyst Data Lake UI: logo + title
 * on the left, underline tabs with active glow, and a right-side cluster of
 * muted pill buttons + the Catalyst user badge + theme toggle. */
export function AppNav({ active, children, wide = false }:
  { active?: NavKey; children: React.ReactNode; wide?: boolean }) {
  const header = (
    <div className="px-4 py-2 flex items-center justify-between gap-4 overflow-x-auto">
      {/* left: brand + tabs (Catalyst pattern) */}
      <div className="flex items-center gap-4 min-w-0">
        <a href="/" className="flex items-center gap-2 hover:opacity-80 transition-opacity px-2 py-1 rounded-md hover:bg-muted">
          <CatalystLogo className="h-6 w-6 text-primary" />
          <h1 className="text-xl font-semibold whitespace-nowrap">
            Catalyst <span className="text-muted-foreground font-normal">Foundry</span>
          </h1>
        </a>
        <nav className="text-muted-foreground inline-flex h-10 w-fit items-center justify-center gap-1 border-b border-border">
          {NAV_ITEMS.map(({ key, label, href, icon: Icon }) => (
            <a
              key={key}
              href={href}
              aria-current={active === key ? "page" : undefined}
              className={`inline-flex h-full items-center justify-center gap-1.5 border-b-2 px-3 py-2 text-sm font-medium tracking-wide whitespace-nowrap transition-all duration-200 hover:text-foreground ${
                active === key
                  ? "text-primary border-primary shadow-[0_2px_8px_var(--glow-color)]"
                  : "border-transparent"
              }`}
            >
              <Icon className="h-4 w-4" />
              <span className="hidden lg:inline">{label}</span>
            </a>
          ))}
        </nav>
      </div>

      {/* right: pill cluster (Catalyst pattern) */}
      <div className="flex items-center gap-2 shrink-0">
        <a
          href="https://catalyst.atom.splittingatom.io"
          className="bg-muted inline-flex h-9 items-center justify-center rounded-lg px-3 gap-2 text-sm hover:bg-muted/80 transition-colors cursor-pointer"
          title="Open the Catalyst Data Lake"
        >
          <Database className="h-4 w-4 text-muted-foreground" />
          <span className="hidden lg:inline text-muted-foreground font-medium">Data Lake</span>
        </a>
        <UserMenu />
        <div className="bg-muted inline-flex h-9 items-center justify-center rounded-lg p-[3px]">
          <ThemeToggle />
        </div>
      </div>
    </div>
  );

  return (
    <AppShell header={header} mainClassName="px-6 py-6 flex-1 overflow-auto">
      <div className={`${wide ? "max-w-none" : "max-w-6xl"} mx-auto space-y-6`}>{children}</div>
    </AppShell>
  );
}
