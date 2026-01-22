# Business Intelligence (Insights) Module

The Insights module provides a drag-and-drop dashboard builder for creating data visualizations from saved SQL queries.

## Overview

Create interactive dashboards by:
1. Dragging chart types onto a canvas
2. Dropping saved SQL queries onto charts
3. Charts auto-configure and render immediately

## Getting Started

### Creating a Dashboard

1. Navigate to **Insights** tab
2. Click **New Dashboard**
3. Enter a name and optional description
4. Click **Create**

### Adding Charts

The dashboard editor has three panels:

```
┌─────────────────┬────────────────────────────┬──────────────────┐
│   Left Sidebar  │         Canvas             │ Properties Panel │
│                 │                            │                  │
│ [Visualizations]│    ┌──────────────────┐    │ Chart Config     │
│   Bar Chart     │    │   Your Chart     │    │                  │
│   Line Chart    │    │                  │    │ X-Axis: [field]  │
│                 │    └──────────────────┘    │ Y-Axis: [field]  │
│ [Saved Queries] │                            │                  │
│   Query 1       │                            │ [Apply Changes]  │
│   Query 2       │                            │                  │
└─────────────────┴────────────────────────────┴──────────────────┘
```

#### Step 1: Add a Chart Type

Drag a visualization type (Bar Chart or Line Chart) from the **Visualizations** palette onto the canvas.

#### Step 2: Attach a SQL Query

Drag a saved SQL query from the **Saved Queries** palette and drop it onto the chart.

The chart will automatically:
- Set its name to the query title
- Configure X-axis to the first column
- Configure Y-axis to the first numeric column
- Execute and render the visualization

#### Step 3: Customize (Optional)

Click on a chart to select it. The properties panel allows you to:

| Option | Description |
|--------|-------------|
| **X-Axis** | Select which column to use for categories |
| **Y-Axis** | Select which column(s) to use for values |
| **Additional Series** | Add more columns to the chart |
| **Chart Title** | Override the default title |
| **Show Legend** | Toggle legend visibility |
| **Stacked** (Bar) | Stack bars on top of each other |
| **Smooth Lines** (Line) | Use curved lines instead of straight |

Click **Apply Changes** to update the chart after manual modifications.

## Chart Types

### Bar Chart

Best for comparing values across categories.

**Example SQL:**
```sql
SELECT department, SUM(sales) as total_sales
FROM sales_data
GROUP BY department
```

### Line Chart

Best for showing trends over time.

**Example SQL:**
```sql
SELECT date, revenue
FROM daily_metrics
ORDER BY date
```

## Saved Queries Integration

Charts can use any SQL query saved in the Gists module with `language: sql`.

### Creating a SQL Query for Charts

1. Go to the **Query** tab
2. Write your SQL query
3. Click **Save** and select "SQL" as the language
4. The query appears in the Insights sidebar

### Query Requirements

For best results, queries should return:
- **X-axis column**: Categories, dates, or labels (first column)
- **Y-axis column(s)**: Numeric values for plotting

## API Endpoints

### Dashboards

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/bi/dashboards` | GET | List all dashboards |
| `/bi/dashboards` | POST | Create a dashboard |
| `/bi/dashboards/{id}` | GET | Get dashboard details |
| `/bi/dashboards/{id}` | PUT | Update dashboard |
| `/bi/dashboards/{id}` | DELETE | Delete dashboard |
| `/bi/dashboards/{id}/duplicate` | POST | Duplicate dashboard |

### Charts

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/bi/dashboards/{id}/charts` | GET | List charts in dashboard |
| `/bi/dashboards/{id}/charts/quick` | POST | Create empty chart |
| `/bi/charts/{id}` | GET | Get chart details |
| `/bi/charts/{id}` | PUT | Update chart |
| `/bi/charts/{id}` | DELETE | Delete chart |
| `/bi/charts/{id}/attach-gist` | POST | Attach SQL gist to chart |
| `/bi/charts/{id}/schema` | GET | Get column schema for mapping |
| `/bi/charts/{id}/execute` | POST | Execute chart query |

### Attach Gist Request

```json
POST /bi/charts/{chart_id}/attach-gist
{
  "gist_id": "uuid-of-sql-gist",
  "version": null  // null = latest version
}
```

**Response:**
```json
{
  "chart_id": "...",
  "gist_id": "...",
  "gist_title": "Monthly Sales",
  "gist_version": 1,
  "schema": [
    {"name": "month", "type": "VARCHAR"},
    {"name": "revenue", "type": "DOUBLE"}
  ],
  "sample_data": {...},
  "row_count": 12
}
```

### Schema Response

```json
GET /bi/charts/{chart_id}/schema
{
  "chart_id": "...",
  "schema": [...],
  "numeric_columns": ["revenue", "cost", "profit"],
  "category_columns": ["month", "department", "revenue", "cost"],
  "date_columns": ["created_at"]
}
```

Note: Numeric columns also appear in `category_columns` since they can be used as X-axis labels (e.g., year, ID).

## Data Source Types

Charts support three data source types:

### SQL Data Source
Direct SQL query embedded in the chart.
```json
{
  "type": "sql",
  "sql": "SELECT * FROM table LIMIT 100"
}
```

### Gist Data Source
Reference to a saved SQL gist (recommended).
```json
{
  "type": "gist",
  "gist_id": "uuid",
  "gist_version": null,
  "resolved_sql": "SELECT * FROM table"
}
```

### Visual Data Source
Query built from visual configuration (advanced).
```json
{
  "type": "visual",
  "table": "sales",
  "columns": ["month", "revenue"],
  "filters": [...]
}
```

## Dashboard Settings

Access via the menu button (⋮) in the dashboard header:

- **Settings**: Edit name, description
- **Version History**: View and restore previous versions

## Tips

1. **Start with saved queries**: Create and test your SQL in the Query tab first, then save it for use in charts.

2. **Use descriptive query names**: The query title becomes the default chart name.

3. **Order matters**: The first column becomes X-axis, first numeric column becomes Y-axis.

4. **Refresh data**: Click the refresh button on a chart to re-execute the query.

5. **Multiple series**: Select additional numeric columns in the properties panel to create multi-series charts.
