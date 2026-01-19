#!/bin/bash
# Start both Catalyst API and UI servers in background

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

echo "Starting Catalyst Data Platform..."
echo "=================================="

# Start API server in background
echo "Starting API server..."
cd "$PROJECT_DIR"
export POLARS_RTCOMPAT=1
python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000 > /tmp/api.log 2>&1 &
API_PID=$!
echo "API server started (PID: $API_PID)"
echo "API logs: /tmp/api.log"

# Wait for API to be ready
echo "Waiting for API to be ready..."
sleep 2

# Start UI server in background
echo "Starting UI server..."
cd "$PROJECT_DIR/ui"
npm run dev > /tmp/ui.log 2>&1 &
UI_PID=$!
echo "UI server started (PID: $UI_PID)"
echo "UI logs: /tmp/ui.log"

echo ""
echo "=================================="
echo "Catalyst Data Platform is running!"
echo "=================================="
echo ""
echo "Access points:"
echo "  - UI:       http://192.168.1.18:3000"
echo "  - API:      http://192.168.1.18:8000"
echo "  - API Docs: http://192.168.1.18:8000/docs"
echo ""
echo "Process IDs:"
echo "  - API: $API_PID"
echo "  - UI:  $UI_PID"
echo ""
echo "To stop: kill $API_PID $UI_PID"
echo "To view logs: tail -f /tmp/api.log /tmp/ui.log"
