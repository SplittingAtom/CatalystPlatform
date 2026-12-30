"use client";

import { useEffect } from "react";
import { BookOpen, Boxes, Database, FolderGit2, LayoutGrid, Rocket, Zap } from "lucide-react";
import { AppShell, ThemeToggle } from "@catalyst/ui";
import { CatalystLogo } from "@/components/catalyst-logo";
import { UserMenu } from "@/components/user-menu";
import { establishSession } from "@/lib/session";

export type NavKey = "workspaces" | "apps" | "deployments" | "runtimes" | "containers" | "packages" | "models" | "storage" | "git" | "event-hub" | "docs";

// Runtimes / Containers / Packages / Models / Storage are platform-wide admin
// surfaces, not per-workspace — they live under Foundry Settings (the user-menu
// item + /settings hub) rather than the top bar, which stays focused on the
// day-to-day surfaces.
const NAV_ITEMS: Array<{ key: NavKey; label: string; href: string; icon: typeof Boxes }> = [
  { key: "workspaces", label: "Workspaces", href: "/", icon: FolderGit2 },
  { key: "apps", label: "Apps", href: "/apps", icon: LayoutGrid },
  { key: "deployments", label: "Deployments", href: "/deployments", icon: Rocket },
  { key: "event-hub", label: "Event Hub", href: "/event-hub", icon: Zap },
  { key: "docs", label: "Docs", href: "/docs", icon: BookOpen },
];

/** Top navigation styled to match the Catalyst Data Lake UI: logo + title
 * on the left, underline tabs with active glow, and a right-side cluster of
 * muted pill buttons + the Catalyst user badge + theme toggle.
 *
 * Layout modes:
 *  - default: content centered at `max-w-6xl` (settings, docs, admin pages).
 *  - `wide`: content fills the width (uncapped), single column.
 *  - `sidebar`: full-width 2-column — a narrow sticky left rail (info,
 *    navigation, observability) beside a growing main column. This is the
 *    Foundry landing/workspace/project layout. */
export function AppNav({ active, children, sidebar, wide = false }:
  { active?: NavKey; children: React.ReactNode; sidebar?: React.ReactNode; wide?: boolean }) {
  // Every Foundry entry point arms the BFF refresh session while the shared
  // 1-hour datalake token is still valid (idempotent per page load).
  useEffect(() => {
    void establishSession();
  }, []);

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

  if (sidebar) {
    return (
      <AppShell header={header} mainClassName="px-6 py-6 flex-1 overflow-auto">
        <div className="w-full flex flex-col gap-6 lg:grid lg:grid-cols-[minmax(230px,264px)_minmax(0,1fr)] lg:gap-8 lg:items-start">
          <aside className="lg:sticky lg:top-0 lg:self-start space-y-6">{sidebar}</aside>
          <div className="min-w-0 space-y-8">{children}</div>
        </div>
      </AppShell>
    );
  }

  return (
    <AppShell header={header} mainClassName="px-6 py-6 flex-1 overflow-auto">
      <div className={`${wide ? "max-w-none" : "max-w-6xl"} mx-auto space-y-6`}>{children}</div>
    </AppShell>
  );
}
