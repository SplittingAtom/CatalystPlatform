-- Domain Modeling Module Schema
-- Creates tables for the semantic layer (Business Entities, Metrics, Views generation)

-- Feature flag
INSERT INTO public.feature_flags (flag_key, enabled, description)
VALUES ('domain_modeling_enabled', true, 'Enable Domain Modeling semantic layer module')
ON CONFLICT (flag_key) DO UPDATE SET enabled = true;

-- ============================================================================
-- Domains (Container for Business Entities)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.domains (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(128) NOT NULL,              -- internal identifier (lowercase)
    namespace VARCHAR(128) NOT NULL,         -- namespace for generated views
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    catalog VARCHAR(128) NOT NULL,           -- parent catalog (entities can only reference tables from this catalog)
    owner_id UUID NOT NULL REFERENCES public.users(id),
    visibility VARCHAR(20) DEFAULT 'private' CHECK (visibility IN ('private', 'group', 'public')),
    status VARCHAR(20) DEFAULT 'draft' CHECK (status IN ('draft', 'published', 'archived')),
    version INTEGER DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(catalog, namespace)               -- one domain per catalog.namespace
);

COMMENT ON TABLE public.domains IS 'Semantic layer domains containing business entities';
COMMENT ON COLUMN public.domains.namespace IS 'Namespace name where generated views will be created (e.g., analytics, reporting)';
COMMENT ON COLUMN public.domains.catalog IS 'Parent catalog - entities can only reference tables from this catalog';

-- ============================================================================
-- Domain Entities (Business concepts like Customer, Order, Product)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.domain_entities (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES public.domains(id) ON DELETE CASCADE,
    name VARCHAR(128) NOT NULL,              -- entity name (lowercase)
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    icon VARCHAR(50),                        -- icon identifier for UI
    color VARCHAR(7),                        -- hex color for visual distinction
    primary_table_id UUID,                   -- set after table links created
    position_x FLOAT DEFAULT 0,              -- canvas position for UI
    position_y FLOAT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(domain_id, name)
);

COMMENT ON TABLE public.domain_entities IS 'Business entities representing logical concepts (Customer, Order, etc.)';
COMMENT ON COLUMN public.domain_entities.primary_table_id IS 'The anchor table for this entity';

-- ============================================================================
-- Entity Table Links (Links physical tables to business entities)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.entity_table_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES public.domain_entities(id) ON DELETE CASCADE,
    table_identifier VARCHAR(512) NOT NULL,  -- catalog.namespace.table
    alias VARCHAR(64) NOT NULL,              -- short name for use in formulas
    role VARCHAR(20) DEFAULT 'dimension' CHECK (role IN ('primary', 'dimension', 'fact', 'bridge')),
    primary_key JSONB NOT NULL DEFAULT '[]', -- ["column1", "column2"]
    position_x FLOAT DEFAULT 0,              -- canvas position relative to entity
    position_y FLOAT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, alias)
);

COMMENT ON TABLE public.entity_table_links IS 'Links between business entities and physical Iceberg tables';
COMMENT ON COLUMN public.entity_table_links.table_identifier IS 'Full table path (catalog.namespace.table)';
COMMENT ON COLUMN public.entity_table_links.role IS 'Table role: primary (anchor), dimension, fact, or bridge';

