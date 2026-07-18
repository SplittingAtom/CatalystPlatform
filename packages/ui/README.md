# @catalyst/ui

Shared component library for the Catalyst product family — the
identity-carrying primitives both `ui` (Data Lake app) and the future
`apps/workspaces` compose their pages from. Styled entirely with the semantic
Tailwind utilities emitted by `@catalyst/tokens` (`bg-background`,
`text-muted-foreground`, `bg-status-success`, …), so every consumer wears the
Catalyst look in all three themes automatically.

Spec: Hadron WS "Design System — Tokens & Theming Across the Catalyst Family"
(Layer 2).

## Components

| Export | Purpose |
|--------|---------|
| `AppShell` | Full-viewport page shell: skip link, optional `banner`, `header` bar, `<main>`, and a `footer` slot for in-flow bottom panels. Class-for-class identical to the legacy Data Lake shell. |
| `TopNav` | Horizontal nav row (brand, links with active state, right slot). |
| `PageHeader` | Title + description + right-aligned actions. |
| `EmptyState` | Icon/title/description/action empty placeholder. |
| `StatusDot` | Semantic status indicator (`success/warning/error/info/neutral`, optional pulse) using the `status.*` tokens. |
| `Tile` | Metric tile chrome for dashboards and landing-page cluster tiles. |
| `DataTable` | Lightweight typed table (columns/rows/rowKey, optional row click and empty slot). |
| `cn` | clsx + tailwind-merge class combiner. |

## Consumption

This is a **source package** — no build step. Consumers must:

1. Depend on `"@catalyst/ui": "*"` (npm workspaces link it).
2. Add `transpilePackages: ["@catalyst/ui"]` in `next.config.ts`.
3. Let Tailwind scan it: `@source "../../../packages/ui/src";` in the app
   stylesheet (v4 CSS-first config).

## Development

```bash
npm test --workspace @catalyst/ui        # vitest (renderToStaticMarkup, no jsdom)
npm run typecheck --workspace @catalyst/ui
```

Keep components presentational and dependency-light (no icon library, no
Radix here — apps own their interactive/shadcn components; this package owns
the shared identity).
