# Catalyst Data Models Codemap

**Generated:** 2026-02-15
**Source:** Automated codebase scan

---

## Python Models (`models/`)

### `auth.py` — Authentication & GBAC

**Enums:** `Module` (9: catalog, query, ingestion, bi, scheduler, functions, user_management, configuration, gists), `AccessLevel` (none < reader < contributor), `AuditEventType` (35 events)

**Request:** `RoleCreate`, `RoleUpdate`, `UserCreate`, `UserUpdate`, `GroupCreate`, `GroupUpdate`, `ServiceAccountCreate`, `UserApiKeyCreate`

**Response:** `Role`, `User`, `UserSummary`, `Group`, `GroupSummary`, `ServiceAccount`, `ServiceAccountWithKey`, `CurrentUser`, `PermissionMatrix`, `AuthAuditLogItem`

### `events.py` — Event Hub

`EventEnvelope` (`event_type`, `source`, `timestamp`, `correlation_id`, `actor: Actor`, `subject: Subject`, `data: dict`, `metadata: EventMetadata`), `Actor` (`type: ActorType`, `id`, `name`), `Subject` (`type`, `identifier`, `catalog`, `namespace`)

### `event_subscriptions.py` — Subscriptions & Webhooks

**Enums:** `DeliveryMethod` (sse, webhook), `WebhookDeliveryStatus` (pending, delivered, failed, exhausted)

**Request:** `SubscriptionCreate` (SSRF validator on webhook_url), `PublishRequest` (max_length validators, 64KB data limit)

**Response:** `SubscriptionResponse`, `SubscriptionListResponse`, `EventResponse`, `EventListResponse`, `WebhookDeliveryResponse`

### `bi.py` — Business Intelligence

**Enums:** `ChartType` (20 types: bar, line, area, pie, scatter, gauge, kpi, treemap, table, heatmap, funnel, radar, etc.)

**Models:** `Dashboard`, `DashboardCreate`, `DashboardUpdate`, `Chart`, `ChartCreate`, `ChartConfig`, `LayoutConfig` (grid: x, y, w 1-12, h), `FilterConfig` (select/multi-select/range/date), `DrillThroughConfig`, `SqlDataSource`, `VisualDataSource`, `GistDataSource`

### `gists.py` — Code Snippets

**Enums:** `GistLanguage` (12: sql, python, json, yaml, javascript, typescript, markdown, text, bash, toml, xml, csv), `GistVisibility` (private, group, public)

**Models:** `Gist`, `GistCreate`, `GistUpdate`, `GistSummary`, `GistVersion`, `GistTag`

### `views.py` — Iceberg Views

**Models:** `View`, `ViewCreate`, `ViewUpdate`, `ViewSummary`, `ViewVersionDetail`, `ViewField`, `ViewGroupAccess`

Validators: name/catalog/namespace must match `^[a-z][a-z0-9_]*$`

### `scheduler.py` — Job Scheduling

**Enums:** `JobType` (pipeline, ingestion, query, script, fusion_compaction), `JobStatus` (enabled, paused, disabled), `ExecutionStatus` (pending, running, success, failed, cancelled, timeout), `ExecutionMode` (local, reactor)

**Models:** `Job`, `JobCreate`, `JobSummary`, `JobExecution`, `WorkerPool`, `Worker`

### `reactor.py` — Remote Execution

**Models:** `Reactor`, `ReactorRegister`, `Workload`, `WorkloadCreate`, `WorkloadDispatch`, `WorkloadCompleteCallback`, `WorkloadMetrics`

### `storage.py` — Multi-Bucket S3

**Enums:** `StorageTier` (sandbox, bronze, silver, gold), `BucketStatus` (active, readonly, disabled, archive), `StorageCategory` (iceberg, logs, unstructured)

**Models:** `StorageBucket`, `StorageBucketCreate`, `StorageBucketUpdate`, `BucketResolution` (routing: override/tier/default), `BrowseBucketResponse`

### `config.py` — Configuration

**Models:** `ConfigItem`, `ConfigCreate`, `ConfigUpdate`, `ConfigHistoryItem`, `FeatureFlag`, `FeatureFlagCreate`

