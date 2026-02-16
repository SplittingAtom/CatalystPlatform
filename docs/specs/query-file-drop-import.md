# Feature Spec: Drag-and-Drop File Import in Query Tool

**Issue**: #111
**Status**: Draft
**Author**: Claude
**Date**: 2026-02-16

---

## Summary

Add a drop zone at the bottom of the Query tool's left sidebar (below the table tree) that accepts CSV, Parquet, and Arrow IPC files. Dropping a file opens an import dialog where the user selects the target catalog and namespace (always Sandbox tier), previews the schema, and creates a new Iceberg table. After import, the table appears in the tree and a `SELECT *` query is auto-inserted into the editor.

---

## Motivation

Today, importing data into Catalyst requires switching to the Ingestion module, configuring upload settings, and manually specifying the target table. A drag-and-drop zone directly in the Query tool lets users go from file to queryable table in seconds — staying in their exploratory workflow.

---

## UX Design

### Left Sidebar Layout (After Change)

```
┌─────────────────────────────────┐
│  Tables  [SQL | Visual]         │
├─────────────────────────────────┤
│  [Search tables...]             │
│                                 │
│  ▸ baseball                     │
│    ▸ mlb                        │
│    ▸ mlb_raw                    │
│  ▸ analytics                    │
│                                 │
│           (scroll area)         │
│                                 │
├─────────────────────────────────┤  ← border-t separator
│  ┌─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─┐  │
│  │  ↑  Drop CSV, Parquet,   │  │  ← dashed border, muted colors
│  │     or Arrow files here   │  │     h-20, flex-shrink-0
│  └─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─┘  │
└─────────────────────────────────┘
```

### Drop Zone States

| State | Visual |
|-------|--------|
| **Idle** | Dashed border (`border-dashed border-muted-foreground/30`), Upload icon + "Drop CSV, Parquet, or Arrow files" text in `text-muted-foreground text-xs` |
| **Drag hover** | `border-primary bg-primary/10`, Upload icon animates (bounce), text changes to "Drop to import" in `text-primary` |
| **Invalid file** | `border-destructive bg-destructive/10`, X icon, "Unsupported file type" |

### Drop Zone Behavior

1. Uses HTML5 Drag and Drop API (`onDragEnter`, `onDragOver`, `onDragLeave`, `onDrop`)
2. Validates file extension on drop: `.csv`, `.tsv`, `.parquet`, `.arrow`, `.feather`
3. Single file per drop (first file used if multiple dropped)
4. On valid drop, opens the **Import Dialog**
5. Also includes a hidden `<input type="file">` — clicking the drop zone opens a file picker as fallback

### Import Dialog

A modal dialog (`DialogContent className="sm:max-w-[640px]"`) with:

```
┌────────────────────────────────────────────────────────────────┐
│  Import File                                              [X]  │
│  Create an Iceberg table from your file                        │
├────────────────────────────────────────────────────────────────┤
│                                                                │
│  File: customers.csv (2.4 MB)                    [Sandbox]     │
│                                                                │
│  ── Schema Preview ──────────────────────────────────────────  │
│  │ customer_id (long) │ name (string) │ email (string) │ ...  │
│                                                                │
│  ── Data Preview (first 10 rows) ────────────────────────────  │
│  │ 1001  │ Jane Doe  │ jane@ex.com │ ...                      │
│  │ 1002  │ Bob Smith │ bob@ex.com  │ ...                      │
│  │ ...   │ ...       │ ...         │                          │
│                                                                │
│  ── Target ──────────────────────────────────────────────────  │
│  Catalog     [analytics          ▼]                            │
│  Namespace   [sandbox            ▼]  [+ New]                   │
│  Table Name  [customers__________]                             │
│                                                                │
│  ── CSV Options ─────────────────────────── (CSV only)         │
│  Delimiter   [, (comma)   ▼]                                   │
│  Has Header  [✓]                                               │
│                                                                │
│                              [Cancel]  [Import & Query]        │
└────────────────────────────────────────────────────────────────┘
```

### Dialog Sections

