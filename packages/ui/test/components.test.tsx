import { describe, expect, test } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import {
  AppShell,
  DataTable,
  EmptyState,
  PageHeader,
  StatusDot,
  Tile,
  TopNav,
  cn,
} from "../src/index";

const html = (node: React.ReactElement) => renderToStaticMarkup(node);

describe("cn", () => {
  test("merges tailwind classes with later-wins semantics", () => {
    expect(cn("p-2", "p-4")).toBe("p-4");
    expect(cn("text-foreground", undefined, "bg-card")).toBe("text-foreground bg-card");
  });
});

describe("AppShell", () => {
  test("reproduces the legacy shell structure exactly (ac-2 no-visual-regression)", () => {
    const out = html(
      <AppShell header={<span>the-header</span>}>
        <span>the-content</span>
      </AppShell>
    );
    // container carries the legacy page-shell classes
    expect(out).toContain('class="h-screen flex flex-col bg-background"');
    // skip link for a11y, identical to the legacy one
    expect(out).toContain('href="#main-content"');
    expect(out).toContain("Skip to main content");
    // header block
    expect(out).toContain('<header class="border-b flex-shrink-0"');
    expect(out).toContain("the-header");
    // main block with focus target
    expect(out).toMatch(/<main[^>]*id="main-content"[^>]*tabindex="-1"/i);
    expect(out).toContain('class="px-4 py-4 flex-1 overflow-hidden"');
    expect(out).toContain("the-content");
  });

  test("renders footer slot inside the shell after main (terminal panels, dialogs)", () => {
    const out = html(
      <AppShell header={<b>h</b>} footer={<div>slide-up-panel</div>}>
        c
      </AppShell>
    );
    expect(out.indexOf("</main>")).toBeLessThan(out.indexOf("slide-up-panel"));
    // footer content is inside the shell container, not after it
    expect(out.indexOf("slide-up-panel")).toBeLessThan(out.lastIndexOf("</div>"));
  });

  test("renders banner slot above the header and merges class overrides", () => {
    const out = html(
      <AppShell banner={<div>warn-banner</div>} header={<b>h</b>} mainClassName="overflow-auto">
        c
      </AppShell>
    );
    expect(out.indexOf("warn-banner")).toBeLessThan(out.indexOf("<header"));
    // tailwind-merge: overflow-auto replaces overflow-hidden
    expect(out).toContain('class="px-4 py-4 flex-1 overflow-auto"');
  });
});

describe("TopNav", () => {
  test("renders brand, items with active state, and right slot", () => {
    const out = html(
      <TopNav
        brand={<span>Catalyst</span>}
        items={[
          { label: "Workspaces", href: "/", active: true },
          { label: "Containers", href: "/containers" },
        ]}
        right={<span>user-menu</span>}
      />
    );
    expect(out).toContain("Catalyst");
    expect(out).toContain('href="/containers"');
    expect(out).toContain("user-menu");
    // active item gets the emphasized classes; inactive gets muted text
    expect(out).toMatch(/bg-secondary[^"]*"[^>]*>[^<]*Workspaces|Workspaces[^<]*</);
    expect(out).toContain("text-muted-foreground");
    expect(out).toContain("<nav");
  });
});

describe("PageHeader", () => {
  test("renders title, description and actions", () => {
    const out = html(
      <PageHeader title="Storage" description="Persistent volumes" actions={<button>New</button>} />
    );
    expect(out).toMatch(/<h1[^>]*>Storage<\/h1>/);
    expect(out).toContain("Persistent volumes");
    expect(out).toContain("<button>New</button>");
    expect(out).toContain("text-muted-foreground");
  });
});

describe("EmptyState", () => {
  test("renders icon, title, description and action", () => {
    const out = html(
      <EmptyState
        icon={<svg data-testid="icon" />}
        title="No projects"
        description="Create your first project"
        action={<button>Create</button>}
      />
    );
    expect(out).toContain("No projects");
    expect(out).toContain("Create your first project");
    expect(out).toContain("<button>Create</button>");
    expect(out).toContain("data-testid=\"icon\"");
  });
});

describe("StatusDot", () => {
  test("maps status to semantic status token classes", () => {
    expect(html(<StatusDot status="success" />)).toContain("bg-status-success");
    expect(html(<StatusDot status="warning" />)).toContain("bg-status-warning");
    expect(html(<StatusDot status="error" />)).toContain("bg-status-error");
    expect(html(<StatusDot status="info" />)).toContain("bg-status-info");
    expect(html(<StatusDot status="neutral" />)).toContain("bg-muted-foreground");
  });

  test("supports pulse and exposes an accessible label", () => {
    const out = html(<StatusDot status="success" pulse label="connected" />);
    expect(out).toContain("animate-pulse");
    expect(out).toContain('aria-label="connected"');
  });
});

describe("Tile", () => {
  test("renders card chrome with title, value, icon and footer", () => {
    const out = html(
      <Tile title="CPU" value="42%" icon={<svg data-testid="cpu" />} footer="4 nodes" />
    );
    expect(out).toContain("bg-card");
    expect(out).toContain("CPU");
    expect(out).toContain("42%");
    expect(out).toContain("4 nodes");
    expect(out).toContain('data-testid="cpu"');
  });
});

describe("DataTable", () => {
  const columns = [
    { key: "name", header: "Name" },
    { key: "size", header: "Size", cell: (row: { name: string; size: number }) => `${row.size} GB` },
  ];

  test("renders headers and rows", () => {
    const out = html(
      <DataTable
        columns={columns}
        rows={[
          { name: "pv-1", size: 10 },
          { name: "pv-2", size: 20 },
        ]}
        rowKey={(row) => row.name}
      />
    );
    expect(out).toContain("Name");
    expect(out).toContain("pv-1");
    expect(out).toContain("20 GB");
    expect(out).toContain("<table");
  });

  test("renders the empty slot when there are no rows", () => {
    const out = html(
      <DataTable columns={columns} rows={[]} rowKey={(row: { name: string }) => row.name} empty={<i>nothing here</i>} />
    );
    expect(out).toContain("nothing here");
  });
});

describe("CodeEditor", () => {
  test("resolveEditorTheme maps catalyst theme classes to CM scheme", async () => {
    const { resolveEditorTheme } = await import("../src/index");
    expect(resolveEditorTheme(["light"])).toBe("light");
    expect(resolveEditorTheme(["dark"])).toBe("dark");
    expect(resolveEditorTheme(["tokyo-night"])).toBe("dark");
    // no theme class -> app default (dark)
    expect(resolveEditorTheme([])).toBe("dark");
    // unrelated classes ignored
    expect(resolveEditorTheme(["antialiased", "light"])).toBe("light");
  });

  test("SSR renders the bordered mono wrapper (editor mounts client-side)", async () => {
    const { CodeEditor } = await import("../src/index");
    const out = html(
      <CodeEditor value="FROM python:3.12-slim" language="dockerfile" aria-label="Dockerfile" />
    );
    expect(out).toContain("font-mono");
    expect(out).toContain('aria-label="Dockerfile"');
    expect(out).toContain("rounded-md");
  });
});
