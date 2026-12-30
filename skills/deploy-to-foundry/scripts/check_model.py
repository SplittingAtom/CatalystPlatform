"""Check a model archive before you push it, the way Foundry checks it first.

    python check_model.py models/<name>/model.tar.gz

Run it with the Python you trained with (it needs PyYAML, which MLflow
installs). It checks what Foundry's first validation step checks: the archive
is a gzipped tar with an MLmodel file at its root or one folder deep, the model
has a flavor Foundry serves, and it carries a signature. It prints the columns a
record must have. It does not load the model; Foundry does that next, inside
its serving image, and reports the loader's own error if that fails.
"""

from __future__ import annotations

import json
import sys
import tarfile
from pathlib import Path

FLAVORS = ("xgboost", "sklearn", "lightgbm", "python_function")
FIX = ("Save the model again with a signature:\n"
       "    from mlflow.models import infer_signature\n"
       "    signature = infer_signature(X, model.predict(X))\n"
       "    mlflow.xgboost.save_model(model, path, signature=signature)")


def check(path: Path) -> list[str]:
    try:
        import yaml
    except ImportError:
        return ["PyYAML is not installed in this Python: run the check with the Python you trained with"]
    if not path.is_file():
        return [f"{path} does not exist"]
    try:
        with tarfile.open(path, "r:gz") as tar:
            found = None
            for member in tar.getmembers():
                parts = [p for p in member.name.split("/") if p not in ("", ".")]
                if member.isfile() and parts and parts[-1] == "MLmodel" and len(parts) <= 2:
                    if found is None or len(parts) < len(found.name.split("/")):
                        found = member
            if found is None:
                return ["no MLmodel file at the archive's root or one folder deep: tar the contents of the "
                        "MLflow model directory (tar czf model.tar.gz -C <model dir> .)"]
            mlmodel = yaml.safe_load(tar.extractfile(found).read().decode("utf-8", "replace")) or {}
    except (tarfile.TarError, OSError) as error:
        return [f"not a gzipped tar archive: {error}"]

    errors = []
    flavors = mlmodel.get("flavors") or {}
    served = [f for f in FLAVORS if f in flavors]
    if not served:
        errors.append(f"no flavor Foundry serves (found: {', '.join(sorted(flavors)) or 'none'}; "
                      "served: xgboost, sklearn, lightgbm, pyfunc)")
    signature = mlmodel.get("signature") or {}
    try:
        inputs = signature.get("inputs")
        outputs = signature.get("outputs")
        inputs = json.loads(inputs) if isinstance(inputs, str) else inputs
        outputs = json.loads(outputs) if isinstance(outputs, str) else outputs
    except ValueError:
        inputs = outputs = None
    if not inputs or not outputs:
        errors.append("the model has no signature. " + FIX)
        return errors
    unnamed = [c for c in inputs if not (isinstance(c, dict) and c.get("name"))]
    if unnamed:
        errors.append("the signature's inputs have no column names: fit and infer the signature on a pandas "
                      "DataFrame, not on a bare array, so that records can be matched by column name")
    if errors:
        return errors

    size = path.stat().st_size
    print(f"ok: {path} ({size:,} bytes), flavor {served[0].replace('python_function', 'pyfunc')}")
    if "xgboost" in flavors:
        print(f"    saved with xgboost {flavors['xgboost'].get('xgb_version', '?')}, "
              f"file {flavors['xgboost'].get('data', '?')}")
    print("    a record has exactly these columns:")
    for column in inputs:
        print(f"      {column['name']}: {column.get('type', '?')}")
    if any(c.get("type") in ("long", "integer") for c in inputs):
        print("    note: long and integer columns accept whole numbers only, and such a column cannot hold a "
              "missing value; cast features to float64 before fitting if either matters")
    return []


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    errors = check(Path(sys.argv[1]))
    for error in errors:
        print(f"FAIL: {error}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
