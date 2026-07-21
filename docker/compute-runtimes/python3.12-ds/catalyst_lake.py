"""Zero-dependency client for the Catalyst Data Lake.

Preinstalled in Workspaces notebook runtimes. Every provisioned container
receives user-bound credentials as environment variables; this module reads
them so lake access needs no configuration:

    import catalyst_lake
    catalyst_lake.sql("SELECT * FROM mlb.lahman.batting LIMIT 5")
    catalyst_lake.df("...")        # pandas DataFrame (if pandas installed)
    catalyst_lake.tables()         # list table identifiers
    catalyst_lake.schema("mlb.lahman", "batting")
"""

import json
import os
import urllib.error
import urllib.request

__all__ = ["sql", "df", "tables", "schema", "CatalystError"]


class CatalystError(RuntimeError):
    """Raised when the lake rejects a request; carries the API's detail."""


def _env(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise CatalystError(
            f"{name} is not set — are you running inside a Catalyst "
            "Workspaces container? (Credentials are injected at provision.)")
    return value


def _request(method: str, path: str, body: dict | None = None, timeout: int = 90):
    base = _env("CATALYST_API_URL").rstrip("/")
    req = urllib.request.Request(
        base + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"X-API-Key": _env("CATALYST_API_KEY"),
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read()).get("detail", str(e))
        except Exception:
            detail = str(e)
        raise CatalystError(f"lake request failed ({e.code}): {detail}") from None
    except urllib.error.URLError as e:
        raise CatalystError(f"cannot reach the Catalyst API: {e.reason}") from None


def sql(query: str, timeout: int = 90) -> dict:
    """Run SQL against the lake as the provisioning user.

    Returns the columnar envelope: {schema, data, row_count, ...}.
    Tables use catalog.namespace.table notation; columns are snake_case.
    """
    return _request("POST", "/query/sql", {"sql": query}, timeout)


def df(query: str, timeout: int = 90):
    """Like sql(), but returns a pandas DataFrame (pandas required)."""
    import pandas as pd

    return pd.DataFrame(sql(query, timeout)["data"])


def tables() -> list[str]:
    """All table identifiers visible to this container's credentials."""
    return _request("GET", "/tables")["tables"]


def schema(namespace: str, table: str) -> dict:
    """Column schema for one table (namespace like 'mlb.lahman')."""
    return _request("GET", f"/tables/{namespace}/{table}/schema")
