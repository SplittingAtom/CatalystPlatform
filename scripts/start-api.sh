#!/bin/bash
# Start the Catalyst API server

cd /home/ansible/projects/catalyst

# Required for CPU compatibility on some systems
export POLARS_RTCOMPAT=1

echo "Starting Catalyst API server on http://0.0.0.0:8000..."
python3 -m uvicorn api.main:app --host 0.0.0.0 --port 8000
