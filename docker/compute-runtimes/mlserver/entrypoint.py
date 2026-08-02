"""catalyst-mlserver entrypoint (spec fb278c86).

Startup contract (env injected by the compute provisioner for type=model):
  SERVING_ARTIFACT_URL   internal serving artifact endpoint for the PINNED version
  SERVING_PULL_TOKEN     version-scoped pull token (X-Serving-Pull-Token)
  SERVING_MODEL_VERSION  display label (e.g. "v3") surfaced as the model version
  CATALYST_EDITOR_PORT   HTTP port to bind (compute's generic port contract)

Flow: pull artifact (retry) -> safe-extract -> read MLmodel -> pick the
flavor-native MLServer runtime (xgboost/sklearn/lightgbm; mlserver-mlflow
for pyfunc-only) -> write settings -> exec `mlserver start` (pid 1).

Validation mode: `entrypoint.py --validate /path/to/model.tar.gz` runs the
same extract+resolve+load path once and exits 0/1 with a JSON verdict on
stdout — the upload-validation sandbox job uses it.
"""

from __future__ import annotations

import json
import os
import sys
import tarfile
import time
import urllib.request

MODEL_TAR = "/opt/model/model.tar.gz"
MODEL_SRC = "/opt/model/src"
MLSERVER_DIR = "/opt/mlserver"

PULL_ATTEMPTS = 30
PULL_RETRY_SECONDS = 5


def log(msg: str) -> None:
    print(f"[catalyst-mlserver] {msg}", flush=True)


def pull_artifact(url: str, token: str, dest: str) -> None:
    last_error: Exception | None = None
    for attempt in range(1, PULL_ATTEMPTS + 1):
        try:
            req = urllib.request.Request(url, headers={"X-Serving-Pull-Token": token})
            with urllib.request.urlopen(req, timeout=120) as resp, open(dest, "wb") as out:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
            log(f"artifact pulled ({os.path.getsize(dest)} bytes)")
            return
        except Exception as e:
            last_error = e
            log(f"artifact pull attempt {attempt}/{PULL_ATTEMPTS} failed: {e}")
            time.sleep(PULL_RETRY_SECONDS)
    raise RuntimeError(f"artifact pull failed after {PULL_ATTEMPTS} attempts: {last_error}")


def safe_extract(tar_path: str, dest: str) -> None:
    os.makedirs(dest, exist_ok=True)
    with tarfile.open(tar_path, "r:gz") as tar:
        for member in tar.getmembers():
            target = os.path.realpath(os.path.join(dest, member.name))
            if not target.startswith(os.path.realpath(dest) + os.sep) and target != os.path.realpath(dest):
                raise RuntimeError(f"unsafe tar member path: {member.name}")
        tar.extractall(dest)


def find_model_dir(root: str) -> str:
    """MLmodel at the extract root or exactly one directory deep."""
    if os.path.isfile(os.path.join(root, "MLmodel")):
        return root
    for entry in sorted(os.listdir(root)):
        candidate = os.path.join(root, entry)
        if os.path.isdir(candidate) and os.path.isfile(os.path.join(candidate, "MLmodel")):
            return candidate
    raise RuntimeError("no MLmodel file found in the artifact")


def resolve_runtime(model_dir: str) -> tuple[str, str]:
    """(implementation, uri) from the MLmodel flavors — flavor-native runtimes
    first (they expose predict_proba as a V2 output), mlflow/pyfunc last."""
    import yaml

    with open(os.path.join(model_dir, "MLmodel"), encoding="utf-8") as f:
        mlmodel = yaml.safe_load(f) or {}
    flavors = mlmodel.get("flavors") or {}

    if "xgboost" in flavors:
        data = flavors["xgboost"].get("data") or "model.xgb"
        return "mlserver_xgboost.XGBoostModel", os.path.join(model_dir, data)
    if "sklearn" in flavors:
        data = flavors["sklearn"].get("pickled_model") or "model.pkl"
        return "mlserver_sklearn.SKLearnModel", os.path.join(model_dir, data)
    if "lightgbm" in flavors:
        data = flavors["lightgbm"].get("data") or "model.lgb"
        return "mlserver_lightgbm.LightGBMModel", os.path.join(model_dir, data)
    if "python_function" in flavors:
        return "mlserver_mlflow.MLflowRuntime", model_dir
    raise RuntimeError(
        f"no supported flavor in MLmodel (found: {', '.join(sorted(flavors)) or 'none'})")


def write_settings(implementation: str, uri: str, http_port: int, version: str) -> None:
    os.makedirs(MLSERVER_DIR, exist_ok=True)
    metrics_dir = os.path.join(MLSERVER_DIR, "metrics")
    envs_dir = os.path.join(MLSERVER_DIR, "envs")
    os.makedirs(metrics_dir, exist_ok=True)
    os.makedirs(envs_dir, exist_ok=True)
    with open(os.path.join(MLSERVER_DIR, "settings.json"), "w", encoding="utf-8") as f:
        json.dump({
            "http_port": http_port,
            "grpc_port": 8081,
            "metrics_port": 8082,
            # In-process serving: one small model per pod. The parallel
            # worker pool also crashes under uvloop on py3.11 (worker
            # _ignore_signals RuntimeError), so 0 is correctness + fit.
            "parallel_workers": 0,
            # several MLServer dirs default to {cwd}/... which is / (read-
            # only) in the pod — pin them all under the writable settings dir
            "metrics_dir": metrics_dir,
            "environments_dir": envs_dir,
        }, f, indent=2)
    model_settings: dict = {
        "name": "model",
        "implementation": implementation,
        "parameters": {"uri": uri},
    }
    if version:
        model_settings["parameters"]["version"] = version
    with open(os.path.join(MLSERVER_DIR, "model-settings.json"), "w", encoding="utf-8") as f:
        json.dump(model_settings, f, indent=2)


