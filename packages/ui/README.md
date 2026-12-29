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
| `Card`, `CardHeader`, `CardTitle`, `CardDescription`, `CardAction`, `CardContent`, `CardFooter` | The Catalyst panel surface (shadcn Card, Rehoboam hover-glow). Use for every tile, panel and pane in both apps; Catalyst's `@/components/ui/card` re-exports these. `CARD_HOVER` is the hover class string for custom surfaces. |
| `Dialog`, `AlertDialog` and their parts (`DialogContent`, `AlertDialogContent`, `DialogTitle`, `DialogDescription`, `DialogFooter`, `DialogClose`) | Accessible dialogs on [Base UI](https://base-ui.com): focus trap, Escape, focus return, enter and exit transitions. For small dialogs with a trigger or an open state. |
| `Modal` | The modal for page-level tasks: mount to open, unmount to close. Escape and focus handling, an optional `guard` question before losing unsaved work, and a `side="right"` panel. Needs `ConfirmProvider`. |
| `ConfirmProvider`, `useConfirm`, `usePrompt` | Promise-based, themed replacements for `window.confirm` / `window.prompt`. Mount the provider once at the app root. |
| `DIALOG_OVERLAY`, `DIALOG_SURFACE` | The class strings behind these dialogs (use `Modal` or `Dialog`, not the strings), matching Catalyst's Radix `DialogOverlay` / `DialogContent` (blurred backdrop; card surface with a static glow, no hover). Compose with `cn()`. |
| `Tile` | Metric tile chrome for dashboards and landing-page cluster tiles (Card surface and hover, tighter padding). |
| `DataTable` | Lightweight typed table (columns/rows/rowKey, optional row click and empty slot). |
| `cn` | clsx + tailwind-merge class combiner. |

## Consumption

This is a **source package** — no build step. Consumers must:

1. Depend on `"@catalyst/ui": "*"` (npm workspaces link it).
2. Add `transpilePackages: ["@catalyst/ui"]` in `next.config.ts`.
3. Let Tailwind scan it: `@source "../../../packages/ui/src";` in the app
   stylesheet (v4 CSS-first config).
4. Import the shared base layer **after** `tailwindcss` and the tokens bundle:
   `@import "../../../packages/ui/styles/base.css";`. It sets token borders
   and focus rings (Tailwind v4 otherwise draws `border` in currentColor),
   body type, the `dark`/`tokyo-night` variants, the ambient background,
   `.glow-border`/`.glow-text`/`.glow-hover`, and themed scrollbars. Keep
   app-specific rules in the app's own globals.css.

## Development

```bash
npm test --workspace @catalyst/ui        # vitest (renderToStaticMarkup; jsdom only for dialog behaviour)
npm run typecheck --workspace @catalyst/ui
```

Keep components dependency-light: no icon library and no Radix here. Base UI is
the one primitive library in this package; apps import the wrappers above, not
`@base-ui/react`. The Data Lake app keeps its own Radix/shadcn components.
