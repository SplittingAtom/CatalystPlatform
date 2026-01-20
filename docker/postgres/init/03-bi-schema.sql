-- BI Module Schema for Catalyst Data Platform
-- Business Intelligence dashboards and charts

-- ============================================================================
-- DASHBOARDS TABLE
-- Main dashboard metadata
-- ============================================================================

CREATE TABLE IF NOT EXISTS bi_dashboards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    owner_id VARCHAR(255) NOT NULL DEFAULT 'anon',  -- Anonymous session ID (anon:{uuid})
    layout JSONB NOT NULL DEFAULT '[]',             -- Grid layout configuration
    settings JSONB NOT NULL DEFAULT '{}',           -- Dashboard settings (refresh, theme, etc.)
    global_filters JSONB NOT NULL DEFAULT '[]',     -- Global filter configurations
    is_template BOOLEAN DEFAULT FALSE,              -- Whether this is a template
    template_id UUID REFERENCES bi_dashboards(id),  -- Source template if cloned
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT valid_name CHECK (char_length(name) >= 1 AND char_length(name) <= 255)
);

-- Indexes for dashboards
CREATE INDEX IF NOT EXISTS idx_bi_dashboards_owner ON bi_dashboards(owner_id);
CREATE INDEX IF NOT EXISTS idx_bi_dashboards_template ON bi_dashboards(is_template) WHERE is_template = TRUE;
CREATE INDEX IF NOT EXISTS idx_bi_dashboards_updated ON bi_dashboards(updated_at DESC);

-- ============================================================================
-- DASHBOARD VERSIONS TABLE
-- Version history for dashboards (like config_history)
-- ============================================================================

CREATE TABLE IF NOT EXISTS bi_dashboard_versions (
    id SERIAL PRIMARY KEY,
    dashboard_id UUID NOT NULL REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    layout JSONB NOT NULL,
    settings JSONB NOT NULL,
    global_filters JSONB NOT NULL,
    change_type VARCHAR(20) NOT NULL CHECK (change_type IN ('create', 'update', 'restore')),
    changed_by VARCHAR(255) DEFAULT 'system',
    changed_at TIMESTAMPTZ DEFAULT NOW(),
    change_reason TEXT,
    previous_layout JSONB,
    previous_settings JSONB
);

-- Indexes for dashboard versions
CREATE INDEX IF NOT EXISTS idx_bi_dashboard_versions_dashboard ON bi_dashboard_versions(dashboard_id);
CREATE INDEX IF NOT EXISTS idx_bi_dashboard_versions_version ON bi_dashboard_versions(dashboard_id, version DESC);

-- ============================================================================
-- CHARTS TABLE
-- Chart definitions with JSONB configs
-- ============================================================================

CREATE TABLE IF NOT EXISTS bi_charts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dashboard_id UUID NOT NULL REFERENCES bi_dashboards(id) ON DELETE CASCADE,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    chart_type VARCHAR(50) NOT NULL,  -- bar, line, area, pie, donut, scatter, gauge, kpi, treemap, table
    data_source JSONB NOT NULL,       -- SQL query or visual builder config
    chart_config JSONB NOT NULL DEFAULT '{}',  -- Axes, colors, labels, legend config
    layout_config JSONB NOT NULL DEFAULT '{"x": 0, "y": 0, "w": 6, "h": 4}',  -- Grid position
    filters JSONB NOT NULL DEFAULT '[]',       -- Chart-specific filters
    drill_down JSONB,                 -- Drill-down configuration (optional)
    cache_ttl INTEGER DEFAULT 60,     -- Cache TTL in seconds
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW(),

    CONSTRAINT valid_chart_type CHECK (chart_type IN (
        'bar', 'line', 'area', 'pie', 'donut', 'scatter',
        'gauge', 'kpi', 'treemap', 'table'
    ))
);

-- Indexes for charts
CREATE INDEX IF NOT EXISTS idx_bi_charts_dashboard ON bi_charts(dashboard_id);
CREATE INDEX IF NOT EXISTS idx_bi_charts_type ON bi_charts(chart_type);

-- ============================================================================
-- TEMPLATES TABLE (for pre-built templates)
-- ============================================================================

