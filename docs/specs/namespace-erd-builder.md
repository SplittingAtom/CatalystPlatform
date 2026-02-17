# Namespace ER Diagram Builder

**Issue**: #110
**Module**: Catalog
**Priority**: Low
**Status**: Draft

## Overview

Add an Entity Relationship Diagram (ERD) builder to the Namespace panel in the Catalog tab. The ERD allows users to visually document relationships between tables and views within a namespace, producing a Mermaid-formatted diagram that is persisted as a namespace property in the Iceberg Catalog database.

## User Experience

### 1. Namespace Panel - Preview Canvas

When a namespace is selected in the Catalog tree, the existing Namespace panel gains a new section at the bottom:

```
┌────────────────────────────────────────────────────────────────┐
│  Namespace: mlb                                                │
├────────────────────────────────────────────────────────────────┤
│  [Stats Grid: Tables | Views | Tier | Name]                   │
│                                                                │
│  [Properties]                                                  │
│                                                                │
│  [Tables list]                                                 │
│                                                                │
│  [Views list]                                                  │
│                                                                │
│  [Policies]                                                    │
│                                                                │
│  ── Entity Relationships ──────────────────── [Edit] [Export] ─│
│  ┌──────────────────────────────────────────────────────────┐  │
│  │                                                          │  │
│  │   Rendered Mermaid ERD (read-only preview)               │  │
│  │   Height: 300px, scrollable                              │  │
│  │                                                          │  │
│  └──────────────────────────────────────────────────────────┘  │
│                                                                │
│  Empty state: "No entity relationships defined."               │
│               [Create ER Diagram] button                       │
└────────────────────────────────────────────────────────────────┘
```

- **Preview**: Renders the saved Mermaid ERD as a read-only SVG using the `mermaid` library
- **Edit button**: Opens the full-screen ERD editor (see below)
- **Export button**: Dropdown with "Copy Mermaid", "Download SVG", "Download PNG"
- **Empty state**: Shown when no `er_diagram` property exists on the namespace

### 2. Full-Screen ERD Editor

Clicking **Edit** (or **Create ER Diagram**) opens a full-screen dialog/overlay with the interactive canvas:

```
┌────────────────────────────────────────────────────────────────────────────┐
│  ER Diagram: baseball.mlb                          [Save] [Cancel]  [X]   │
├──────────────┬─────────────────────────────────────────────────────────────┤
│              │                                                             │
│  Tables &    │                    Canvas                                   │
│  Views       │                                                             │
│              │    ┌──────────┐         ┌──────────┐                        │
│  ┬ Tables    │    │ batting  │─────────│ players  │                        │
│  │ batting   │    │──────────│  INNER  │──────────│                        │
│  │ pitching  │    │ player_id│         │ id       │                        │
│  │ fielding  │    │ year     │         │ name     │                        │
│  │ players   │    │ team_id  │──┐      │ ...      │                        │
│  │ teams     │    │ ...      │  │      └──────────┘                        │
│  │           │    └──────────┘  │                                          │
│  ┬ Views     │                  │      ┌──────────┐                        │
│  │ pitchers  │                  └──────│ teams    │                        │
│  │ mvp_stats │                  INNER  │──────────│                        │
│              │                         │ id       │                        │
│              │                         │ name     │                        │
│              │                         │ ...      │                        │
│              │                         └──────────┘                        │
│              │                                                             │
│              │                                          [Zoom] [Fit] [Grid]│
├──────────────┴─────────────────────────────────────────────────────────────┤
│  Mermaid Source (collapsible, read-only live preview of generated code)    │
└────────────────────────────────────────────────────────────────────────────┘
```

## Interactions

### Drag Tables/Views onto Canvas

