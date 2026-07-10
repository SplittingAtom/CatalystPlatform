# Catalyst Secrets

## Setup

1. Copy the template:
   ```bash
   cp catalyst-secrets.yaml.template catalyst-secrets.yaml
   ```

2. Edit `catalyst-secrets.yaml` and replace all `CHANGE_ME` values with real credentials.

3. Apply:
   ```bash
   kubectl apply -f catalyst-secrets.yaml
   ```

**WARNING:** Never commit `catalyst-secrets.yaml` with real values. Only the `.template` file should be in version control.

## Required Secrets

| Key | Description | How to generate |
|-----|-------------|-----------------|
| `POSTGRES_PASSWORD` | Iceberg catalog DB password | Any strong password |
| `SUPABASE_DB_PASSWORD` | Application DB password | Any strong password |
| `SUPABASE_JWT_SECRET` | JWT signing secret (min 32 chars) | `openssl rand -base64 32` |
| `SUPABASE_ANON_KEY` | Supabase anonymous key | From GoTrue setup |
| `SUPABASE_SERVICE_KEY` | Supabase service role key | From GoTrue setup |
| `S3_ACCESS_KEY` | MinIO access key | From MinIO admin |
| `S3_SECRET_KEY` | MinIO secret key | From MinIO admin |
| `GRAFANA_PASSWORD` | External Grafana admin password | Any strong password |
| `anthropic-api-key` | Anthropic API key for terminal | From Anthropic dashboard |
