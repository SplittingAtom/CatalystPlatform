#!/usr/bin/env bash
# Set up MinIO for the S3 drop-zone (docs/ingestion/dropzone.md). Safe to repeat.
#
#   INGESTION_DROPZONE_SECRET=... scripts/ops/setup-dropzone.sh ALIAS API_URL [--restart]
#
# ALIAS is an `mc alias` with admin rights. Creates the bucket, the webhook target,
# the notification on landing/ and a 30-day expiry on processed/. failed/ is kept.
#
# MinIO loads a new or changed webhook target only when it restarts, which interrupts
# everything that uses it. The script restarts it only with --restart; pass that too
# after changing the secret or the URL. Without it, a first run stops there and says so.
set -euo pipefail

usage() { sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
[[ $# -ge 2 && $# -le 3 && ( $# -eq 2 || $3 == --restart ) ]] || usage
ALIAS=$1 API_URL=${2%/} RESTART=${3:-}
BUCKET=${INGESTION_DROPZONE_BUCKET:-catalyst-landing}
SECRET=${INGESTION_DROPZONE_SECRET:?set it to the value in the catalyst-dropzone Secret}
MC=${MC:-mc}
ARN=arn:minio:sqs::CATALYST:webhook
# Both become part of a MinIO setting.
[[ $SECRET =~ ^[A-Za-z0-9._~+/=-]{16,}$ ]] || { echo "The secret must be 16 or more characters of A-Z a-z 0-9 . _ ~ + / = -" >&2; exit 2; }
[[ $API_URL =~ ^https?://[A-Za-z0-9.:/_-]+$ ]] || usage

target_loaded() { "$MC" admin info "$ALIAS" --json | grep -qF "$ARN"; }

"$MC" mb --ignore-existing "$ALIAS/$BUCKET"

# Not `config import`: that replaces the server's WHOLE configuration. `config set`
# puts the secret in this machine's process list for a moment. MinIO connects to the
# URL here, so the API has to be up.
"$MC" admin config set "$ALIAS" notify_webhook:CATALYST \
  "endpoint=$API_URL/ingest/events/s3" "auth_token=$SECRET" >/dev/null
echo "Webhook target saved."

if [[ -n $RESTART ]]; then
  "$MC" admin service restart "$ALIAS" --wait --json >/dev/null
  for _ in $(seq 30); do target_loaded && break; sleep 1; done
fi
if ! target_loaded; then
  echo "MinIO has not loaded the webhook target. Run this again with --restart," >&2
  echo "or restart MinIO yourself and run it again." >&2
  exit 1
fi

"$MC" event add --ignore-existing "$ALIAS/$BUCKET" "$ARN" --event put --prefix landing/

if "$MC" ilm rule ls "$ALIAS/$BUCKET" --json 2>/dev/null | grep -q '"processed/"'; then
  echo "processed/ already has a lifecycle rule; left as it is."
else
  "$MC" ilm rule add "$ALIAS/$BUCKET" --prefix processed/ --expire-days 30
fi
echo "Drop-zone ready: $ALIAS/$BUCKET -> $API_URL/ingest/events/s3"