#### 1. File Info Bar
- File name, size (formatted), Sandbox tier badge (purple `Badge variant="secondary"`)
- If file is > 100MB, show a warning badge: "Large file — import may take a moment"

#### 2. Schema Preview
- Row of `Badge variant="secondary"` chips showing `column_name (type)`
- Scrollable horizontally if many columns
- Fetched via `POST /ingest/preview` (existing endpoint)

#### 3. Data Preview
- Compact table showing first 10 rows from the preview response
- Horizontally scrollable, monospace font, max-h-48 with overflow

#### 4. Target Configuration

| Field | Control | Behavior |
|-------|---------|----------|
| **Catalog** | `<Select>` dropdown | Lists all catalogs from `getCatalogTree()`. Defaults to the first catalog. |
| **Namespace** | `<Select>` dropdown + "New" button | Lists namespaces in the selected catalog that have `quality === "sandbox"`. If none exist, the "New" flow auto-activates. |
| **New Namespace** | `<Input>` (shown when "+ New" clicked) | Name input with validation (`/^[a-z][a-z0-9_]*$/`). Created with `quality: "sandbox"` via `createNamespace()`. Suffix `_sandbox` is auto-suggested if the name doesn't already contain "sandbox". |
| **Table Name** | `<Input>` | Auto-derived from filename (e.g., `customers.csv` → `customers`). Lowercase, underscores only. User-editable. Validated with same pattern. |

#### 5. CSV Options (shown only for `.csv`/`.tsv` files)

| Option | Control | Default |
|--------|---------|---------|
| Delimiter | `<Select>`: `,` (comma), `\t` (tab), `\|` (pipe), `;` (semicolon) | Auto-detected from extension (`.tsv` → tab, else comma) |
| Has Header Row | `<Switch>` | `true` |

#### 6. Actions

| Button | Behavior |
|--------|----------|
| **Cancel** | Closes dialog, discards file |
| **Import & Query** | Uploads file via bulk ingest API, creates table, inserts `SELECT * FROM catalog.namespace.table LIMIT 1000` into the editor, refreshes the table tree, shows success toast |

### Post-Import Flow

1. Call `bulkIngest(files, catalog, namespace, "sandbox")` (existing API)
2. On success:
   - Close dialog
   - Refresh table tree (`loadCatalog()` already exposed)
   - Insert `SELECT * FROM catalog.namespace.table LIMIT 1000` into the active SQL editor tab
   - Show success toast: "Imported {row_count} rows into {catalog}.{namespace}.{table}"
3. On error:
   - Show error in an `Alert variant="destructive"` inside the dialog
   - Do not close dialog — user can fix and retry

---

## Component Architecture

### New Files

```
ui/src/components/query/
├── file-drop-zone.tsx              # NEW: drop zone + drag state
└── file-import-dialog.tsx          # NEW: import configuration dialog
```

### Modified Files

```
ui/src/components/query/
├── table-tree/table-tree.tsx       # MODIFIED: add FileDropZone below ScrollArea
└── query-tab.tsx                   # MODIFIED: wire import callback to insert SQL + refresh tree
```

### Component Hierarchy

```
TableTree (table-tree.tsx)
├── CardHeader (existing)
├── CardContent
│   ├── Search input (existing)
│   ├── ScrollArea — catalog tree (existing)
│   └── FileDropZone                          ← NEW
│       ├── drop target div (idle/hover/invalid states)
│       └── hidden <input type="file">
│
└── FileImportDialog                          ← NEW (rendered as portal)
    ├── DialogHeader (file info + tier badge)
    ├── Schema preview (Badge chips)
    ├── Data preview table
    ├── Target config (catalog/namespace/table inputs)
    ├── CSV options (conditional)
    └── Action buttons (Cancel / Import & Query)
```

### FileDropZone Props

```typescript
interface FileDropZoneProps {
  onFileSelected: (file: File) => void;
}
```

Simple presentational component. Manages drag visual states internally. Calls `onFileSelected` with the validated `File` object.

### FileImportDialog Props

```typescript
interface FileImportDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  file: File | null;
  onImportComplete: (tableIdentifier: string, rowCount: number) => void;
}
```