-- ============================================================================
-- Entity Table Relationships (How linked tables join together)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.entity_table_relationships (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES public.domain_entities(id) ON DELETE CASCADE,
    source_table_id UUID NOT NULL REFERENCES public.entity_table_links(id) ON DELETE CASCADE,
    target_table_id UUID NOT NULL REFERENCES public.entity_table_links(id) ON DELETE CASCADE,
    source_columns JSONB NOT NULL DEFAULT '[]', -- ["customer_id"]
    target_columns JSONB NOT NULL DEFAULT '[]', -- ["id"]
    join_type VARCHAR(10) DEFAULT 'left' CHECK (join_type IN ('inner', 'left', 'right', 'full')),
    cardinality VARCHAR(20) DEFAULT 'many_to_one' CHECK (cardinality IN ('one_to_one', 'one_to_many', 'many_to_one', 'many_to_many')),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

COMMENT ON TABLE public.entity_table_relationships IS 'Relationships between linked tables within an entity';

-- ============================================================================
-- Entity Fields (Columns exposed on entities)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.entity_fields (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES public.domain_entities(id) ON DELETE CASCADE,
    name VARCHAR(128) NOT NULL,              -- field name exposed to users
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    source_table_id UUID REFERENCES public.entity_table_links(id) ON DELETE CASCADE,  -- nullable for computed fields
    source_column VARCHAR(128),              -- physical column name (nullable for computed fields)
    expression TEXT,                         -- SQL expression for computed fields (e.g., "CONCAT(orders.first_name, ' ', orders.last_name)")
    data_type VARCHAR(50) NOT NULL,          -- Iceberg type
    is_dimension BOOLEAN DEFAULT false,      -- groupable field
    is_visible BOOLEAN DEFAULT true,         -- hidden fields for internal use
    format VARCHAR(50),                      -- display format (currency, percentage, date)
    sort_order INTEGER DEFAULT 0,            -- display order in UI
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, name),
    -- Either source_column or expression must be set
    CONSTRAINT field_has_source CHECK (source_column IS NOT NULL OR expression IS NOT NULL)
);

COMMENT ON TABLE public.entity_fields IS 'Fields exposed on business entities, mapped from underlying table columns or computed via expressions';
COMMENT ON COLUMN public.entity_fields.expression IS 'SQL expression for computed fields (e.g., CONCAT(alias.col1, alias.col2))';

-- ============================================================================
-- Entity Metrics (Composable measures)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.entity_metrics (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_id UUID NOT NULL REFERENCES public.domain_entities(id) ON DELETE CASCADE,
    name VARCHAR(128) NOT NULL,              -- metric identifier (lowercase)
    display_name VARCHAR(256) NOT NULL,
    description TEXT,
    expression TEXT NOT NULL,                -- SQL expression or formula DSL
    data_type VARCHAR(50) DEFAULT 'double',  -- result type
    format VARCHAR(50),                      -- display format (currency, percentage, number)
    aggregation VARCHAR(20) DEFAULT 'sum' CHECK (aggregation IN ('sum', 'avg', 'count', 'min', 'max', 'none')),
    is_additive BOOLEAN DEFAULT true,        -- can be summed across dimensions
    filters JSONB,                           -- default filters applied
    depends_on UUID[] DEFAULT '{}',          -- references to other metrics
    sort_order INTEGER DEFAULT 0,            -- display order in UI
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, name)
);

COMMENT ON TABLE public.entity_metrics IS 'Composable metrics attached to business entities';
COMMENT ON COLUMN public.entity_metrics.expression IS 'Metric expression: SUM(alias.column), ${other_metric}, etc.';
COMMENT ON COLUMN public.entity_metrics.depends_on IS 'Array of metric IDs this metric references';

-- ============================================================================
-- Domain Generated Views (Tracking generated Iceberg views)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.domain_generated_views (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES public.domains(id) ON DELETE CASCADE,
    entity_id UUID NOT NULL REFERENCES public.domain_entities(id) ON DELETE CASCADE,
    view_identifier VARCHAR(512) NOT NULL,   -- catalog.namespace.view
    generated_sql TEXT NOT NULL,             -- the SQL used to create the view
    schema JSONB NOT NULL,                   -- view schema definition
    version INTEGER NOT NULL,                -- domain version when generated
    generated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(entity_id, version)
);

COMMENT ON TABLE public.domain_generated_views IS 'Tracks generated Iceberg views from domain entities';

-- ============================================================================
-- Domain Versions (Version history for rollback)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.domain_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES public.domains(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    snapshot JSONB NOT NULL,                 -- full domain state
    change_type VARCHAR(20) NOT NULL CHECK (change_type IN ('create', 'update', 'publish', 'rollback')),
    change_reason TEXT,
    created_by UUID NOT NULL REFERENCES public.users(id),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(domain_id, version)
);

