"""CAT-260: the DuckDB query worker exposes the query routes and nothing else."""

from api.query_worker import app


def test_worker_route_surface_is_query_only():
    paths = set(app.openapi()["paths"])
    assert paths == {
        "/health", "/health/simple", "/metrics",
        "/query", "/query/ctas", "/query/explain", "/query/sql", "/query/sql/column-stats",
        "/query/sql/paginated", "/query/{namespace}/{table_name}",
        "/query/{namespace}/{table_name}/count",
    }


def test_worker_runs_the_same_auth_middleware_as_the_api():
    from api.middleware.auth import AuthMiddleware

    assert any(m.cls is AuthMiddleware for m in app.user_middleware)


def test_worker_does_not_mount_admin_or_catalog_routes():
    paths = set(app.openapi()["paths"])
    for forbidden in ("/auth/introspect", "/users", "/config/v2/flags", "/v1/config", "/logs", "/storage"):
        assert not any(p == forbidden or p.startswith(forbidden + "/") for p in paths), forbidden
