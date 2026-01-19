# Logs

The Logs tab provides real-time access to application logs for debugging and monitoring.

## Log Sources

### API Logs
- **File**: `/tmp/api.log`
- **Content**: FastAPI server logs, request/response info, errors
- **Format**: Uvicorn log format

### UI Logs
- **File**: `/tmp/ui.log`
- **Content**: Next.js compilation, hot reload, client errors
- **Format**: Next.js dev server output

### Workload Logs (Admin Only)
- **File**: `/tmp/workload.log`
- **Content**: User activity audit trail across all modules
- **Format**: JSON lines (one JSON object per line)

## Features

### Log Tabs
Switch between API, UI, and Workload logs using the tab buttons.

### Auto-Refresh
- Toggle auto-refresh on/off
- Refreshes every 3 seconds when enabled
- Auto-scrolls to latest entries

### Line Count
Select how many lines to display:
- 50 lines
- 100 lines (default)
- 250 lines
- 500 lines
- 1000 lines

### Manual Refresh
Click "Refresh" to fetch latest logs immediately.

### Download
Download current log view as a text file with timestamp.

## Log Level Coloring

Logs are color-coded by level:
- **Red** - ERROR, error
- **Yellow** - WARNING, UserWarning, warn
- **Gray** - DEBUG, debug
- **Green** - INFO (default)

## Workload Log Format

Each workload entry contains:
```json
{
  "timestamp": "2026-01-17T06:05:02.691546Z",
  "user_id": "ca109222-c266-44f4-a4b6-6df495e5312f",
  "user_email": "chris@splittingatom.com",
  "user_role": "admin",
  "module": "Query",
  "action": "executed SQL query",
  "details": {
    "sql": "SELECT * FROM sales.raw.orders",
    "rows_returned": 5
  }
}
```

### Tracked Modules
- **Ingestion** - File uploads, CSV/JSON/Parquet ingestion, bulk imports
- **Query** - SQL queries, table queries
- **Wrangling** - Session starts, save operations
- **Notebook** - Code execution, JupyterLab start/stop

## API Endpoints

### Get Logs
```
GET /logs?lines=100&source=api
GET /logs?lines=100&source=ui
```

Parameters:
- `lines` - Number of lines to return (max 1000)
- `source` - Log source: `api` or `ui`

Response:
```json
{
  "lines": [
    "INFO: 192.168.1.200:54321 - \"GET /health HTTP/1.1\" 200 OK",
    "INFO: 192.168.1.200:54321 - \"GET /tables HTTP/1.1\" 200 OK"
  ],
  "count": 2,
  "source": "api"
}
```

### Get Workload Logs (Admin Only)
```
GET /logs/workload?lines=100
```

Response:
```json
{
  "lines": [
    {
      "timestamp": "2026-01-17T06:05:02Z",
      "user_email": "admin@example.com",
      "module": "Query",
      "action": "executed SQL query"
    }
  ],
  "count": 1,
  "source": "workload"
}
```

## UI Components

- `ui/components/logs/logs-tab.tsx` - Log viewer with tabs

## Command Line Access

View logs directly from the terminal:

```bash
# Watch API logs
tail -f /tmp/api.log

# Watch UI logs
tail -f /tmp/ui.log

# Watch workload logs
tail -f /tmp/workload.log

# Last 100 lines of API logs
tail -100 /tmp/api.log

# Search for errors
grep -i error /tmp/api.log

# Parse workload logs with jq
cat /tmp/workload.log | jq '.module'
```

## Common Log Patterns

### API Startup
```
INFO:     Started server process [12345]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:8000
```

### Request Logs
```
INFO:     192.168.1.200:54321 - "GET /health HTTP/1.1" 200 OK
INFO:     192.168.1.200:54321 - "POST /query/sql HTTP/1.1" 200 OK
```

### UI Compilation
```
 ✓ Compiled / in 3.6s (949 modules)
 GET / 200 in 4118ms
```

### Errors
```
ERROR:    Exception in ASGI application
ValueError: Out of range float values are not JSON compliant: nan
```

## Troubleshooting

### No Logs Appearing
1. Check if services are running
2. Verify log file exists: `ls -la /tmp/*.log`
3. Check file permissions

### Logs Not Updating
1. Disable and re-enable auto-refresh
2. Click manual Refresh button
3. Check if service is still running

### Large Log Files
Log files can grow large over time. To clear:
```bash
> /tmp/api.log  # Truncate API log
> /tmp/ui.log   # Truncate UI log
> /tmp/workload.log  # Truncate workload log
```