Stateful dialog. Fetches preview on mount (when `file` changes). Manages catalog/namespace/table selection. Calls `onImportComplete` after successful upload.

---

## Data Flow

```
1. User drags file onto FileDropZone
   └── validates extension → calls onFileSelected(file)

2. TableTree opens FileImportDialog with the file
   └── dialog mounts, calls POST /ingest/preview
       └── returns: { schema, data, row_count, file_type }

3. User configures target (catalog, namespace, table name)
   └── namespace dropdown filtered to sandbox-tier namespaces
   └── can create new sandbox namespace via POST /namespaces

4. User clicks "Import & Query"
   └── POST /ingest/bulk (files=[file], domain=catalog, database=namespace, quality="sandbox")
       └── backend: resolves sandbox-tier bucket, creates Iceberg table, writes data

5. On success:
   ├── onImportComplete(tableIdentifier, rowCount) called
   │   ├── TableTree.loadCatalog() refreshes the tree
   │   ├── SQL editor receives: SELECT * FROM {tableIdentifier} LIMIT 1000
   │   └── Toast notification shown
   └── dialog closes
```

### API Endpoints Used (All Existing)

| Endpoint | Purpose |
|----------|---------|
| `POST /ingest/preview` | Schema detection + data preview |
| `GET /namespaces` (via `getCatalogTree`) | List catalogs and namespaces for dropdowns |
| `POST /namespaces` (via `createNamespace`) | Create new sandbox namespace |
| `POST /ingest/bulk` (via `bulkIngest`) | Upload file and create Iceberg table |

No new backend endpoints required. The existing `bulkIngest` endpoint already accepts `quality="sandbox"` and routes to the appropriate storage bucket.

---

## Supported File Types

| Format | Extensions | Preview Method | Notes |
|--------|-----------|----------------|-------|
| CSV | `.csv`, `.tsv` | `POST /ingest/preview` with `file_type=csv` | Delimiter auto-detected, configurable |
| Parquet | `.parquet` | `POST /ingest/preview` with `file_type=parquet` | Schema from file metadata |
| Arrow IPC | `.arrow`, `.feather` | `POST /ingest/preview` with `file_type=arrow` | Direct schema mapping |

### File Validation

```typescript
const ACCEPTED_EXTENSIONS = new Set(["csv", "tsv", "parquet", "arrow", "feather"]);

function getFileExtension(file: File): string | null {
  const parts = file.name.split(".");
  return parts.length > 1 ? parts.pop()!.toLowerCase() : null;
}

function isAcceptedFile(file: File): boolean {
  const ext = getFileExtension(file);
  return ext !== null && ACCEPTED_EXTENSIONS.has(ext);
}
```

### File Type to API Mapping

```typescript
function getFileType(ext: string): string {
  if (ext === "csv" || ext === "tsv") return "csv";
  if (ext === "parquet") return "parquet";
  if (ext === "arrow" || ext === "feather") return "arrow";
  throw new Error(`Unsupported extension: ${ext}`);
}
```

---

## State Management

### TableTree Internal State (New)

```typescript
// Inside TableTree component
const [importFile, setImportFile] = useState<File | null>(null);
const [importDialogOpen, setImportDialogOpen] = useState(false);

function handleFileSelected(file: File) {
  setImportFile(file);
  setImportDialogOpen(true);
}

function handleImportComplete(tableIdentifier: string, rowCount: number) {
  setImportDialogOpen(false);
  setImportFile(null);
  loadCatalog(); // refresh tree
  onImportComplete?.(tableIdentifier, rowCount); // bubble up to QueryTab
}
```

### TableTreeProps Addition

```typescript
interface TableTreeProps {
  // ... existing props ...
  onImportComplete?: (tableIdentifier: string, rowCount: number) => void;
}
```

### QueryTab Wiring

In `query-tab.tsx`, the `onImportComplete` callback:
1. Inserts SQL into the active tab's editor via `SqlEditorHandle.insertSql()`
2. Shows a success toast via `sonner`

---

