# Catalyst Frontend Codemap

**Generated:** 2026-02-15
**Source:** Automated codebase scan

---

## Pages & Routes

| Route | File | Purpose |
|-------|------|---------|
| `/` | `page.tsx` | Main dashboard — tabbed workloads (Ingestion, Wrangling, Query, Insights, Catalog, Logs, Scheduler) |
| `/login` | `login/page.tsx` | Supabase authentication |
| `/configurations` | `configurations/page.tsx` | System config, feature flags, audit log |
| `/user-management` | `user-management/page.tsx` | GBAC admin: users, roles, groups, service accounts |
| `/gists` | `gists/page.tsx` | Full-page gists browser |
| `/insights/[id]` | `insights/[id]/page.tsx` | Individual BI dashboard view |
| `/domains` | `domains/page.tsx` | Domain model list |
| `/domains/[id]` | `domains/[id]/page.tsx` | Visual domain canvas editor |
| `/settings` | `settings/page.tsx` | Personal preferences |
| `/settings/data-policies` | `settings/data-policies/page.tsx` | Data masking/policy management |
| `/share/[token]` | `share/[token]/page.tsx` | Shared content viewer |
| `/infrastructure` | `infrastructure/page.tsx` | Docker container/stack health |

## Components by Feature Domain

### Global Shell
`app-menu.tsx`, `catalyst-logo.tsx`, `theme-provider.tsx`, `theme-toggle.tsx`, `error-boundary.tsx`, `keyboard-shortcuts-dialog.tsx`

### Auth (`auth/`)
`auth-provider.tsx` (AuthContext + `useAuth()`), `permission-gate.tsx` (GBAC conditional rendering)

### Catalog (`catalog/`)
`catalog-panel.tsx`, `catalog-tab.tsx`, `namespace-panel.tsx`, `table-panel.tsx`, `view-panel.tsx`, `data-preview-tab.tsx`, `catalog-backup-dialog.tsx`

### Query (`query/`)
`query-tab.tsx`, `sql-editor.tsx` (CodeMirror 6, Python/Rust toggle), `results-panel.tsx`, `table-tree.tsx`, `saved-queries.tsx`, `save-query-dialog.tsx`, `create-table-dialog.tsx`, `create-view-dialog.tsx`, `query-history.tsx`, `query-analytics.tsx`, `explain-dialog.tsx`, `visual-builder/` (DnD SQL builder with join detection)

### Wrangling (`wrangling/`)
`wrangling-tab.tsx`, `visual-pipeline/` — full pipeline builder: `visual-pipeline.tsx`, `pipeline-canvas.tsx`, `operation-palette.tsx` (50+ ops), `properties-panel.tsx`, `preview-panel.tsx`, `pipeline-context.tsx`, 30+ `operation-forms/*.tsx`

### Ingestion (`ingestion/`)
`ingestion-tab.tsx` (Single/Bulk tabs), `bulk-upload.tsx`, `server-source-ingestion.tsx`, `table-selector.tsx`, `schedule-ingestion-dialog.tsx`

### BI / Insights (`bi/`)
`bi-tab.tsx`, `dashboard-list.tsx`, `dashboard-card.tsx`, `create-dashboard-dialog.tsx`, `version-history-dialog.tsx`, `editor/` (DnD editor: canvas, sidebar, chart properties), `charts/` (ECharts wrapper + option builders), `filters/` (select, multi-select, range, date)

### Functions (`functions/`)
`functions-tab.tsx`, `function-playground.tsx`, `function-editor.tsx`, `function-list.tsx`, `function-tester.tsx`, `function-result-dialog.tsx`, `gists-palette.tsx`

### Gists (`gists/`)
`gist-list.tsx`, `gist-card.tsx`, `gist-detail.tsx`, `gist-editor.tsx`, `gist-code-editor.tsx`, `gist-sidebar.tsx`

### Scheduler (`scheduler/`)
`scheduler-tab.tsx`, `job-list.tsx`, `job-card.tsx`, `job-editor.tsx`, `create-job-dialog.tsx`, `cron-builder.tsx`, `execution-history.tsx`

### Reactors (`reactors/`)
`reactors-tab.tsx`, `reactor-list.tsx`, `reactor-health-card.tsx`, `workload-list.tsx`

### Event Hub (`event-hub/`)
`event-hub-provider.tsx` (SSE connection), `notification-bell.tsx`, `notification-dropdown.tsx`, `activity-feed.tsx`, `event-card.tsx`, `event-type-badge.tsx`

### Storage (`storage/`)
`storage-buckets.tsx`, `bucket-form-dialog.tsx`, `storage-breakdown-dialog.tsx`, `tier-badge.tsx`, `s3-file-browser/` (S3 browser dialog, breadcrumbs, file list)

