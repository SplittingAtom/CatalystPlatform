"""A small Flask application for Foundry: pick a date, see the model's prediction.

Start it the way Foundry does (see foundry.yaml):

    gunicorn --bind 0.0.0.0:8080 app:app
"""

from __future__ import annotations

from datetime import date

from flask import Flask, jsonify, render_template, request

import config
import foundry_client
from features import features_for

app = Flask(__name__)


@app.get("/healthz")
def healthz():
    # Foundry calls this to decide whether to restart the application. It must
    # answer 200 without calling the model or the lake.
    return jsonify(status="ok")


@app.get("/")
def index():
    view = {"title": config.TITLE, "day": request.args.get("day", ""), "prediction": None,
            "error": None, "rows": [], "lake_error": None}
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
            view["rows"] = foundry_client.lake_rows(config.LAKE_SQL)
        except foundry_client.FoundryError as error:
            view["lake_error"] = f"The lake did not answer ({error})."
    return render_template("index.html", **view)
