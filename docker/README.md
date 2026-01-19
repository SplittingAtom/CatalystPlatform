# Catalyst Infrastructure

## Quick Start

1. Start all services:
   ```bash
   cd /home/ansible/projects/catalyst
   docker compose up -d
   ```

2. Verify services:
   ```bash
   docker compose ps
   ```

3. Access services:
   - Prometheus: http://192.168.1.18:9090
   - Grafana: http://192.168.1.18:3001 (admin/admin)
   - PostgreSQL: localhost:5432

## Services

### PostgreSQL
- Container: `catalyst-postgres`
- Port: 5432
- Database: `iceberg_catalog`
- User: `catalyst`

### Prometheus
- Container: `catalyst-prometheus`
- Port: 9090
- Retention: 15 days
- Scrapes: API server, node_exporter

### Node Exporter
- Container: `catalyst-node-exporter`
- Port: 9100
- Collects: CPU, memory, disk, network metrics

### Grafana
- Container: `catalyst-grafana`
- Port: 3001
- Default login: admin/admin

## Migration from SQLite

1. Ensure PostgreSQL is running:
   ```bash
   docker compose up -d postgres
   ```

2. Run migration:
   ```bash
   python docker/scripts/migrate-sqlite-to-postgres.py \
       --sqlite-path ./catalog.db \
       --pg-host localhost \
       --pg-password catalyst_secret
   ```

3. Verify migration:
   ```bash
   python docker/scripts/verify-migration.py \
       --sqlite-path ./catalog.db \
       --pg-host localhost \
       --pg-password catalyst_secret
   ```

4. Update environment:
   ```bash
   # In .env file:
   CATALOG_DB_BACKEND=postgresql
   CATALOG_PG_HOST=localhost
   CATALOG_PG_PASSWORD=catalyst_secret
   ```

5. Restart API server

## Monitoring

### Prometheus Metrics

Available metrics at http://192.168.1.18:8000/metrics:

- `catalyst_http_requests_total` - HTTP request counts
- `catalyst_http_request_duration_seconds` - Request latency
- `catalyst_catalog_tables_total` - Number of tables
- `catalyst_query_executions_total` - Query counts
- `catalyst_ingestions_total` - Ingestion operations

### Node Exporter Metrics

Hardware metrics available:
- CPU usage: `node_cpu_seconds_total`
- Memory: `node_memory_MemAvailable_bytes`
- Disk: `node_filesystem_avail_bytes`
- Network: `node_network_receive_bytes_total`

## Backup & Restore

### PostgreSQL Backup
```bash
docker exec catalyst-postgres pg_dump -U catalyst iceberg_catalog > backup.sql
```

### PostgreSQL Restore
```bash
cat backup.sql | docker exec -i catalyst-postgres psql -U catalyst iceberg_catalog
```

## Troubleshooting

### PostgreSQL Connection Issues
```bash
# Check container logs
docker logs catalyst-postgres

# Test connection
docker exec -it catalyst-postgres psql -U catalyst -d iceberg_catalog -c '\dt'
```

### Prometheus Not Scraping
```bash
# Check targets
curl http://localhost:9090/api/v1/targets

# Verify API metrics endpoint
curl http://192.168.1.18:8000/metrics
```

### Container Won't Start
```bash
# Check logs
docker compose logs <service-name>

# Remove and recreate
docker compose down
docker compose up -d
```

## Volumes

Data is persisted in Docker volumes:
- `postgres_data` - PostgreSQL database files
- `prometheus_data` - Prometheus time-series data
- `grafana_data` - Grafana dashboards and settings

To reset all data:
```bash
docker compose down -v
docker compose up -d
```
