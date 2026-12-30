"""One page: pick a date, see the model's prediction."""

from __future__ import annotations

from datetime import date

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

import config
import foundry_client
from features import features_for


@require_GET
def healthz(request):
    # Foundry calls this to decide whether to restart the application. It must
    # answer 200 without calling the model or the lake.
    return JsonResponse({"status": "ok"})


@require_GET
def index(request):
    view = {"title": config.TITLE, "day": request.GET.get("day", ""), "prediction": None,
            "error": None, "rows": [], "columns": [], "lake_error": None}
    if view["day"]:
        try:
            day = date.fromisoformat(view["day"])
        except ValueError:
            view["error"] = "Enter a date as YYYY-MM-DD."
        else:
            try:
                view["prediction"] = foundry_client.predict(config.MODEL, [features_for(day)])[0]
            except foundry_client.FoundryError as error:
                view["error"] = f"The model did not answer ({error})."
    if config.LAKE_SQL:
        try:
            rows = foundry_client.lake_rows(config.LAKE_SQL)
            view["columns"] = list(rows[0]) if rows else []
            view["rows"] = [list(row.values()) for row in rows]
        except foundry_client.FoundryError as error:
            view["lake_error"] = f"The lake did not answer ({error})."
    return render(request, "index.html", view)
