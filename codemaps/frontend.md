# Catalyst Frontend Codemap

**Generated:** 2026-02-15
**Source:** Automated codebase scan

---

## Pages & Routes

| Route | File | Purpose |
|-------|------|---------|
| `/` | `page.tsx` | Main dashboard — tabbed workloads (Ingestion, Query, Catalog, Logs, Scheduler) |
| `/login` | `login/page.tsx` | Supabase authentication |
| `/configurations` | `configurations/page.tsx` | System config, feature flags, audit log |
| `/user-management` | `user-management/page.tsx` | GBAC admin: users, roles, groups, service accounts |
| `/gists` | `gists/page.tsx` | Full-page gists browser |
| `/settings` | `settings/page.tsx` | Personal preferences |
| `/settings/data-policies` | `settings/data-policies/page.tsx` | Data masking/policy management |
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

### Ingestion (`ingestion/`)
`ingestion-tab.tsx` (Single/Bulk tabs), `bulk-upload.tsx`, `server-source-ingestion.tsx`, `table-selector.tsx`, `schedule-ingestion-dialog.tsx`

### Charts (`charts/`)
`chart-renderer.tsx` (ECharts wrapper), `option-builders/` (chart option generators) — used by the Query module's inline chart view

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
| `gists.ts` | `listGists`, `listSqlGists`, `createGist`, `starGist` |
| `scheduler.ts` | `getSchedulerHealth`, `validateCron`, `describeCron` |
| `reactor.ts` | `getReactorHealth`, `listReactors`, `listWorkloads` |
| `databases.ts` | `getDatabaseStatus`, `createBackup`, `restoreBackup` |
| `infrastructure.ts` | `getInfrastructureStatus`, `listContainers` |
| `event-hub.ts` | `getEventHubHealth`, `getEventHubStreams`, `getEventHubSseUrl` |
| `query-history.ts` | `listQueryHistory`, `recordQueryExecution` |
| `data-policies.ts` | `listPolicies`, `createPolicy`, `updatePolicy` |

### Utilities
`utils.ts` (`cn()`), `constants.ts`, `error-utils.ts`, `sql-linter.ts`, `sql-split.ts`, `echarts/` (tree-shaken setup + themes)

## Types (`types/`)

| File | Key Types |
|------|-----------|
| `auth.ts` | `CurrentUser`, `PermissionMatrix`, `Module`, `AuthContextType` |
| `charts.ts` | Chart types for the Query module's inline chart view |
| `tables.ts` | `ColumnInfo`, `PartitionSpec`, `SnapshotInfo`, `TimeTravelOptions` |
| `events.ts` | `EventEnvelope`, `EventHubHealth`, `StreamInfo`, `EventItem` |
| `scheduler.ts` | `ScheduledJob`, `JobExecution`, `SchedulerHealth`, `WorkerPool` |
| `storage.ts` | `StorageBucket`, `BrowseBucketResponse`, `BucketObject` |
| `gists.ts` | `Gist`, `GistCreate`, `GistVisibility`, `FOLDER_TAG_PREFIX` |
| `views.ts` | `View`, `ViewCreate`, `ViewVisibility` |
| `reactor.ts` | `Reactor`, `Workload`, `ReactorHealth` |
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
