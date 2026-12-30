"""Train an XGBoost model on one row per day and save it for Foundry.

    python train/train.py --csv train/daily.csv --name trips
    python train/train.py --demo --name trips        # made-up data, to try the steps

The CSV has a header and two columns: the date (YYYY-MM-DD) and the number to
predict. Aggregate in SQL first, so that only these few thousand rows leave the
lake. The model is tested on the last --test-days days, which it never saw, and
its error is printed beside a simple baseline: the value seven days earlier.

It writes, under models/<name>/:

    model.tar.gz    an MLflow model directory with its signature, as Foundry's
                    deploy_model expects it at models/<name>/model.tar.gz
    metrics.json    date ranges, the model's error and the baseline's
    sample.json     records to pass to test_model

Run it from the repository root. features.py there is shared with the
application, so both compute the model's columns the same way.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
import sys
import tarfile
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# MLflow is used here only to write the model's files. Keep its run records out
# of the repository (it would otherwise create an mlruns/ folder where you stand).
os.environ.setdefault("MLFLOW_TRACKING_URI", "file://" + tempfile.mkdtemp(prefix="mlflow-"))

import mlflow.xgboost  # noqa: E402
import pandas as pd  # noqa: E402
import xgboost as xgb  # noqa: E402
from mlflow.models import infer_signature  # noqa: E402

from features import COLUMNS, features_for  # noqa: E402


def demo_rows(days: int = 1100) -> list[tuple[date, float]]:
    """Made-up daily counts with a weekly and a yearly pattern."""
    rng = random.Random(7)
    start = date(2022, 1, 1)
    rows = []
    for i in range(days):
        day = start + timedelta(days=i)
        weekly = (1.0, 1.04, 1.08, 1.1, 1.15, 1.05, 0.85)[day.weekday()]
        yearly = 1 + 0.1 * math.sin(2 * math.pi * day.timetuple().tm_yday / 365.25)
        rows.append((day, round(100_000 * weekly * yearly * rng.uniform(0.95, 1.05))))
    return rows


def read_rows(path: Path) -> list[tuple[date, float]]:
    frame = pd.read_csv(path)
    if frame.shape[1] < 2:
        raise SystemExit(f"{path}: expected two columns, the date and the value")
    frame = frame.iloc[:, :2].dropna()
    rows = [(date.fromisoformat(str(d)[:10]), float(v)) for d, v in frame.itertuples(index=False)]
    return sorted(rows)


def feature_frame(days: list[date]) -> pd.DataFrame:
    # float64 throughout: the signature then says "double" for every column.
    return pd.DataFrame([features_for(d) for d in days], columns=COLUMNS).astype("float64")


def mean_absolute_error(actual: list[float], predicted: list[float]) -> float:
    return sum(abs(a - p) for a, p in zip(actual, predicted)) / len(actual)


def save_for_foundry(model: xgb.XGBRegressor, example: pd.DataFrame, out_dir: Path) -> Path:
    """Save model as models/<name>/model.tar.gz, with the signature Foundry requires."""
    signature = infer_signature(example, model.predict(example))
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        model_dir = Path(tmp) / "model"
        # "ubj" is XGBoost's portable format; Foundry's server loads it natively.
        mlflow.xgboost.save_model(model, str(model_dir), signature=signature, model_format="ubj")
        archive = out_dir / "model.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            for path in sorted(model_dir.iterdir()):
                tar.add(path, arcname=path.name)  # MLmodel at the archive's root
    return archive


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv", type=Path, help="one row per day: date, value")
    source.add_argument("--demo", action="store_true", help="use made-up data")
    parser.add_argument("--name", required=True, help="the model's name in Foundry: lower case letters, digits and '-'")
    parser.add_argument("--test-days", type=int, default=90, help="days held out at the end (default 90)")
    args = parser.parse_args()

    rows = demo_rows() if args.demo else read_rows(args.csv)
    if len(rows) < args.test_days + 60:
        raise SystemExit(f"only {len(rows)} days of data: too few to hold out {args.test_days}")
    by_day = dict(rows)
    train, test = rows[: -args.test_days], rows[-args.test_days:]

    model = xgb.XGBRegressor(n_estimators=400, max_depth=4, learning_rate=0.05, subsample=0.9, random_state=7)
    model.fit(feature_frame([d for d, _ in train]), [v for _, v in train])

    test_x = feature_frame([d for d, _ in test])
    predicted = [float(p) for p in model.predict(test_x)]
    actual = [v for _, v in test]
    # Baseline: the same weekday one week earlier, where that day is known.
    known = [(v, by_day[d - timedelta(days=7)]) for d, v in test if d - timedelta(days=7) in by_day]
    metrics = {
        "train_from": train[0][0].isoformat(), "train_to": train[-1][0].isoformat(),
        "test_from": test[0][0].isoformat(), "test_to": test[-1][0].isoformat(),
        "model_mean_absolute_error": round(mean_absolute_error(actual, predicted), 2),
        "baseline_mean_absolute_error": round(mean_absolute_error([a for a, _ in known], [b for _, b in known]), 2),
        "baseline": "the value seven days earlier", "demo_data": bool(args.demo),
    }

    out_dir = ROOT / "models" / args.name
    if out_dir.exists():
        shutil.rmtree(out_dir)
    archive = save_for_foundry(model, test_x.head(5), out_dir)
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    sample = [features_for(d) for d, _ in test[:3]]
    (out_dir / "sample.json").write_text(json.dumps(sample, indent=2) + "\n")

    print(json.dumps(metrics, indent=2))
    print(f"saved {archive.relative_to(ROOT)} ({archive.stat().st_size} bytes)")
    print(f"records for test_model: {(out_dir / 'sample.json').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