CREATE TABLE IF NOT EXISTS bi_templates (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    description TEXT,
    category VARCHAR(100) NOT NULL DEFAULT 'general',
    thumbnail_url TEXT,
    dashboard_config JSONB NOT NULL,  -- Full dashboard definition including charts
    tags TEXT[] DEFAULT '{}',
    is_active BOOLEAN DEFAULT TRUE,
    usage_count INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Indexes for templates
CREATE INDEX IF NOT EXISTS idx_bi_templates_category ON bi_templates(category);
CREATE INDEX IF NOT EXISTS idx_bi_templates_active ON bi_templates(is_active) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_bi_templates_tags ON bi_templates USING GIN(tags);

-- ============================================================================
-- TRIGGERS
-- ============================================================================

-- Apply update timestamp trigger to bi_dashboards
DROP TRIGGER IF EXISTS trigger_bi_dashboards_updated_at ON bi_dashboards;
CREATE TRIGGER trigger_bi_dashboards_updated_at
    BEFORE UPDATE ON bi_dashboards
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Apply update timestamp trigger to bi_charts
DROP TRIGGER IF EXISTS trigger_bi_charts_updated_at ON bi_charts;
CREATE TRIGGER trigger_bi_charts_updated_at
    BEFORE UPDATE ON bi_charts
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- Apply update timestamp trigger to bi_templates
DROP TRIGGER IF EXISTS trigger_bi_templates_updated_at ON bi_templates;
CREATE TRIGGER trigger_bi_templates_updated_at
    BEFORE UPDATE ON bi_templates
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();

-- ============================================================================
-- HELPER FUNCTIONS
-- ============================================================================

-- Function to increment dashboard version on update
CREATE OR REPLACE FUNCTION increment_dashboard_version()
RETURNS TRIGGER AS $$
BEGIN
    NEW.version = OLD.version + 1;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_bi_dashboards_version ON bi_dashboards;
CREATE TRIGGER trigger_bi_dashboards_version
    BEFORE UPDATE ON bi_dashboards
    FOR EACH ROW
    WHEN (OLD.layout IS DISTINCT FROM NEW.layout OR
          OLD.settings IS DISTINCT FROM NEW.settings OR
          OLD.global_filters IS DISTINCT FROM NEW.global_filters)
    EXECUTE FUNCTION increment_dashboard_version();

-- Function to increment chart version on update
CREATE OR REPLACE FUNCTION increment_chart_version()
RETURNS TRIGGER AS $$
BEGIN
    NEW.version = OLD.version + 1;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trigger_bi_charts_version ON bi_charts;
CREATE TRIGGER trigger_bi_charts_version
    BEFORE UPDATE ON bi_charts
    FOR EACH ROW
    WHEN (OLD.data_source IS DISTINCT FROM NEW.data_source OR
          OLD.chart_config IS DISTINCT FROM NEW.chart_config OR
          OLD.filters IS DISTINCT FROM NEW.filters)
    EXECUTE FUNCTION increment_chart_version();

-- Function to increment template usage
CREATE OR REPLACE FUNCTION increment_template_usage(p_template_id UUID)
RETURNS VOID AS $$
BEGIN
    UPDATE bi_templates
    SET usage_count = usage_count + 1
    WHERE id = p_template_id;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- SEED DATA: Default Templates
-- ============================================================================

INSERT INTO bi_templates (id, name, description, category, dashboard_config, tags)
VALUES
    (
        'b0000001-0000-0000-0000-000000000001'::UUID,
        'Blank Dashboard',
        'Start with an empty canvas',
        'starter',
        '{"charts": [], "settings": {"refreshInterval": 0, "theme": "system"}}',
        ARRAY['starter', 'blank']
    ),
    (
        'b0000001-0000-0000-0000-000000000002'::UUID,
        'Sales Overview',
        'Track sales metrics with KPIs, trends, and breakdowns',
        'business',
        '{
            "charts": [
                {"type": "kpi", "name": "Total Revenue", "position": {"x": 0, "y": 0, "w": 3, "h": 2}},
                {"type": "kpi", "name": "Orders", "position": {"x": 3, "y": 0, "w": 3, "h": 2}},
                {"type": "kpi", "name": "Avg Order Value", "position": {"x": 6, "y": 0, "w": 3, "h": 2}},
                {"type": "kpi", "name": "Growth %", "position": {"x": 9, "y": 0, "w": 3, "h": 2}},
                {"type": "line", "name": "Revenue Trend", "position": {"x": 0, "y": 2, "w": 8, "h": 4}},
                {"type": "pie", "name": "Sales by Region", "position": {"x": 8, "y": 2, "w": 4, "h": 4}}
            ],
            "settings": {"refreshInterval": 300, "theme": "system"}
        }',
        ARRAY['sales', 'business', 'kpi']
    ),
    (
        'b0000001-0000-0000-0000-000000000003'::UUID,
        'Data Quality Monitor',
        'Monitor data quality metrics and issues',
        'data',
        '{
            "charts": [
                {"type": "gauge", "name": "Overall Quality Score", "position": {"x": 0, "y": 0, "w": 4, "h": 3}},
                {"type": "bar", "name": "Issues by Type", "position": {"x": 4, "y": 0, "w": 4, "h": 3}},
                {"type": "table", "name": "Recent Issues", "position": {"x": 8, "y": 0, "w": 4, "h": 3}},
                {"type": "line", "name": "Quality Trend", "position": {"x": 0, "y": 3, "w": 12, "h": 3}}
            ],
            "settings": {"refreshInterval": 60, "theme": "system"}
        }',
        ARRAY['data', 'quality', 'monitoring']
    )
ON CONFLICT (id) DO NOTHING;

-- ============================================================================
-- COMMENTS
-- ============================================================================

COMMENT ON TABLE bi_dashboards IS 'BI dashboard definitions with layout and settings';
COMMENT ON TABLE bi_dashboard_versions IS 'Version history for dashboard changes';
COMMENT ON TABLE bi_charts IS 'Chart definitions within dashboards';
COMMENT ON TABLE bi_templates IS 'Pre-built dashboard templates';

COMMENT ON COLUMN bi_dashboards.owner_id IS 'Anonymous session ID in format anon:{uuid}';
COMMENT ON COLUMN bi_dashboards.layout IS 'Array of grid positions for charts';
COMMENT ON COLUMN bi_dashboards.global_filters IS 'Filters that apply to all charts';
COMMENT ON COLUMN bi_charts.data_source IS 'SQL query string or visual builder JSON config';
COMMENT ON COLUMN bi_charts.chart_config IS 'ECharts-compatible configuration options';
COMMENT ON COLUMN bi_charts.layout_config IS 'Grid position: {x, y, w, h}';
COMMENT ON COLUMN bi_templates.dashboard_config IS 'Complete dashboard definition for cloning';