## Sandbox Tier Enforcement

The import dialog **always** creates tables in sandbox-tier namespaces:

1. **Namespace dropdown** is filtered to show only namespaces with `quality === "sandbox"`
2. **New namespace creation** always passes `quality: "sandbox"` to `createNamespace()`
3. **Tier badge** displayed prominently in the dialog header (non-interactive, informational)
4. **Bulk ingest call** always passes `quality: "sandbox"` to `bulkIngest()`

This ensures imported files never land in production tiers (bronze/silver/gold).

---

## Error Handling

| Scenario | Handling |
|----------|----------|
| Unsupported file type | Drop zone shows red state briefly, no dialog opens |
| Preview API fails | Dialog shows Alert with error message, user can retry or cancel |
| No sandbox bucket configured | Dialog shows: "No storage bucket configured for Sandbox tier. Contact an admin to configure one via Storage settings." with a link to `/configurations` |
| Namespace creation fails | Inline error below namespace input |
| Table name conflicts | Backend returns error, shown in dialog Alert. User can change the name. |
| Upload fails (network) | Dialog Alert with "Upload failed. Check your connection and try again." |
| File too large (> 500MB) | Reject at drop time, show toast: "File exceeds 500MB limit" |

---

## Scope

### In Scope (This Implementation)

- Drop zone at the bottom of the left sidebar
- Single file per import (CSV, Parquet, Arrow)
- Import dialog with schema/data preview
- Target selection (catalog + sandbox namespace + table name)
- CSV delimiter and header options
- New namespace creation (sandbox only)
- Post-import: refresh tree + insert SELECT query
- Click-to-browse fallback (hidden file input)
- File size validation (max 500MB)

### Out of Scope (Future Enhancements)

- JSON / NDJSON import (needs backend `arrow` file_type support)
- Excel import (needs backend support)
- Multi-file batch import in query tool
- Drop on a specific namespace to pre-select target
- Drop on an existing table for append mode
- Schema editing in preview (changing column names/types)
- Partition configuration (sandbox tables don't typically need partitioning)
- Drag overlay on the entire query tool area
- Streaming upload for very large files (> 500MB)

---

## Files Changed

| File | Change |
|------|--------|
| `ui/src/components/query/file-drop-zone.tsx` | **New** — drop zone component with drag states |
| `ui/src/components/query/file-import-dialog.tsx` | **New** — import configuration dialog |
| `ui/src/components/query/table-tree/table-tree.tsx` | Add `FileDropZone` below `ScrollArea`, add `FileImportDialog`, add `onImportComplete` prop |
| `ui/src/components/query/table-tree/types.ts` | Add `onImportComplete` to `TableTreeProps` |
| `ui/src/components/query/query-tab.tsx` | Wire `onImportComplete` to insert SQL and show toast |

No backend changes required. All API endpoints already exist and support sandbox tier.

---

## Test Plan

- [ ] Drop zone appears at bottom of the table tree sidebar
- [ ] Drop zone shows hover state when dragging a file over it
- [ ] Drop zone rejects unsupported file types (e.g., `.xlsx`, `.pdf`)
- [ ] Clicking the drop zone opens a file picker
- [ ] CSV file: preview shows correct schema and first 10 rows
- [ ] Parquet file: preview shows correct schema and sample data
- [ ] Arrow IPC file: preview shows correct schema and sample data
- [ ] TSV file auto-selects tab delimiter
- [ ] Catalog dropdown lists all available catalogs
- [ ] Namespace dropdown shows only sandbox-tier namespaces
- [ ] New namespace creation works with sandbox quality
- [ ] Table name auto-derived from filename (lowercase, underscores)
- [ ] Table name validation rejects invalid characters
- [ ] "Import & Query" creates the table successfully
- [ ] Table appears in the tree immediately after import
- [ ] SQL editor receives `SELECT * FROM ...` after import
- [ ] Success toast shows row count and table identifier
- [ ] Error states display correctly in the dialog
- [ ] Files > 500MB are rejected with a message
- [ ] Dialog can be cancelled without side effects
- [ ] Works with both light and dark themes
