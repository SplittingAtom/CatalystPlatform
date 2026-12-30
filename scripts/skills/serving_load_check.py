"""Load a model archive the way Foundry's serving image does, and predict.

    python scripts/skills/serving_load_check.py models/trips/model.tar.gz models/trips/sample.json

Run it in an environment with the serving image's packages
(docker/compute-runtimes/mlserver/Dockerfile). It follows a deployment's own
path without a cluster: the control plane's static check
(services/serving/mlmodel.py), the image entrypoint's extract, runtime choice
and load check (docker/compute-runtimes/mlserver/entrypoint.py), MLServer's
XGBoost runtime, and the router's translation of JSON records to and from the
inference protocol (services/serving/router/translate.py).

The `skills` workflow runs it on a model trained with the "Deploy to Foundry"
skill's training script, so the skill's pinned versions are known to produce a
model that Foundry can serve.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    archive, records = sys.argv[1], json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    mlmodel = _load("serving_mlmodel", "services/serving/mlmodel.py")
    translate = _load("serving_translate", "services/serving/router/translate.py")
    entrypoint = _load("serving_entrypoint", "docker/compute-runtimes/mlserver/entrypoint.py")

    inspection = mlmodel.inspect_mlflow_tar(archive)
    if not inspection.ok:
        print(f"FAIL: static check: {inspection.message}")
        return 1
    print(f"static check ok: flavor {inspection.flavor}, columns {[c['name'] for c in inspection.signature['inputs']]}")

    with tempfile.TemporaryDirectory() as extracted:
        entrypoint.safe_extract(archive, extracted)
        implementation, uri = entrypoint.resolve_runtime(entrypoint.find_model_dir(extracted))
        entrypoint.load_check(implementation, uri)
        print(f"load check ok: {implementation}")
        if implementation != "mlserver_xgboost.XGBoostModel":
            print("FAIL: this check predicts with the XGBoost runtime only")
            return 1

        from mlserver.settings import ModelParameters, ModelSettings
        from mlserver.types import InferenceRequest
        from mlserver_xgboost import XGBoostModel

        payload = translate.records_to_v2(records, inspection.signature, flavor=inspection.flavor)

        async def predict():
            model = XGBoostModel(ModelSettings(name="model", implementation=XGBoostModel,
                                               parameters=ModelParameters(uri=uri)))
            await model.load()
            response = await model.predict(InferenceRequest(**payload))
            return type(model._model).__name__, json.loads(response.model_dump_json())  # noqa: SLF001

        loaded_as, response = asyncio.run(predict())
    predictions = translate.v2_to_predictions(response, len(records))
    if len(predictions) != len(records) or not all(isinstance(p, (int, float)) for p in predictions):
        print(f"FAIL: expected one number per record, got {predictions!r}")
        return 1
    print(f"served as {loaded_as}: {len(predictions)} predictions for {len(records)} records: {predictions}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
