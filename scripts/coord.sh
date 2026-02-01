#!/bin/bash
# Agent Coordination Script
# Usage: ./scripts/coord.sh <command> <service> [reason]

COORD_DIR="/home/ansible/projects/catalyst/.coordination"
COMMAND=$1
SERVICE=$2
REASON=$3

STATUS_FILE="$COORD_DIR/${SERVICE}-status.json"

now() {
  date -u +"%Y-%m-%dT%H:%M:%SZ"
}

case $COMMAND in
  restart)
    # Announce a restart
    cat > "$STATUS_FILE" << EOF
{
  "status": "restarting",
  "agent": "${CLAUDE_AGENT_ID:-unknown}",
  "reason": "${REASON:-no reason given}",
  "started_at": "$(now)",
  "pid": $$
}
EOF
    echo "🔄 Announced: $SERVICE is restarting"
    echo "   Reason: $REASON"
    ;;

  ready)
    # Mark service as ready
    cat > "$STATUS_FILE" << EOF
{
  "status": "ready",
  "agent": "${CLAUDE_AGENT_ID:-unknown}",
  "ready_at": "$(now)"
}
EOF
    echo "✅ Announced: $SERVICE is ready"
    ;;

  status)
    # Check current status
    if [ -f "$STATUS_FILE" ]; then
      echo "📋 Status of $SERVICE:"
      cat "$STATUS_FILE"
    else
      echo "✅ $SERVICE: no status file (assumed ready)"
    fi
    ;;

  wait)
    # Wait for service to be ready
    echo "⏳ Waiting for $SERVICE to be ready..."
    while [ -f "$STATUS_FILE" ]; do
      STATUS=$(cat "$STATUS_FILE" 2>/dev/null | grep -o '"status": "[^"]*"' | cut -d'"' -f4)
      if [ "$STATUS" = "ready" ] || [ -z "$STATUS" ]; then
        break
      fi
      echo "   Still restarting... ($(cat "$STATUS_FILE" | grep -o '"reason": "[^"]*"' | cut -d'"' -f4))"
      sleep 2
    done
    echo "✅ $SERVICE is ready"
    ;;

  list)
    # List all status files
    echo "📋 Current coordination status:"
    for f in "$COORD_DIR"/*-status.json; do
      [ -f "$f" ] || continue
      SERVICE_NAME=$(basename "$f" -status.json)
      STATUS=$(cat "$f" 2>/dev/null | grep -o '"status": "[^"]*"' | cut -d'"' -f4)
      echo "   $SERVICE_NAME: $STATUS"
    done
    ;;

  clear)
    # Clear all status (use with caution)
    rm -f "$COORD_DIR"/*-status.json
    echo "🧹 Cleared all status files"
    ;;

  *)
    echo "Agent Coordination Script"
    echo ""
    echo "Usage: $0 <command> <service> [reason]"
    echo ""
    echo "Commands:"
    echo "  restart <service> <reason>  - Announce service restart"
    echo "  ready <service>             - Mark service as ready"
    echo "  status <service>            - Check service status"
    echo "  wait <service>              - Wait for service to be ready"
    echo "  list                        - List all service statuses"
    echo "  clear                       - Clear all status files"
    echo ""
    echo "Services: api, rust, db, ui"
    echo ""
    echo "Examples:"
    echo "  $0 restart api 'Updating auth middleware'"
    echo "  $0 ready api"
    echo "  $0 wait api"
    ;;
esac