### `wrangling.py` — Transformation Operations

40+ operation config classes organized by category: Selection (Filter, Select, Head, Tail, Slice, Sample, Unique), Columns (Rename, Drop, Cast, WithColumn, Reorder), Sorting (Sort, TopK), Aggregation (GroupBy, Pivot, Unpivot), Joins (Join, Concat), String ops (8), DateTime ops (3), Null handling (2), Expressions (WhenThen, Window, Rolling, Arithmetic), Nested (Explode, Flatten), Datalake (SaveToExisting, SaveToNew)

### Other Model Files

| File | Key Models |
|------|------------|
| `catalog.py` | `Catalog`, `Namespace`, `Table`, `Field`, `PartitionField` (dataclasses) |
| `catalog_health.py` | `CheckResult`, `CatalogIssue`, `RepairRequest`, `CatalogHealthSummary` |
| `domain_modeling.py` | `Domain`, `Entity`, `TableLink`, `Relationship` |
| `functions.py` | `Function`, `FunctionCreate`, `FunctionParameter`, `PlaygroundExecuteRequest` |
| `fusion.py` | `FusionTable`, `IngestRequest`, `CompactionResult` |
| `query_history.py` | `QueryHistoryCreate`, `QueryHistoryResponse`, `QueryAnalytics` |
| `audit.py` | `AuditLogEntry`, `AuditTrailRequest`, `AuditStatistics` |
| `analytics.py` | `ShareLink`, `CacheStats`, `ExportRequest` |
| `collections.py` | `Collection`, `CollectionCreate`, `CollectionTreeNode` |
| `databases.py` | `DatabaseStatusResponse`, `BackupCreateResponse` |
| `endpoint_security.py` | `EndpointPolicy`, `EndpointPolicyUpdate` |
| `iceberg_rest.py` | `IcebergTableMetadata`, `IcebergSchema`, `IcebergSnapshot` |
| `table_maintenance.py` | `TableHealthReport`, `MaintenanceResult` |

---

## Database Schemas

### Supabase App DB (port 5433)

#### Configuration
| Table | Key Columns |
|-------|-------------|
| `app_config` | `config_key`, `config_value JSONB`, `environment`, `version INT`, `is_secret` |
| `config_history` | `config_key`, `version`, `change_type`, `changed_by`, `previous_value JSONB` |
| `feature_flags` | `flag_key VARCHAR(255) UNIQUE`, `enabled BOOL`, `metadata JSONB` |
| `audit_log` | `entity_type`, `entity_key`, `action`, `old_value JSONB`, `new_value JSONB`, `actor_ip INET` |

#### Authentication / GBAC
| Table | Key Columns |
|-------|-------------|
| `roles` | `id UUID PK`, `name UNIQUE`, `is_default` |
| `role_permissions` | `role_id FK`, `module`, `access`. Unique: `(role_id, module)` |
| `users` | `id UUID PK`, `supabase_id UUID UNIQUE`, `email UNIQUE`, `role_id FK`, `is_super_admin` |
| `groups` | `id UUID PK`, `name UNIQUE` |
| `group_permissions` | `group_id FK`, `module`, `access` |
| `user_groups` | `user_id FK`, `group_id FK` |
| `service_accounts` | `id UUID`, `name UNIQUE`, `key_prefix`, `key_hash`, `role_id FK`, `is_active`, `expires_at` |

GBAC resolution: `MAX(user role, group roles, group permission overrides)`. Super admin bypasses all.

#### BI Dashboards
| Table | Key Columns |
|-------|-------------|
| `bi_dashboards` | `id UUID`, `owner_id`, `layout JSONB`, `settings JSONB`, `global_filters JSONB`, `is_public`, `version INT` |
| `bi_charts` | `dashboard_id FK`, `chart_type`, `data_source JSONB`, `chart_config JSONB`, `layout_config JSONB` |
| `bi_dashboard_versions` | `dashboard_id FK`, `version`, `layout JSONB`, `change_type` |
| `bi_templates` | `category`, `dashboard_config JSONB`, `tags TEXT[]`, `usage_count` |

