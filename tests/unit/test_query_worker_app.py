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


def test_worker_cors_matches_api():
    """CAT-271: browsers reach the worker directly through the ingress."""
    from fastapi.middleware.cors import CORSMiddleware

    import api.main as api_main

    def cors(app):
        (m,) = [m for m in app.user_middleware if m.cls is CORSMiddleware]
        return {k: m.kwargs[k] for k in ("allow_origins", "allow_credentials", "allow_methods", "allow_headers")}

    assert cors(app) == cors(api_main.app)


def test_every_api_query_route_is_served_by_the_worker():
    """CAT-271: the ingress sends /query and /query/* to the worker, so a route
    added there only on the api would 404 for external callers."""
    import api.main as api_main

    api_paths = set(api_main.app.openapi()["paths"])
    query_paths = {p for p in api_paths if p == "/query" or p.startswith("/query/")}
    assert query_paths <= set(app.openapi()["paths"])
