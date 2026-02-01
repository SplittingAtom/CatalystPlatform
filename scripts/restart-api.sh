#!/bin/bash
# Coordinated API restart script
# Usage: ./scripts/restart-api.sh [reason] [port]

REASON="${1:-routine restart}"
PORT="${2:-8000}"
SCRIPT_DIR="$(dirname "$0")"

echo "🔄 Coordinated API restart on port $PORT"
echo "   Reason: $REASON"
echo ""

# 1. Announce restart
"$SCRIPT_DIR/coord.sh" restart api "$REASON"

# 2. Kill existing API on this port
echo "⏹️  Stopping existing API..."
pkill -f "uvicorn api.main:app.*--port $PORT" 2>/dev/null || true
sleep 1

# 3. Start new API
echo "▶️  Starting API on port $PORT..."
cd /home/ansible/projects/catalyst
POLARS_RTCOMPAT=1 python3 -m uvicorn api.main:app \
  --host 0.0.0.0 --port "$PORT" > "/tmp/api-${PORT}.log" 2>&1 &

# 4. Wait for API to be ready
echo "⏳ Waiting for API to accept connections..."
for i in {1..30}; do
  if curl -s "http://localhost:$PORT/health" > /dev/null 2>&1; then
    echo "✅ API is ready on port $PORT"
    "$SCRIPT_DIR/coord.sh" ready api
    echo ""
    echo "📋 Logs: tail -f /tmp/api-${PORT}.log"
    exit 0
  fi
  sleep 1
done

echo "❌ API failed to start within 30 seconds"
echo "   Check logs: /tmp/api-${PORT}.log"
"$SCRIPT_DIR/coord.sh" ready api  # Clear status anyway
exit 1
