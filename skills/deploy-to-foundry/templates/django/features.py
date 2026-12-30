"""The model's input columns, computed from a date.

Training (train/train.py) and the application both import this file, so the
model is always asked for exactly the columns it was trained on. Change the
columns here and nowhere else, then train and deploy the model again.

Every value is a float: the model's signature then lists each column as
"double", and Foundry accepts any JSON number for it.
"""

from __future__ import annotations

from datetime import date

COLUMNS = ["year", "month", "day_of_month", "day_of_week", "day_of_year", "is_weekend"]


def features_for(day: date) -> dict[str, float]:
    return {
        "year": float(day.year),
        "month": float(day.month),
        "day_of_month": float(day.day),
        "day_of_week": float(day.weekday()),  # Monday is 0
        "day_of_year": float(day.timetuple().tm_yday),
        "is_weekend": 1.0 if day.weekday() >= 5 else 0.0,
    }