### Domains (`domains/`)
`domain-canvas.tsx` (ReactFlow), `domain-list.tsx`, `table-node.tsx`, `entity-node.tsx`, `relationship-edge.tsx`, `entity-panel.tsx`, `metric-editor.tsx`

### Terminal (`terminal/`)
`terminal-provider.tsx` (Ctrl+` shortcut), `terminal-panel.tsx` (resizable xterm.js), `terminal-button.tsx`, `use-terminal.ts` (WebSocket + ttyd protocol)

### Shared (`shared/`)
`catalog-picker-popover.tsx`, `partition-config-panel.tsx`, `api-hint/api-hint-button.tsx` (curl preview)

### UI (`ui/`)
shadcn/ui component library (button, dialog, table, popover, badge, etc.)

## API Clients (`lib/`)

### Core
`api/client.ts` — `fetchApi()`, `fetchRustApi()`, `setAuthToken()`, `deduplicatedFetch()`

### Feature Clients (`lib/api/`)
| File | Key Functions |
|------|---------------|
| `views.ts` | `listViews`, `createView`, `getView`, `updateView`, `deleteView` |
| `bi.ts` | `listDashboards`, `createDashboard`, `getDashboard`, `duplicateDashboard` |
| `gists.ts` | `listGists`, `listSqlGists`, `createGist`, `starGist` |
| `functions.ts` | `listFunctions`, `createFunction`, `invokeFunction` |
| `scheduler.ts` | `getSchedulerHealth`, `validateCron`, `describeCron` |
| `reactor.ts` | `getReactorHealth`, `listReactors`, `listWorkloads` |
| `collections.ts` | `createCollection`, `getCollectionTree` |
| `databases.ts` | `getDatabaseStatus`, `createBackup`, `restoreBackup` |
| `domain-modeling.ts` | `listDomains`, `getDomain`, `createDomain` |
| `infrastructure.ts` | `getInfrastructureStatus`, `listContainers` |
| `event-hub.ts` | `getEventHubHealth`, `getEventHubStreams`, `getEventHubSseUrl` |
| `analytics.ts` | `getCacheStats`, `createShareLink` |
| `query-history.ts` | `listQueryHistory`, `recordQueryExecution` |
| `data-policies.ts` | `listPolicies`, `createPolicy`, `updatePolicy` |

### Utilities
`utils.ts` (`cn()`), `constants.ts`, `error-utils.ts`, `sql-linter.ts`, `sql-split.ts`, `bi-session.ts`, `echarts/` (tree-shaken setup + themes)

## Types (`types/`)

| File | Key Types |
|------|-----------|
| `auth.ts` | `CurrentUser`, `PermissionMatrix`, `Module`, `AuthContextType` |
| `bi.ts` | `Dashboard`, `Chart`, `ChartType`, `FilterConfig`, `DraggedItem` |
| `tables.ts` | `ColumnInfo`, `PartitionSpec`, `SnapshotInfo`, `TimeTravelOptions` |
| `events.ts` | `EventEnvelope`, `EventHubHealth`, `StreamInfo`, `EventItem` |
| `scheduler.ts` | `ScheduledJob`, `JobExecution`, `SchedulerHealth`, `WorkerPool` |
| `storage.ts` | `StorageBucket`, `BrowseBucketResponse`, `BucketObject` |
| `gists.ts` | `Gist`, `GistCreate`, `GistVisibility`, `FOLDER_TAG_PREFIX` |
| `views.ts` | `View`, `ViewCreate`, `ViewVisibility` |
| `functions.ts` | `Function`, `FunctionCreate`, `PlaygroundParameter` |
| `reactor.ts` | `Reactor`, `Workload`, `ReactorHealth` |
| `domain-modeling.ts` | `Domain`, `DomainEntity`, `CanvasState` |
| `config.ts` | `AppConfig`, `FeatureFlag`, `MODULE_METADATA` |
| `api-hint.ts` | `ApiHintRequest`, `ApiServer` |
| `data-policies.ts` | `DataPolicy`, `PolicyListResponse` |

## Hooks (`hooks/`)

| Hook | Purpose |
|------|---------|
| `useCatalogData()` | Fetch and cache full catalog tree |
| `useErrorHandler()` | Standardized error handling with toast |
| `useEventStream(filters)` | SSE connection to Event Hub |
| `useSchedulerActivity(enabled)` | Poll scheduler for active jobs |

## Tech Stack

Next.js 15 (App Router), React 19, shadcn/ui, Tailwind CSS 4, CodeMirror 6, ECharts 6, @dnd-kit/core, @xyflow/react, @xterm/xterm, Supabase SSR, Playwright
