#!/bin/bash
# Entrypoint for the Catalyst terminal container.
# Loads secrets from files (not environment variables) and starts ttyd.

# Load ANTHROPIC_API_KEY from secret file if it exists
if [ -f /run/secrets/anthropic_api_key ]; then
    export ANTHROPIC_API_KEY="$(cat /run/secrets/anthropic_api_key)"
fi

# Start ttyd with --once so each WebSocket connection gets its own shell
exec ttyd \
    --writable \
    --once \
    --port 7681 \
    --interface 0.0.0.0 \
    bash -l