- The left sidebar lists all tables and views in the namespace (fetched from existing `NamespaceInfo` and `viewCache`)
- Items are `useDraggable` via `@dnd-kit/core`
- The canvas is `useDroppable`
- On drop, the table/view schema is fetched (if not cached) and rendered as a card node
- Tables show the `Table2` icon; Views show the purple `Eye` icon
- Double-clicking a sidebar item also adds it to the canvas

### Auto-Relationship Detection

When a table or view is dropped onto the canvas, the existing `detectAllJoinSuggestions()` algorithm from `query/visual-builder/join-detection.ts` runs against all tables already on the canvas:

- **High-confidence** matches (exact ID columns, FK patterns): Automatically create a relationship edge
- **Medium-confidence** matches: Show a toast notification — "Suggested relationship: batting.team_id → teams.id" with [Add] / [Dismiss] buttons
- **Low-confidence**: Ignored

This reuses the exact same `detectJoinSuggestions()` and `detectAllJoinSuggestions()` functions (extract to a shared location if not already).

### Manual Relationship Creation

- Drag from a field in one table card to a field in another table card (same column-to-column DnD pattern as the Visual Query Builder)
- Each field row is both `useDraggable` and `useDroppable`
- Dropping creates an edge between the two tables labeled with the field mapping
- Default relationship type: `INNER` (matching the Visual Builder default)

### Relationship Type Toggle

Reuse the same interaction pattern as the Visual Query Builder's `join-line.tsx`:

- **Right-click** on a relationship edge label: Cycles through relationship types
- **Left-click** on a relationship edge label: Opens a popover with:
  - Relationship type selector (one-to-one `||--||`, one-to-many `||--o{`, many-to-many `}o--o{`)
  - Cardinality notation displayed in Mermaid ER style
  - Field mapping (left column → right column)
  - Delete relationship button

**Relationship types** (Mermaid ERD notation):

| Type | Mermaid | Display |
|------|---------|---------|
| One-to-One | `\|\|--\|\|` | 1:1 |
| One-to-Many | `\|\|--o{` | 1:N |
| Many-to-One | `}o--\|\|` | N:1 |
| Many-to-Many | `}o--o{` | N:N |

Note: The Visual Builder uses SQL join types (INNER/LEFT/RIGHT/FULL). The ERD uses cardinality notation instead, since the purpose is data modeling rather than query construction.

### Table Card Nodes

Each table/view on the canvas renders as a card showing:

```
┌──────────────────┐
│ [icon] batting   │  ← header with table/view icon + name
│──────────────────│
│ * player_id  str │  ← PK fields marked with *
│   year       int │
│   team_id    str │  ← FK fields (with relationship) highlighted
│   hits       int │
│   at_bats    int │
│   ...            │  ← collapse toggle if > 8 fields
└──────────────────┘
```

- Cards are draggable on the canvas to reposition
- Double-click header to collapse/expand field list
- Fields participating in relationships are highlighted with a colored dot
- Cards use the same color coding as the catalog tree (tier-based border color)

### Canvas Controls

- **Zoom**: Scroll wheel or +/- buttons (50%-200%, matching Visual Builder)
- **Pan**: Click and drag on empty canvas area
- **Fit**: Auto-fit all nodes into viewport
- **Grid**: Toggle snap-to-grid background
- **Auto-layout**: Button to automatically arrange nodes using a simple force-directed or hierarchical layout

## Data Model

### Storage: Namespace Property

The ERD is stored as a property on the namespace in the `iceberg_namespace_properties` table:

```sql
-- Existing table in Iceberg Catalog DB (port 5432)
-- iceberg_namespace_properties (catalog_name, namespace, property_key, property_value)

-- New property:
INSERT INTO iceberg_namespace_properties
  (catalog_name, namespace, property_key, property_value)
VALUES
  ('catalyst', 'baseball.mlb', 'er_diagram', '<mermaid_string>');
```

**Property key**: `er_diagram`
**Property value**: Mermaid ERD string (see format below)

