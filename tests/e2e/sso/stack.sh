#!/usr/bin/env bash
# Isolated Entra SSO E2E stack (CAT-303). Run from the repo root on a machine
# with SSH access to compute1.
#
#   tests/e2e/sso/stack.sh up       # namespace sso-e2e: Postgres + GoTrue, schema cloned from live (no rows
#                                   #   except roles/groups/permissions/feature flags), SSO migration applied,
#                                   #   break-glass admin created; writes tests/e2e/sso/.env.e2e (gitignored)
#   tests/e2e/sso/stack.sh tunnel   # foreground: localhost:55432 -> db, localhost:59999 -> GoTrue
#   tests/e2e/sso/stack.sh down     # delete the namespace
#
# The live catalyst namespace is only READ (pg_dump --schema-only + 5 seed tables).
set -euo pipefail

HOST=${SSO_E2E_HOST:-claude@compute1.atom.splittingatom.io}
NS=sso-e2e
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
ENV_FILE="$HERE/.env.e2e"
KC="sudo kubectl"
SEED_TABLES="public.modules public.roles public.role_permissions public.groups public.group_permissions public.feature_flags"

remote() { ssh "$HOST" "$@"; }
e2e_psql() { remote "$KC exec -i -n $NS deploy/supabase-db -- psql -U supabase -d supabase -v ON_ERROR_STOP=1 -q $*"; }

up() {
  local db_pw jwt admin_pw
  db_pw=$(openssl rand -hex 16); jwt=$(openssl rand -hex 32); admin_pw="E2e-$(openssl rand -hex 8)!"
  remote "$KC create namespace $NS --dry-run=client -o yaml | $KC apply -f - >/dev/null"
  remote "$KC -n $NS delete secret sso-e2e-secrets --ignore-not-found >/dev/null; \
          $KC -n $NS create secret generic sso-e2e-secrets --from-literal=DB_PASSWORD=$db_pw --from-literal=JWT_SECRET=$jwt >/dev/null"
  remote "$KC apply -f -" < "$HERE/k8s-sso-e2e.yaml" >/dev/null
  remote "$KC -n $NS rollout status deploy/supabase-db --timeout=180s && $KC -n $NS rollout status deploy/supabase-auth --timeout=180s"
  # GoTrue has migrated the auth schema once it is ready; now clone live public schema + seed rows.
  echo "cloning live public schema (read-only dump)..."
  remote "$KC exec -n catalyst supabase-db-0 -- pg_dump -U supabase -d supabase --schema-only --schema=public --no-owner --no-privileges" \
    | sed -e '/^CREATE SCHEMA public;/d' -e '/^COMMENT ON SCHEMA public/d' | e2e_psql >/dev/null
  local t
  for t in $SEED_TABLES; do
    remote "$KC exec -n catalyst supabase-db-0 -- pg_dump -U supabase -d supabase --data-only --no-owner --table=$t" | e2e_psql >/dev/null
  done
  e2e_psql < "$ROOT/docker/supabase/migrations/add_entra_sso.sql" >/dev/null
  e2e_psql <<'SQL' >/dev/null
UPDATE public.feature_flags SET enabled = TRUE WHERE flag_key = 'auth_enabled';
SQL
  write_env "$db_pw" "$jwt" "$admin_pw"
  echo "stack up. Next: '$0 tunnel' in another terminal, then '$0 seed-admin'."
}

write_env() {
  local anon service
  anon=$("${PY:-python3}" -c "import jwt,sys;print(jwt.encode({'role':'anon','iss':'supabase'},sys.argv[1],algorithm='HS256'))" "$2")
  service=$("${PY:-python3}" -c "import jwt,sys;print(jwt.encode({'role':'service_role','iss':'supabase'},sys.argv[1],algorithm='HS256'))" "$2")
  umask 077
  cat > "$ENV_FILE" <<EOF
APP_DB_HOST=127.0.0.1
APP_DB_PORT=55432
APP_DB_DATABASE=supabase
APP_DB_USER=supabase
APP_DB_PASSWORD=$1
SUPABASE_URL=http://127.0.0.1:59999
SUPABASE_JWT_SECRET=$2
SUPABASE_ANON_KEY=$anon
SUPABASE_SERVICE_KEY=$service
FEATURE_AUTH_ENABLED=true
VALKEY_HOST=127.0.0.1
VALKEY_PORT=56379
E2E_ADMIN_EMAIL=breakglass@ssoe2e.example.com
E2E_ADMIN_PASSWORD=$3
EOF
  echo "wrote $ENV_FILE"
}

tunnel() {
  echo "tunnel: 55432->db 59999->gotrue 56379->valkey (Ctrl-C to stop)"
  remote "sudo pkill -f 'sso-e2[e] port-forward' || true"; sleep 1
  ssh -o ExitOnForwardFailure=yes -L 55432:127.0.0.1:55432 -L 59999:127.0.0.1:59999 \
      -L 56379:127.0.0.1:56379 "$HOST" \
    "$KC -n $NS port-forward --address 127.0.0.1 svc/supabase-db 55432:5432 & \
     $KC -n $NS port-forward --address 127.0.0.1 svc/supabase-auth 59999:9999 & \
     $KC -n $NS port-forward --address 127.0.0.1 svc/valkey 56379:6379 & wait"
}

seed_admin() {
  # shellcheck disable=SC1090
  set -a; . "$ENV_FILE"; set +a
  local gid
  gid=$(curl -sf -X POST "$SUPABASE_URL/admin/users" -H "Authorization: Bearer $SUPABASE_SERVICE_KEY" \
        -H "apikey: $SUPABASE_SERVICE_KEY" -H "Content-Type: application/json" \
        -d "{\"email\":\"$E2E_ADMIN_EMAIL\",\"password\":\"$E2E_ADMIN_PASSWORD\",\"email_confirm\":true}" \
        | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
  e2e_psql <<SQL >/dev/null
INSERT INTO public.users (supabase_id, email, display_name, is_super_admin, setup_super_admin)
VALUES ('$gid', '$E2E_ADMIN_EMAIL', 'Break Glass', TRUE, TRUE);
SQL
  echo "break-glass admin $E2E_ADMIN_EMAIL created"
}

down() { remote "$KC delete namespace $NS --ignore-not-found"; rm -f "$ENV_FILE"; }

case "${1:-}" in
  up) up ;; tunnel) tunnel ;; seed-admin) seed_admin ;; down) down ;;
  *) echo "usage: $0 up|tunnel|seed-admin|down" >&2; exit 2 ;;
esac