#### Gists
| Table | Key Columns |
|-------|-------------|
| `gists` | `id UUID`, `title`, `language`, `content TEXT`, `owner_id FK users`, `visibility`, `version INT`. GIN index on title+description+content |
| `gist_versions` | `gist_id FK`, `version`, `content TEXT`, `change_type` |
| `gist_tags` | `name VARCHAR(50) UNIQUE`, `usage_count` |
| `gist_tag_associations` | `gist_id FK`, `tag_id FK` |
| `gist_stars` | `user_id FK`, `gist_id FK` |

#### Scheduler
| Table | Key Columns |
|-------|-------------|
| `scheduled_jobs` | `id UUID`, `job_type`, `cron_expression`, `config JSONB`, `status`, `execution_mode`, `next_run_at`, `run_count` |
| `job_executions` | `job_id FK`, `status`, `trigger_type`, `started_at`, `duration_ms`, `output JSONB`, `error_message` |
| `worker_pools` | `name UNIQUE`, `queue_name`, `max_workers`, `is_default` |
| `workers` | `pool_id FK`, `worker_id`, `status`, `current_job_id`, `last_heartbeat` |
| `scheduler_state` | Singleton: `is_paused`, `paused_by FK`, `pause_reason` |

#### Reactors
| Table | Key Columns |
|-------|-------------|
| `reactors` | `reactor_id VARCHAR(255) UNIQUE`, `endpoint`, `status`, `capabilities JSONB`, `api_token` |
| `workloads` | `workload_id UNIQUE`, `reactor_id FK`, `status`, `job_type`, `priority`, `input JSONB`, `result JSONB`, `progress_percent` |

#### Storage
| Table | Key Columns |
|-------|-------------|
| `storage_buckets` | `name`, `bucket_name`, `endpoint`, `tiers storage_tier[]`, `priority`, `status`, `is_default`, `secret_access_key_encrypted TEXT` |
| `storage_bucket_history` | `bucket_id FK`, `version`, `change_type`, `previous_config JSONB` |
| `namespace_bucket_overrides` | `namespace_pattern UNIQUE` (glob), `bucket_id FK`, `priority` |

Routing: `resolve_bucket_for_namespace()` — overrides first, then tier match, then default.

### Iceberg Catalog DB (port 5432)

| Table | Key Columns |
|-------|-------------|
| `iceberg_namespace_properties` | `catalog_name`, `namespace`, `property_key`, `property_value` |
| `iceberg_tables` | `catalog_name`, `table_namespace`, `table_name`, `metadata_location` |
| `fusion_tables` | `catalog_name`, `namespace`, `table_name`, `hot_tier_path`, `compaction_strategy` |
| `compaction_history` | `fusion_table_id FK`, `status`, `rows_compacted`, `parquet_bytes` |
| `views` | `view_uuid UUID UNIQUE`, `name`, `catalog`, `namespace`, `owner_id UUID`, `visibility` |
| `view_schemas` | `view_id FK`, `schema_id`, `schema_json JSONB` |
| `view_versions` | `view_id FK`, `version_id`, `sql_text TEXT`, `change_type` |
| `view_tags` | `name UNIQUE`, `usage_count` |
| `view_stars` | `user_id UUID`, `view_id FK` |

Note: Views cross-reference users/groups from App DB by UUID without enforced FKs.

---

## Cross-Database Relationships

```
SUPABASE APP DB (5433)                    ICEBERG CATALOG DB (5432)
  users ──┬── roles                         iceberg_tables ──► S3 Parquet
          ├── user_groups ── groups          fusion_tables ── compaction_history
          ├── gists                          views ──────────────────────────┐
          ├── scheduled_jobs                   ├── view_schemas             │
          ├── bi_dashboards                    ├── view_versions            │
          └── storage_buckets                  ├── view_stars ──────────────┤
               └── namespace_overrides         └── view_group_access ──────┤
                                                                            │
                                              References users/groups ──────┘
                                              by UUID (no enforced FK)
```