Since `property_value` is `VARCHAR(255)` in the current schema, this column needs to be altered to `TEXT` to support larger diagrams. This is a one-time migration.

### Canvas State Storage

In addition to the Mermaid output, the canvas layout (node positions, collapsed state) is stored as a separate property so the editor can restore the exact layout:

**Property key**: `er_diagram_layout`
**Property value**: JSON string

```json
{
  "version": 1,
  "nodes": [
    {
      "id": "batting",
      "type": "table",
      "position": { "x": 100, "y": 50 },
      "collapsed": false
    },
    {
      "id": "players",
      "type": "table",
      "position": { "x": 450, "y": 50 },
      "collapsed": false
    },
    {
      "id": "pitchers",
      "type": "view",
      "position": { "x": 450, "y": 300 },
      "collapsed": true
    }
  ],
  "relationships": [
    {
      "id": "rel-1",
      "source": "batting",
      "sourceField": "player_id",
      "target": "players",
      "targetField": "id",
      "cardinality": "many-to-one"
    }
  ],
  "zoom": 1.0,
  "pan": { "x": 0, "y": 0 }
}
```

### Mermaid Output Format

The canvas state is converted to Mermaid ERD syntax for the `er_diagram` property:

```mermaid
erDiagram
    batting {
        string player_id PK,FK
        int year
        string team_id FK
        int hits
        int at_bats
    }
    players {
        string id PK
        string name
        string birth_country
    }
    teams {
        string id PK
        string name
        string league
    }

    batting }o--|| players : "player_id → id"
    batting }o--|| teams : "team_id → id"
```

**Conversion rules:**
- Each table/view on the canvas becomes an entity block
- Fields are listed with their Iceberg type mapped to short names (`string`, `int`, `long`, `double`, `boolean`, `timestamp`, `date`)
- PK annotation added for fields named `id` or `*_id` that are the target of a relationship
- FK annotation added for fields that are the source of a relationship
- Relationships use Mermaid cardinality notation with the field mapping as the label

## API Changes

### Update Namespace Properties

Use the existing Iceberg REST Catalog endpoint for updating namespace properties:

```
POST /v1/catalyst/namespaces/{namespace}/properties
```

**Request body:**
```json
{
  "updates": {
    "er_diagram": "erDiagram\n    batting {\n        string player_id PK,FK\n    ...",
    "er_diagram_layout": "{\"version\":1,\"nodes\":[...]}"
  }
}
```

**No new API endpoints are required.** The existing namespace properties API handles arbitrary key-value pairs.

### Read Namespace Properties

The existing `GET /v1/catalyst/namespaces/{namespace}` endpoint already returns all properties. The UI reads `er_diagram` and `er_diagram_layout` from the response.

## Database Migration

A single migration is required to support large diagrams:

```sql
-- Migration: Alter property_value column to TEXT
ALTER TABLE iceberg_namespace_properties
  ALTER COLUMN property_value TYPE TEXT;
```

This is backward-compatible since `TEXT` and `VARCHAR` are functionally equivalent in PostgreSQL, with `TEXT` removing the length limit.

## File Structure

```
ui/src/components/catalog/
├── erd/
│   ├── index.ts                    # Barrel exports
│   ├── erd-preview.tsx             # Read-only Mermaid renderer for namespace panel
│   ├── erd-editor-dialog.tsx       # Full-screen editor dialog
│   ├── erd-canvas.tsx              # Interactive canvas with DnD
│   ├── erd-table-node.tsx          # Table/view card node
│   ├── erd-relationship-edge.tsx   # Relationship line with cardinality label
│   ├── erd-sidebar.tsx             # Left panel: tables & views list
│   ├── erd-toolbar.tsx             # Canvas controls (zoom, fit, grid, auto-layout)
│   ├── erd-mermaid-panel.tsx       # Collapsible Mermaid source viewer
│   ├── erd-types.ts                # TypeScript types for ERD state
│   ├── erd-to-mermaid.ts           # Canvas state → Mermaid string conversion
│   ├── mermaid-to-erd.ts           # Mermaid string → canvas state (for import)
│   └── erd-layout.ts              # Auto-layout algorithm
├── namespace-panel.tsx             # Modified: add ERD section
└── ...
```

