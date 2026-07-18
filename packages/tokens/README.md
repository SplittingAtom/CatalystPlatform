# @catalyst/tokens

Design tokens for the Catalyst product family (Data Lake + Workspaces), built
with a [Style Dictionary](https://styledictionary.com) pipeline. One source of
truth — `tokens/` — emits themed outputs for every consumer, so web apps and
in-container third-party editors all wear the Catalyst look.

Spec: Hadron WS "Design System — Tokens & Theming Across the Catalyst Family".

## Source layout

```
tokens/
├── base.json              # theme-independent: fonts, type scale, spacing, radii, durations
└── themes/
    ├── dark.json          # canonical theme (dark-first, "Rehoboam")
    ├── light.json
    └── tokyo-night.json
```

Tokens use the W3C Design Tokens (DTCG) format (`$value`/`$type`) with
**semantic role names only** (`color.primary`, `status.error`, `syntax.keyword`
— never raw scale names like `blue-500`). Each theme file is complete; dark is
the canonical set of values.

Provenance: extracted verbatim from the Catalyst UI (`ui/src/app/globals.css`,
`terminal-themes.ts`, `echarts/themes.ts`, `tokyo-night-theme.ts`). The
`status.*` group is new (additive). The dark/light `syntax.*` palettes are
derived from the terminal ANSI palettes (the app previously had no dark/light
code-editor theme); tokyo-night syntax is extracted verbatim.

## Build

```bash
npm install
npm run build   # tokens/ -> dist/ + sync into ui/src/styles/
npm test        # build + regression tests (node --test)
```

## Outputs (`dist/`)

| Path | Consumer |
|------|----------|
| `jupyterlab/catalyst-<theme>.css` | JupyterLab (default editor — built first). `--jp-*` variable overrides; install as `~/.jupyter/custom/custom.css` (JupyterLab ≥ 4.2) or import from a theme extension. |
| `web/index.css` | Web apps: Tailwind v4 preset (`@theme` block) + `:root`/`.dark`/`.tokyo-night` variables, one importable file. |
| `web/tailwind.css`, `web/variables.css` | The same two pieces separately. |
| `vscode/catalyst-<theme>-color-theme.json` | VS Code / code-server color theme. |
| `xterm/catalyst-<theme>.json`, `xterm/index.js` | xterm.js `ITheme` palettes. |
| `echarts/catalyst-<theme>.json` | ECharts theme (`echarts.registerTheme`). |
| `codemirror/catalyst-<theme>.json` | CodeMirror 6 editor + syntax palette (apps build the `Extension`; no CM dependency here). |
| `tokens/catalyst-<theme>.json` | Flat resolved token map (path → value) for other tooling. |

`dist/` is committed so consumers (Docker image builds, services/compute)
don't need to run the pipeline.

## How the UI consumes it (interim wiring)

`ui/src/app/globals.css` imports `ui/src/styles/catalyst-tokens.css`, a
committed copy of `dist/web/index.css` written by `npm run build`. This is
deliberate: the UI Docker image builds with context `ui/` (see `k8s/Makefile`),
so it cannot reach `packages/` yet. When the monorepo restructure lands
(`apps/web` + npm workspaces, per the Repo & Project Organization ADR), the
sync step is replaced by a real `@catalyst/tokens` dependency (`exports` are
already declared in package.json). The test suite fails if the synced copy
drifts from `dist/`.

## Changing a token

1. Edit `tokens/base.json` or `tokens/themes/<theme>.json`.
2. `npm test` — rebuilds and runs the regression suite.
3. Commit source, `dist/`, and the synced `ui/src/styles/catalyst-tokens.css`
   together.

Note: `test/fixtures/legacy-globals.css` is the frozen pre-extraction snapshot
of the app's stylesheet used to prove the extraction was lossless. When a token
value is intentionally changed later, update the fixture expectation
accordingly (values will then legitimately diverge from the legacy snapshot —
at that point the fixture pin can be relaxed to structural checks).
