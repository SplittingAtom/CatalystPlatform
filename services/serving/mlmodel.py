"""Static inspection of uploaded model artifacts (no model code is executed
here — the sandboxed load-check inside catalyst-mlserver is a separate
validation step).

Accepted shapes (D6):
  * MLflow model directory, tarred (``.tar.gz`` containing an ``MLmodel``
    file at the root or one directory deep)
  * bare XGBoost booster (``.ubj`` / ``.json``) with a caller-supplied
    sidecar signature — wrapped into version metadata as flavor ``xgboost``

Unsigned models are hard-rejected with a copy-paste fix (D6).
"""

from __future__ import annotations

import io
import json
import logging
import os
import tarfile
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)

SUPPORTED_FLAVORS = ("xgboost", "sklearn", "lightgbm", "python_function")
_MEMBER_READ_CAP = 1024 * 1024  # MLmodel / requirements.txt are tiny

INFER_SIGNATURE_FIX = (
    "The model has no input/output signature. The signature powers request "
    "validation, the test console, sample code, and the OpenAPI docs, so "
    "unsigned models cannot be deployed. Re-save the model with a signature:\n\n"
    "    from mlflow.models import infer_signature\n"
    "    signature = infer_signature(X_train, model.predict(X_train))\n"
    "    mlflow.xgboost.save_model(model, path, signature=signature)\n\n"
    "(or pass the equivalent signature JSON when uploading a bare booster)."
)


@dataclass(frozen=True)
class ArtifactInspection:
    ok: bool
    kind: str = "unknown"            # mlflow | bare_booster | unknown
    flavor: str = ""                 # xgboost | sklearn | lightgbm | pyfunc
    signature: Optional[dict] = None
    requirements: list[str] = field(default_factory=list)
    message: str = ""


def _read_member(tar: tarfile.TarFile, member: tarfile.TarInfo) -> str:
    if member.size > _MEMBER_READ_CAP:
        raise ValueError(f"{member.name} is unexpectedly large")
    f = tar.extractfile(member)
    if f is None:
        raise ValueError(f"cannot read {member.name}")
    return f.read(_MEMBER_READ_CAP).decode("utf-8", errors="replace")


def _find_member(tar: tarfile.TarFile, filename: str) -> Optional[tarfile.TarInfo]:
    """Locate ``filename`` at the tar root or exactly one directory deep
    (``mlflow.save_model`` layouts land either way depending on how the
    directory was tarred). Never extracts to disk."""
    best: Optional[tarfile.TarInfo] = None
    for member in tar.getmembers():
        if not member.isfile():
            continue
        parts = [p for p in member.name.split("/") if p not in ("", ".")]
        if not parts or parts[-1] != filename:
            continue
        if len(parts) <= 2 and (best is None or len(parts) < len(best.name.split("/"))):
            best = member
    return best


def _parse_signature_block(sig_block: dict) -> Optional[dict]:
    """MLmodel stores inputs/outputs as embedded JSON strings; normalize to
    real lists. Returns None when either half is missing/empty."""
    try:
        inputs = sig_block.get("inputs")
        outputs = sig_block.get("outputs")
        if isinstance(inputs, str):
            inputs = json.loads(inputs)
        if isinstance(outputs, str):
            outputs = json.loads(outputs)
        if not inputs or not outputs:
            return None
        return {"inputs": inputs, "outputs": outputs}
    except (json.JSONDecodeError, AttributeError) as e:
        logger.warning("unparseable MLmodel signature: %s", e)
        return None


def _primary_flavor(flavors: dict) -> str:
    for name in ("xgboost", "sklearn", "lightgbm"):
        if name in flavors:
            return name
    if "python_function" in flavors:
        return "pyfunc"
    return ""