### Shared Module Extraction

Move `join-detection.ts` to a shared location since it will be used by both the Visual Query Builder and the ERD Builder:

```
ui/src/lib/
├── join-detection.ts               # Moved from components/query/visual-builder/
```

Update imports in `visual-builder.tsx` to reference the new location.

## Dependencies

### New npm packages:

| Package | Purpose | Size |
|---------|---------|------|
| `mermaid` | Render ERD preview as SVG | ~2MB (tree-shakeable) |

### Existing packages (no additions needed):

| Package | Purpose |
|---------|---------|
| `@dnd-kit/core` | Drag-and-drop for sidebar → canvas and field → field |
| `@xyflow/react` | **NOT used** — keep consistent with Visual Builder's custom canvas approach |

**Decision**: Use the same custom canvas approach as the Visual Query Builder (absolute-positioned divs + raw SVG for edges) rather than React Flow. This keeps the implementation consistent with the existing codebase and avoids introducing a second canvas paradigm in the Catalog module. The Domains module uses React Flow, but the ERD builder is more closely aligned with the Visual Builder's patterns.

## Implementation Phases

### Phase 1: Core ERD Canvas
1. Database migration (`property_value` → `TEXT`)
2. `erd-types.ts` — type definitions
3. `erd-canvas.tsx` — basic canvas with pan/zoom
4. `erd-table-node.tsx` — table/view card rendering
5. `erd-sidebar.tsx` — draggable table/view list
6. DnD: sidebar → canvas (add table nodes)

### Phase 2: Relationships
7. `erd-relationship-edge.tsx` — SVG edge rendering with cardinality labels
8. DnD: field → field (create relationships)
9. Right-click to cycle cardinality type
10. Left-click relationship popover (edit/delete)
11. Extract `join-detection.ts` to shared location
12. Auto-relationship detection on table drop

### Phase 3: Mermaid Integration
13. `erd-to-mermaid.ts` — canvas state → Mermaid conversion
14. `mermaid-to-erd.ts` — Mermaid → canvas state parsing
15. `erd-mermaid-panel.tsx` — live Mermaid source viewer
16. `erd-preview.tsx` — read-only Mermaid SVG renderer
17. Install and configure `mermaid` package

### Phase 4: Persistence & Polish
18. Save/load via namespace properties API
19. `erd-editor-dialog.tsx` — full-screen editor wrapper
20. Integrate `erd-preview.tsx` into `namespace-panel.tsx`
21. Export options (Copy Mermaid, SVG, PNG)
22. `erd-toolbar.tsx` — zoom, fit, grid, auto-layout
23. `erd-layout.ts` — auto-layout algorithm
24. Empty state and loading states

## Edge Cases

- **Table/view deleted from namespace**: If a table on the ERD no longer exists in the namespace, render its card with a warning badge and dashed border. On save, prompt the user to remove orphaned nodes.
- **Table schema changed**: When opening the editor, re-fetch schemas for all tables on the canvas. If columns referenced in relationships no longer exist, highlight the relationship in red with a warning tooltip.
- **Large namespaces**: For namespaces with 50+ tables, the sidebar should include a search filter. The auto-layout algorithm should handle large graphs gracefully.
- **Concurrent edits**: Use optimistic save with conflict detection — if the `er_diagram` property was modified since load, show a merge conflict dialog.
- **Empty namespace**: Disable the "Create ER Diagram" button if the namespace has no tables.
- **View columns**: Views may not have a schema until their SQL is executed. Show a "Schema unavailable" placeholder for views with unknown columns, and offer a "Refresh Schema" button.