def load_check(implementation: str, uri: str) -> None:
    """Actually load the model the way MLServer will (validation mode)."""
    if implementation == "mlserver_xgboost.XGBoostModel":
        import xgboost as xgb
        booster = xgb.Booster()
        booster.load_model(uri)
    elif implementation == "mlserver_sklearn.SKLearnModel":
        import joblib
        joblib.load(uri)
    elif implementation == "mlserver_lightgbm.LightGBMModel":
        import lightgbm as lgb
        lgb.Booster(model_file=uri)
    else:
        import mlflow.pyfunc
        mlflow.pyfunc.load_model(uri)


def check_requirements(model_dir: str) -> list[str]:
    """The pyfunc dependency fence (D6): every requirement must be satisfied
    by THIS image (no startup pip installs). Returns the offending specs."""
    req_path = os.path.join(model_dir, "requirements.txt")
    if not os.path.isfile(req_path):
        return []
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as installed_version

    from packaging.requirements import InvalidRequirement, Requirement

    offending: list[str] = []
    with open(req_path, encoding="utf-8") as f:
        for line in f:
            spec = line.strip()
            if not spec or spec.startswith("#") or spec.startswith("-"):
                continue
            try:
                requirement = Requirement(spec)
            except InvalidRequirement:
                offending.append(f"{spec} (unparseable)")
                continue
            try:
                have = installed_version(requirement.name)
            except PackageNotFoundError:
                offending.append(f"{spec} (not in the serving image)")
                continue
            if requirement.specifier and not requirement.specifier.contains(
                    have, prereleases=True):
                offending.append(f"{spec} (image has {requirement.name}=={have})")
    return offending


def validate(tar_path: str) -> int:
    """Sandbox validation: extract + resolve + dependency fence + load.
    JSON verdict on stdout (the control plane reads it from the job log)."""
    try:
        safe_extract(tar_path, MODEL_SRC)
        model_dir = find_model_dir(MODEL_SRC)
        implementation, uri = resolve_runtime(model_dir)
        if implementation == "mlserver_mlflow.MLflowRuntime":
            offending = check_requirements(model_dir)
            if offending:
                print(json.dumps({
                    "ok": False,
                    "error": ("unsatisfiable requirements — the serving image "
                              "cannot install packages at startup. Offending: "
                              + "; ".join(offending)),
                    "offending_packages": offending,
                }))
                return 1
        load_check(implementation, uri)
        print(json.dumps({"ok": True, "implementation": implementation}))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}))
        return 1


def validate_remote() -> int:
    """Pull the artifact via the internal endpoint (version-scoped token),
    then validate. Used by the control plane's sandbox Job."""
    url = os.environ.get("SERVING_ARTIFACT_URL", "")
    token = os.environ.get("SERVING_PULL_TOKEN", "")
    if not (url and token):
        print(json.dumps({"ok": False, "error": "missing artifact coordinates"}))
        return 1
    os.makedirs(os.path.dirname(MODEL_TAR), exist_ok=True)
    try:
        pull_artifact(url, token, MODEL_TAR)
    except Exception as e:
        print(json.dumps({"ok": False, "error": f"artifact pull failed: {e}"}))
        return 1
    return validate(MODEL_TAR)


def serve() -> None:
    url = os.environ.get("SERVING_ARTIFACT_URL", "")
    token = os.environ.get("SERVING_PULL_TOKEN", "")
    version = os.environ.get("SERVING_MODEL_VERSION", "")
    http_port = int(os.environ.get("CATALYST_EDITOR_PORT", "8080"))
    if not (url and token):
        log("FATAL: SERVING_ARTIFACT_URL / SERVING_PULL_TOKEN not set")
        sys.exit(1)

    os.makedirs(os.path.dirname(MODEL_TAR), exist_ok=True)
    pull_artifact(url, token, MODEL_TAR)
    safe_extract(MODEL_TAR, MODEL_SRC)
    model_dir = find_model_dir(MODEL_SRC)
    implementation, uri = resolve_runtime(model_dir)
    write_settings(implementation, uri, http_port, version)
    log(f"serving {version or 'model'} via {implementation} on :{http_port}")
    # cwd must be writable — any remaining cwd-derived MLServer default
    # (metrics/envs/cache dirs) lands here instead of the read-only /.
    os.chdir(MLSERVER_DIR)
    os.execvp("mlserver", ["mlserver", "start", MLSERVER_DIR])


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--validate":
        sys.exit(validate(sys.argv[2]))
    if len(sys.argv) >= 2 and sys.argv[1] == "--validate-remote":
        sys.exit(validate_remote())
    serve()
