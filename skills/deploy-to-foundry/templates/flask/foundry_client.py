"""Calls from this application to Foundry: the model and the lake.

Standard library only, so it adds nothing to requirements.txt. Foundry sets the
environment variables below when it starts the application. They are never
written to the repository, to a page or to a log.

    CATALYST_SERVING_URL, CATALYST_SERVING_TOKEN   set in every application
    CATALYST_API_URL, CATALYST_API_KEY             set only when foundry.yaml
                                                   lists app.lake_tables
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request


class FoundryError(RuntimeError):
    """A call to the model or the lake failed. The text is safe to show."""


def _post(url: str, key: str, body, timeout: float):
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"X-API-Key": key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("detail")
        except Exception:
            detail = None
        raise FoundryError(f"status {error.code}: {detail or error.reason}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise FoundryError(f"no answer: {getattr(error, 'reason', error)}") from None


def model_configured() -> bool:
    return bool(os.environ.get("CATALYST_SERVING_URL") and os.environ.get("CATALYST_SERVING_TOKEN"))


def predict(model: str, records: list[dict], timeout: float = 20) -> list:
    """Predictions for records, in the same order.

    model is "<workspace>/<project>/<model name>", the endpoint_path that
    get_deployment reports without its leading slash. Each record maps the
    column names of the model's signature to values.
    """
    if not model_configured():
        raise FoundryError("CATALYST_SERVING_URL and CATALYST_SERVING_TOKEN are not set: this runs outside Foundry")
    url = f"{os.environ['CATALYST_SERVING_URL'].rstrip('/')}/{model.strip('/')}/infer"
    answer = _post(url, os.environ["CATALYST_SERVING_TOKEN"], records, timeout)
    predictions = answer.get("predictions") if isinstance(answer, dict) else None
    if not isinstance(predictions, list) or len(predictions) != len(records):
        raise FoundryError("the model answered without one prediction per record")
    return predictions


def lake_configured() -> bool:
    return bool(os.environ.get("CATALYST_API_URL") and os.environ.get("CATALYST_API_KEY"))


def lake_rows(sql: str, timeout: float = 60) -> list[dict]:
    """Rows of one SELECT over the tables listed in foundry.yaml (app.lake_tables).

    The application's key can do nothing else: one SELECT, those tables only,
    with the owner's permissions, row filters and masks applied.
    """
    if not lake_configured():
        raise FoundryError("this application has no lake key: list its tables under app.lake_tables in foundry.yaml")
    url = f"{os.environ['CATALYST_API_URL'].rstrip('/')}/query/sql"
    answer = _post(url, os.environ["CATALYST_API_KEY"], {"sql": sql}, timeout)
    data = answer.get("data") if isinstance(answer, dict) else None
    if not isinstance(data, dict):
        raise FoundryError("the lake answered without data")
    names = list(data)
    count = len(data[names[0]]) if names else 0
    return [{name: data[name][i] for name in names} for i in range(count)]