def parse_sidecar_signature(raw: str) -> Optional[dict]:
    """Validate a caller-supplied sidecar signature for a bare booster:
    ``{"inputs": [{"name","type"},...], "outputs": [...]}``."""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    inputs = parsed.get("inputs")
    outputs = parsed.get("outputs")
    if not (isinstance(inputs, list) and inputs and isinstance(outputs, list) and outputs):
        return None
    for col in inputs:
        if not (isinstance(col, dict) and col.get("name") and col.get("type")):
            return None
    return {"inputs": inputs, "outputs": outputs}


BARE_BOOSTER_EXTENSIONS = (".ubj", ".json", ".bst")


def wrap_bare_booster(source_path: str, model_filename: str, signature: dict) -> str:
    """Wrap a bare XGBoost booster file into a minimal MLflow-style tarball
    (MLmodel + the booster) so every downstream consumer — validation, the
    MLServer entrypoint, the router — handles exactly one artifact shape.
    Returns the path of the new .tar.gz (caller owns cleanup of both files)."""
    import tempfile

    import yaml

    mlmodel = {
        "flavors": {
            "xgboost": {
                "data": model_filename,
                "model_format": model_filename.rsplit(".", 1)[-1],
            },
        },
        "signature": {
            "inputs": json.dumps(signature["inputs"]),
            "outputs": json.dumps(signature["outputs"]),
        },
        "catalyst": {"wrapped": "bare_booster"},
    }
    mlmodel_bytes = yaml.safe_dump(mlmodel, sort_keys=False).encode()

    fd, tar_path = tempfile.mkstemp(prefix="serving-wrapped-", suffix=".tar.gz")
    try:
        with os.fdopen(fd, "wb") as out, tarfile.open(fileobj=out, mode="w:gz") as tar:
            info = tarfile.TarInfo("MLmodel")
            info.size = len(mlmodel_bytes)
            tar.addfile(info, io.BytesIO(mlmodel_bytes))
            tar.add(source_path, arcname=model_filename)
        return tar_path
    except Exception:
        try:
            os.unlink(tar_path)
        except OSError:
            pass
        raise


def inspect_mlflow_tar(path: str) -> ArtifactInspection:
    """Inspect a tarred MLflow model directory: flavor, signature,
    requirements. Rejects (ok=False) when the archive is not an MLflow model
    or carries no signature."""
    import yaml

    try:
        with tarfile.open(path, "r:gz") as tar:
            mlmodel_member = _find_member(tar, "MLmodel")
            if mlmodel_member is None:
                return ArtifactInspection(
                    ok=False,
                    message=(
                        "No MLmodel file found in the archive. Upload a tarred "
                        "MLflow model directory (mlflow.<flavor>.save_model), or "
                        "a bare XGBoost .ubj/.json with a sidecar signature."
                    ),
                )
            mlmodel = yaml.safe_load(_read_member(tar, mlmodel_member)) or {}

            flavors = mlmodel.get("flavors") or {}
            flavor = _primary_flavor(flavors)
            if not flavor:
                present = ", ".join(sorted(flavors)) or "none"
                return ArtifactInspection(
                    ok=False,
                    message=(
                        f"Unsupported model flavor (found: {present}). Supported: "
                        "xgboost, sklearn, lightgbm, pyfunc."
                    ),
                )

            sig_block = mlmodel.get("signature")
            signature = _parse_signature_block(sig_block) if isinstance(sig_block, dict) else None
            if signature is None:
                return ArtifactInspection(ok=False, message=INFER_SIGNATURE_FIX)

            requirements: list[str] = []
            req_member = _find_member(tar, "requirements.txt")
            if req_member is not None:
                requirements = [
                    line.strip()
                    for line in _read_member(tar, req_member).splitlines()
                    if line.strip() and not line.strip().startswith("#")
                ]

            return ArtifactInspection(
                ok=True, kind="mlflow", flavor=flavor,
                signature=signature, requirements=requirements,
            )
    except tarfile.TarError as e:
        return ArtifactInspection(
            ok=False, message=f"Not a readable .tar.gz archive: {e}")
    except ValueError as e:
        return ArtifactInspection(ok=False, message=str(e))
