#!/bin/bash
# Catalyst API Server Startup Script
# Loads environment variables from .env and starts the API server

cd "$(dirname "$0")"

# Load environment variables from .env
if [ -f .env ]; then
    echo "Loading environment variables from .env..."
    export $(grep -v '^#' .env | grep -v '^$' | xargs)
    echo "✓ Environment variables loaded"
else
    echo "Warning: .env file not found"
fi

# Start the API server
echo "Starting Catalyst API server..."
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app \
    --host 0.0.0.0 \
    --port 8000 \
    --workers 2 \
    > /tmp/api.log 2>&1 &

API_PID=$!
echo "✓ API server started with PID: $API_PID"
echo "  Logs: tail -f /tmp/api.log"
echo "  URL: http://192.168.1.18:8000"
