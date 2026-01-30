# Schema Evolution

Apache Iceberg supports in-place schema evolution without requiring data rewriting. Catalyst exposes these capabilities through both the API and UI.

## Supported Operations

| Operation | Description | Impact |
|-----------|-------------|--------|
| **Add Column** | Add a new column to the table | New column is null for existing rows |
| **Drop Column** | Remove a column from the table | Column data becomes inaccessible |
| **Rename Column** | Change a column's name | No data changes |
| **Update Type** | Widen a column's type | Existing data is promoted |
| **Update Doc** | Add/change column documentation | Metadata only |
| **Make Optional** | Change required column to optional | Metadata only |
| **Reorder Column** | Move column position in schema | No data changes |

## Type Widening Rules

Iceberg only allows safe type widenings that don't lose precision:

| From Type | Allowed To Type |
|-----------|-----------------|
| `int` / `integer` | `long` |
| `float` | `double` |

Narrowing types (e.g., `long` to `int`) or incompatible changes (e.g., `string` to `int`) are not allowed.

## API Reference

All schema evolution endpoints use the base path:
```
/tables/{namespace}/{table_name}/schema
```

### Add Column

```http
POST /tables/{namespace}/{table_name}/schema/columns
Content-Type: application/json

{
  "name": "new_column",
  "data_type": "string",
  "nullable": true,
  "doc": "Optional description",
  "after": "existing_column"  // Optional: position after this column
}
```

**Response:**
```json
{
  "schema": [
    {"field_id": 1, "name": "id", "type": "long", "nullable": false},
    {"field_id": 2, "name": "existing_column", "type": "string", "nullable": true},
    {"field_id": 3, "name": "new_column", "type": "string", "nullable": true, "doc": "Optional description"}
  ],
  "table": "catalog.namespace.table"
}
```

### Drop Column

```http
DELETE /tables/{namespace}/{table_name}/schema/columns/{column_name}
```

**Restrictions:**
- Cannot drop columns used in the partition spec
- Dropped column data becomes inaccessible but is not physically deleted

### Rename Column

```http
PUT /tables/{namespace}/{table_name}/schema/columns/{column_name}/rename
Content-Type: application/json

{
  "new_name": "renamed_column"
}
```

### Update Column

```http
PATCH /tables/{namespace}/{table_name}/schema/columns/{column_name}
Content-Type: application/json

{
  "new_type": "long",         // Optional: widen type
  "doc": "Updated description", // Optional: update documentation
  "make_optional": true        // Optional: make column nullable
}
```

### Reorder Column

```http
PUT /tables/{namespace}/{table_name}/schema/columns/{column_name}/position
Content-Type: application/json

{
  "position": "first"           // Move to beginning
}
```

or

```json
{
  "position": "after:other_column"  // Move after specific column
}
```

### Get Schema History

```http
GET /tables/{namespace}/{table_name}/schema/history
```

**Response:**
```json
{
  "table": "catalog.namespace.table",
  "schema_count": 3,
  "schemas": [
    {
      "schema_id": 0,
      "fields": [
        {"field_id": 1, "name": "id", "type": "long", "nullable": false}
      ]
    },
    {
      "schema_id": 1,
      "fields": [
        {"field_id": 1, "name": "id", "type": "long", "nullable": false},
        {"field_id": 2, "name": "name", "type": "string", "nullable": true}
      ]
    }
  ]
}
```

## Column Naming Rules

Column names must follow these rules:
- Start with a lowercase letter
- Contain only lowercase letters, numbers, and underscores
- Maximum 128 characters

**Valid:** `user_id`, `created_at`, `order_total_2024`
**Invalid:** `UserID`, `created-at`, `2024_orders`, `order total`

## Available Data Types

| Type | Description |
|------|-------------|
| `boolean` | True/false |
| `int` | 32-bit signed integer |
| `long` | 64-bit signed integer |
| `float` | 32-bit IEEE 754 floating point |
| `double` | 64-bit IEEE 754 floating point |
| `string` | UTF-8 string |
| `date` | Calendar date (no time) |
| `timestamp` | Timestamp without timezone |
| `timestamptz` | Timestamp with timezone (UTC) |
| `binary` | Arbitrary byte sequence |
| `uuid` | UUID string |

## UI Guide

### Accessing Schema Evolution

1. Navigate to **Catalog** tab
2. Select a table from the tree
3. View the **Schema** tab

### Add Column Dialog

1. Click **Add Column** button in the schema toolbar
2. Fill in:
   - **Name**: Column name (lowercase, letters/numbers/underscores)
   - **Type**: Select from dropdown
   - **Nullable**: Check if column allows null values
   - **Description**: Optional documentation
   - **Position**: Where to insert the column
3. Click **Add Column**

### Edit Column Dialog

1. Hover over a column row to reveal action buttons
2. Click the **Edit** (pencil) icon
3. Available changes:
   - Rename the column
   - Widen the type (if allowed)
   - Update documentation
   - Make column optional
   - Change position
4. Click **Save Changes**

### Drop Column Dialog

1. Hover over a column row
2. Click the **Delete** (trash) icon
3. Confirm the deletion
   - Warning: Cannot drop partition columns

### Schema History Dialog

1. Click **History** button in schema toolbar
2. View all schema versions
3. Compare changes between versions

## Best Practices

1. **Plan schema changes**: While Iceberg supports evolution, frequent changes can impact query performance
2. **Add columns as nullable**: Existing data will have null values
3. **Use documentation**: Add `doc` to explain column purpose
4. **Avoid dropping columns**: Data becomes inaccessible but isn't deleted
5. **Test type widening**: Ensure downstream systems handle the wider type

## Limitations

- Cannot change column types arbitrarily (only specific widenings allowed)
- Cannot make a nullable column required
- Dropping partition columns requires removing them from partition spec first
- Schema changes create new schema versions (tracked in history)