COMMENT ON TABLE public.domain_versions IS 'Version history for domain rollback capability';

-- ============================================================================
-- Domain Group Access (For group visibility)
-- ============================================================================

CREATE TABLE IF NOT EXISTS public.domain_group_access (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    domain_id UUID NOT NULL REFERENCES public.domains(id) ON DELETE CASCADE,
    group_id UUID NOT NULL REFERENCES public.groups(id) ON DELETE CASCADE,
    granted_by UUID REFERENCES public.users(id),
    granted_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(domain_id, group_id)
);

COMMENT ON TABLE public.domain_group_access IS 'Group access permissions for domains';

-- ============================================================================
-- Indexes
-- ============================================================================

CREATE INDEX IF NOT EXISTS idx_domains_catalog ON public.domains(catalog);
CREATE INDEX IF NOT EXISTS idx_domains_owner ON public.domains(owner_id);
CREATE INDEX IF NOT EXISTS idx_domains_status ON public.domains(status);
CREATE INDEX IF NOT EXISTS idx_domains_visibility ON public.domains(visibility);

CREATE INDEX IF NOT EXISTS idx_entities_domain ON public.domain_entities(domain_id);
CREATE INDEX IF NOT EXISTS idx_entities_primary_table ON public.domain_entities(primary_table_id);

CREATE INDEX IF NOT EXISTS idx_table_links_entity ON public.entity_table_links(entity_id);
CREATE INDEX IF NOT EXISTS idx_table_links_identifier ON public.entity_table_links(table_identifier);

CREATE INDEX IF NOT EXISTS idx_relationships_entity ON public.entity_table_relationships(entity_id);
CREATE INDEX IF NOT EXISTS idx_relationships_source ON public.entity_table_relationships(source_table_id);
CREATE INDEX IF NOT EXISTS idx_relationships_target ON public.entity_table_relationships(target_table_id);

CREATE INDEX IF NOT EXISTS idx_fields_entity ON public.entity_fields(entity_id);
CREATE INDEX IF NOT EXISTS idx_fields_source_table ON public.entity_fields(source_table_id);

CREATE INDEX IF NOT EXISTS idx_metrics_entity ON public.entity_metrics(entity_id);

CREATE INDEX IF NOT EXISTS idx_generated_views_domain ON public.domain_generated_views(domain_id);
CREATE INDEX IF NOT EXISTS idx_generated_views_entity ON public.domain_generated_views(entity_id);

CREATE INDEX IF NOT EXISTS idx_domain_versions_domain ON public.domain_versions(domain_id);

CREATE INDEX IF NOT EXISTS idx_domain_group_access_domain ON public.domain_group_access(domain_id);
CREATE INDEX IF NOT EXISTS idx_domain_group_access_group ON public.domain_group_access(group_id);

-- ============================================================================
-- Full-text search index for domains
-- ============================================================================

CREATE INDEX IF NOT EXISTS idx_domains_search ON public.domains
USING gin(to_tsvector('english', coalesce(name, '') || ' ' || coalesce(display_name, '') || ' ' || coalesce(description, '')));

-- ============================================================================
-- Updated_at trigger function (reuse if exists, otherwise create)
-- ============================================================================

CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ language 'plpgsql';

-- Apply triggers
DROP TRIGGER IF EXISTS update_domains_updated_at ON public.domains;
CREATE TRIGGER update_domains_updated_at
    BEFORE UPDATE ON public.domains
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

DROP TRIGGER IF EXISTS update_domain_entities_updated_at ON public.domain_entities;
CREATE TRIGGER update_domain_entities_updated_at
    BEFORE UPDATE ON public.domain_entities
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

DROP TRIGGER IF EXISTS update_entity_metrics_updated_at ON public.entity_metrics;
CREATE TRIGGER update_entity_metrics_updated_at
    BEFORE UPDATE ON public.entity_metrics
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();
