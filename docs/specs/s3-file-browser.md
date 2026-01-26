# S3 File Browser Specification

**Status**: Implemented
**Completed**: 2026-01-26
**Documentation**: [Datalake Storage](../datalake-storage.md#44-browse-bucket-contents)

## Overview

This specification defines an S3 file browser feature accessible from the Storage Breakdown dialog. Users can browse the contents of configured S3 buckets, navigate folder hierarchies, and view object metadata with bucket-level metrics.

## Problem Statement

The current storage system provides:
1. **Bucket-level metrics** - Total size, object counts via Storage Breakdown
2. **Bucket management** - CRUD operations on bucket configurations

However, users cannot:
1. **Browse bucket contents** - No visibility into actual files/objects stored
2. **Navigate folder structures** - Cannot explore hierarchical data organization
3. **View object metadata** - No access to individual file properties (size, modified date, type)
4. **Understand data distribution** - Cannot see how data is organized within buckets

## Goals

- Enable browsing of S3 bucket contents from the Storage Breakdown dialog
- Support hierarchical navigation using S3 prefix-based "folders"
- Display object metadata (name, size, last modified, storage class)
- Show bucket-level metrics when drilling into a bucket
- Maintain security by using existing credential resolution
- Handle large buckets efficiently with pagination

---

## User Experience

### Entry Point

From the **Storage Breakdown** dialog (`storage-breakdown-dialog.tsx`):
1. User sees the existing bucket list with size/object metrics
2. Each bucket row has a new **"Browse"** button (folder icon)
3. Clicking "Browse" opens the S3 File Browser dialog for that bucket

### File Browser Dialog

```
┌─────────────────────────────────────────────────────────────────────────┐
│  📁 Browse: production-data-bucket                              [X]     │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│  ┌─────────────────────────────────────────────────────────────────┐   │
│  │ Bucket Metrics                                                   │   │
│  ├─────────────────────────────────────────────────────────────────┤   │
│  │  Total Size: 2.4 TB  │  Objects: 45,231  │  Tiers: bronze,silver│   │
│  └─────────────────────────────────────────────────────────────────┘   │
│                                                                         │
│  📍 Path: / warehouse / bronze / customers /          [🏠] [↑] [🔄]    │
│  ─────────────────────────────────────────────────────────────────────  │
│                                                                         │
│  ┌─────────────────────────────────────────────────────────────────┐   │
│  │ Name                          │ Size      │ Modified    │ Type  │   │
│  ├──────────────────────────────────────────────────────────────────   │
│  │ 📁 2024/                      │ -         │ -           │ Folder│   │
│  │ 📁 2025/                      │ -         │ -           │ Folder│   │
│  │ 📄 _metadata.json             │ 1.2 KB    │ Jan 15      │ JSON  │   │
│  │ 📄 manifest-abc123.avro       │ 45.6 KB   │ Jan 14      │ Avro  │   │
│  └─────────────────────────────────────────────────────────────────┘   │
│                                                                         │
│  Showing 1-50 of 234 items                    [< Prev] [Next >]        │
│                                                                         │
└─────────────────────────────────────────────────────────────────────────┘
```

### Navigation

- **Breadcrumb path**: Clickable segments to jump to any parent level
- **Home button** (🏠): Return to bucket root
- **Up button** (↑): Go to parent folder
- **Refresh button** (🔄): Reload current directory
- **Folder click**: Navigate into folder (double-click or single-click with enter)
- **Pagination**: Navigate large directories with prev/next controls

### Folder vs File Display

| Item Type | Icon | Size Column | Actions |
|-----------|------|-------------|---------|
| Folder (common prefix) | 📁 | "-" (not calculated) | Navigate into |
| Parquet file | 📊 | File size | View metadata |
| JSON file | 📄 | File size | View metadata |
| Avro file | 📦 | File size | View metadata |
| Other files | 📄 | File size | View metadata |

### Object Metadata Panel (Optional Enhancement)

When clicking a file (not folder), show a side panel or tooltip with:
- Full object key
- Size (bytes and formatted)
- Last modified timestamp
- ETag (content hash)
- Storage class (STANDARD, GLACIER, etc.)
- Content type (if available)

---

## Data Model

### API Response Types

```typescript
// Request parameters
interface BrowseBucketRequest {
  prefix?: string;       // S3 prefix (folder path), default: ""
  delimiter?: string;    // Hierarchy delimiter, default: "/"
  max_keys?: number;     // Page size, default: 100, max: 1000
  continuation_token?: string;  // For pagination
}

// Response structure
interface BrowseBucketResponse {
  bucket_id: string;
  bucket_name: string;           // S3 bucket name
  display_name: string;          // Human-friendly name
  prefix: string;                // Current prefix being viewed

  // Bucket-level metrics
  metrics: {
    total_bytes: number;
    total_objects: number;
    size: FormattedSize;         // {value, unit, formatted}
    tiers: StorageTier[];
    status: BucketStatus;
  };

  // Directory contents
  folders: BucketFolder[];       // Common prefixes (virtual folders)
  objects: BucketObject[];       // Actual S3 objects

  // Pagination
  is_truncated: boolean;
  next_continuation_token?: string;
  key_count: number;             // Items in this response
}

interface BucketFolder {
  name: string;                  // Display name (last segment)
  prefix: string;                // Full prefix for navigation
}

interface BucketObject {
  key: string;                   // Full object key
  name: string;                  // Display name (last segment)
  size: number;                  // Size in bytes
  size_formatted: FormattedSize;
  last_modified: string;         // ISO timestamp
  etag: string;                  // Content hash
  storage_class: string;         // STANDARD, GLACIER, etc.
}

interface FormattedSize {
  value: number;
  unit: string;                  // B, KB, MB, GB, TB
  formatted: string;             // "1.23 GB"
}
```

### Python Backend Models

```python
from pydantic import BaseModel
from typing import Optional
from datetime import datetime

class BucketFolder(BaseModel):
    name: str
    prefix: str

class BucketObject(BaseModel):
    key: str
    name: str
    size: int
    size_formatted: dict  # FormattedSize
    last_modified: datetime
    etag: str
    storage_class: str

class BrowseBucketResponse(BaseModel):
    bucket_id: str
    bucket_name: str
    display_name: str
    prefix: str

    metrics: dict  # BucketMetrics

    folders: list[BucketFolder]
    objects: list[BucketObject]

    is_truncated: bool
    next_continuation_token: Optional[str] = None
    key_count: int
```

---

## API Design

### New Endpoint

```
GET /storage/buckets/{bucket_id}/browse
```

**Path Parameters:**
- `bucket_id` (UUID): The storage bucket configuration ID

**Query Parameters:**
| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `prefix` | string | "" | S3 prefix to list (folder path) |
| `delimiter` | string | "/" | Hierarchy delimiter |
| `max_keys` | int | 100 | Items per page (1-1000) |
| `continuation_token` | string | null | Pagination token |

**Response:** `BrowseBucketResponse`

**Errors:**
| Status | Code | Description |
|--------|------|-------------|
| 404 | `BUCKET_NOT_FOUND` | Bucket configuration doesn't exist |
| 403 | `ACCESS_DENIED` | S3 credentials invalid or insufficient permissions |
| 502 | `S3_ERROR` | S3 service error (timeout, unavailable) |

### Implementation

```python
@router.get("/buckets/{bucket_id}/browse")
async def browse_bucket(
    bucket_id: UUID,
    prefix: str = "",
    delimiter: str = "/",
    max_keys: int = Query(default=100, ge=1, le=1000),
    continuation_token: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
) -> BrowseBucketResponse:
    """Browse contents of an S3 bucket."""

    # 1. Get bucket config with credentials
    bucket = await storage_repo.get_bucket_with_credentials(db, bucket_id)
    if not bucket:
        raise HTTPException(404, detail="Bucket not found")

    # 2. Create S3 client
    s3_client = _create_s3_client(bucket)

    # 3. List objects with prefix
    try:
        params = {
            "Bucket": bucket.bucket_name,
            "Prefix": _build_full_prefix(bucket.warehouse_prefix, prefix),
            "Delimiter": delimiter,
            "MaxKeys": max_keys,
        }
        if continuation_token:
            params["ContinuationToken"] = continuation_token

        response = s3_client.list_objects_v2(**params)

    except ClientError as e:
        # Handle S3 errors appropriately
        raise HTTPException(502, detail=f"S3 error: {e}")

    # 4. Parse folders (CommonPrefixes) and objects (Contents)
    folders = _parse_common_prefixes(response, bucket.warehouse_prefix, prefix)
    objects = _parse_contents(response)

    # 5. Get bucket metrics (cached or quick calculation)
    metrics = await _get_bucket_metrics(bucket_id, db)

    return BrowseBucketResponse(
        bucket_id=str(bucket_id),
        bucket_name=bucket.bucket_name,
        display_name=bucket.name,
        prefix=prefix,
        metrics=metrics,
        folders=folders,
        objects=objects,
        is_truncated=response.get("IsTruncated", False),
        next_continuation_token=response.get("NextContinuationToken"),
        key_count=response.get("KeyCount", 0),
    )
```

### Helper Functions

```python
def _build_full_prefix(warehouse_prefix: str, user_prefix: str) -> str:
    """Combine warehouse prefix with user navigation prefix."""
    if not warehouse_prefix:
        return user_prefix
    base = warehouse_prefix.rstrip("/")
    if not user_prefix:
        return f"{base}/"
    return f"{base}/{user_prefix.lstrip('/')}"

def _parse_common_prefixes(
    response: dict,
    warehouse_prefix: str,
    current_prefix: str
) -> list[BucketFolder]:
    """Extract folder names from S3 CommonPrefixes."""
    folders = []
    for cp in response.get("CommonPrefixes", []):
        full_prefix = cp["Prefix"]
        # Remove warehouse prefix to get user-visible prefix
        visible_prefix = _strip_warehouse_prefix(full_prefix, warehouse_prefix)
        # Extract display name (last folder segment)
        name = visible_prefix.rstrip("/").split("/")[-1]
        folders.append(BucketFolder(name=name, prefix=visible_prefix))
    return folders

def _parse_contents(response: dict) -> list[BucketObject]:
    """Extract object details from S3 Contents."""
    objects = []
    for obj in response.get("Contents", []):
        key = obj["Key"]
        name = key.split("/")[-1]
        # Skip "folder" objects (zero-byte keys ending in /)
        if not name:
            continue
        objects.append(BucketObject(
            key=key,
            name=name,
            size=obj["Size"],
            size_formatted=_format_bytes(obj["Size"]),
            last_modified=obj["LastModified"],
            etag=obj["ETag"].strip('"'),
            storage_class=obj.get("StorageClass", "STANDARD"),
        ))
    return objects
```

---

## Frontend Components

### Component Structure

```
ui/src/components/storage/
├── storage-breakdown-dialog.tsx    # Existing - add Browse button
├── s3-file-browser/
│   ├── index.tsx                   # Main export
│   ├── s3-browser-dialog.tsx       # Dialog wrapper
│   ├── bucket-metrics-card.tsx     # Metrics summary at top
│   ├── breadcrumb-nav.tsx          # Path navigation
│   ├── file-list-table.tsx         # Folder/file table
│   ├── file-icon.tsx               # Icon by file type
│   └── use-s3-browser.ts           # React hook for state/API
```

### Main Dialog Component

```tsx
// s3-browser-dialog.tsx
interface S3BrowserDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  bucket: StorageBucket;
}

export function S3BrowserDialog({ open, onOpenChange, bucket }: S3BrowserDialogProps) {
  const {
    data,
    isLoading,
    error,
    currentPrefix,
    navigateTo,
    navigateUp,
    navigateHome,
    refresh,
    loadMore,
  } = useS3Browser(bucket.id);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[95vw] sm:max-w-[1000px] max-h-[85vh]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FolderOpen className="h-5 w-5" />
            Browse: {bucket.name}
          </DialogTitle>
        </DialogHeader>

        {/* Bucket Metrics */}
        <BucketMetricsCard metrics={data?.metrics} />

        {/* Navigation */}
        <BreadcrumbNav
          prefix={currentPrefix}
          onNavigate={navigateTo}
          onHome={navigateHome}
          onUp={navigateUp}
          onRefresh={refresh}
        />

        {/* File List */}
        <FileListTable
          folders={data?.folders ?? []}
          objects={data?.objects ?? []}
          isLoading={isLoading}
          onFolderClick={(folder) => navigateTo(folder.prefix)}
        />

        {/* Pagination */}
        {data?.is_truncated && (
          <div className="flex justify-center pt-4">
            <Button variant="outline" onClick={loadMore}>
              Load More
            </Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
```

### Custom Hook

```tsx
// use-s3-browser.ts
export function useS3Browser(bucketId: string) {
  const [currentPrefix, setCurrentPrefix] = useState("");
  const [continuationToken, setContinuationToken] = useState<string | null>(null);

  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["s3-browse", bucketId, currentPrefix, continuationToken],
    queryFn: () => api.browseBucket(bucketId, {
      prefix: currentPrefix,
      continuation_token: continuationToken,
    }),
  });

  const navigateTo = useCallback((prefix: string) => {
    setCurrentPrefix(prefix);
    setContinuationToken(null);
  }, []);

  const navigateUp = useCallback(() => {
    const segments = currentPrefix.split("/").filter(Boolean);
    segments.pop();
    setCurrentPrefix(segments.length ? segments.join("/") + "/" : "");
    setContinuationToken(null);
  }, [currentPrefix]);

  const navigateHome = useCallback(() => {
    setCurrentPrefix("");
    setContinuationToken(null);
  }, []);

  return {
    data,
    isLoading,
    error,
    currentPrefix,
    navigateTo,
    navigateUp,
    navigateHome,
    refresh: refetch,
    loadMore: () => setContinuationToken(data?.next_continuation_token ?? null),
  };
}
```

### API Client Addition

```typescript
// ui/src/lib/api.ts

export async function browseBucket(
  bucketId: string,
  params?: {
    prefix?: string;
    max_keys?: number;
    continuation_token?: string;
  }
): Promise<BrowseBucketResponse> {
  const searchParams = new URLSearchParams();
  if (params?.prefix) searchParams.set("prefix", params.prefix);
  if (params?.max_keys) searchParams.set("max_keys", params.max_keys.toString());
  if (params?.continuation_token) {
    searchParams.set("continuation_token", params.continuation_token);
  }

  const query = searchParams.toString();
  const url = `/storage/buckets/${bucketId}/browse${query ? `?${query}` : ""}`;
  return fetchApi(url);
}
```

---

## Security Considerations

### Credential Handling
- Reuses existing `get_bucket_with_credentials()` pattern
- Credentials never exposed to frontend
- All S3 operations performed server-side

### Authorization
- Endpoint requires authentication when `auth_enabled` is true
- Consider adding permission: `storage:browse` for fine-grained access
- Service accounts can use this endpoint with appropriate permissions

### Path Traversal Prevention
- User-provided prefix is sanitized
- Cannot navigate outside `warehouse_prefix` boundary
- Reject prefixes containing `..` sequences

### Rate Limiting
- Apply standard API rate limits
- Consider additional limits for browse endpoint (S3 API costs)

---

## Performance Considerations

### Pagination
- Default page size: 100 items (configurable)
- Maximum page size: 1000 items (S3 limit)
- Use continuation tokens for stateless pagination

### Caching
- Bucket metrics can be cached (TTL: 5 minutes)
- Directory listings should NOT be cached (dynamic content)
- React Query handles client-side caching

### Large Buckets
- Folders with 10K+ items: pagination handles this
- Deep nesting: breadcrumb nav prevents getting lost
- Loading states: skeleton UI during API calls

---

## Testing Plan

### Unit Tests
- [ ] Prefix building with warehouse_prefix combinations
- [ ] CommonPrefixes parsing (folders)
- [ ] Contents parsing (objects with various metadata)
- [ ] Byte formatting for various sizes
- [ ] Path traversal prevention

### Integration Tests
- [ ] Browse bucket root
- [ ] Navigate into nested folders
- [ ] Pagination with continuation tokens
- [ ] Invalid bucket ID handling
- [ ] S3 credential errors
- [ ] Empty folders
- [ ] Buckets with only files (no folders)

### E2E Tests
- [ ] Open Storage Breakdown dialog
- [ ] Click Browse on a bucket
- [ ] Navigate folder hierarchy
- [ ] Use breadcrumb navigation
- [ ] Return to root with home button
- [ ] Navigate up with up button
- [ ] Paginate through large directories
- [ ] Refresh current directory

---

## Implementation Phases

### Phase 1: Core API (Backend)
1. Add `GET /storage/buckets/{bucket_id}/browse` endpoint
2. Implement S3 list_objects_v2 with prefix/delimiter
3. Parse CommonPrefixes and Contents
4. Add response models to `models/storage.py`
5. Write unit tests for parsing logic

### Phase 2: Basic UI (Frontend)
1. Create `s3-file-browser/` component directory
2. Implement `S3BrowserDialog` with basic table
3. Add `useS3Browser` hook with React Query
4. Add API client method
5. Add "Browse" button to Storage Breakdown dialog
6. Basic folder/file display with icons

### Phase 3: Navigation & Polish
1. Implement breadcrumb navigation
2. Add home/up/refresh buttons
3. Implement pagination (Load More)
4. Add loading skeletons
5. Error handling and empty states
6. File type icons based on extension

### Phase 4: Enhancements (Future)
1. Object metadata side panel
2. Search/filter within current directory
3. Download file capability
4. Copy object key to clipboard
5. Size calculation for folders (expensive)
6. Keyboard navigation

---

## Open Questions

1. **Folder size calculation**: Should we calculate folder sizes? This requires listing ALL objects under a prefix which can be expensive for large directories.

2. **File download**: Should users be able to download files directly? This would require pre-signed URLs.

3. **Search**: Should we support searching across all objects in a bucket? This is expensive but useful.

4. **Permissions**: Should browsing be available to all users or require a specific permission?

5. **Multi-select**: Should users be able to select multiple files for batch operations?

---

## References

- [AWS S3 ListObjectsV2 API](https://docs.aws.amazon.com/AmazonS3/latest/API/API_ListObjectsV2.html)
- [Storage Breakdown Dialog](../ui/src/components/storage/storage-breakdown-dialog.tsx)
- [Storage Repository](../core/storage_repository.py)
- [Storage API Routes](../api/routes/storage.py)
