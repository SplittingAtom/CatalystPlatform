"""Static artifact inspection for Model Serving (services/serving/mlmodel.py).

Covers the D6 gate: signature hard-reject with the infer_signature fix,
flavor detection, bare-booster wrapping, and sidecar-signature parsing.
"""

import io
import json
import os
import tarfile
import tempfile

import pytest
import yaml

from services.serving.mlmodel import (INFER_SIGNATURE_FIX, inspect_mlflow_tar,
                                      parse_sidecar_signature,
                                      wrap_bare_booster)

SIGNATURE = {
    "inputs": json.dumps([{"name": "age", "type": "double"},
                          {"name": "fare", "type": "double"}]),
    "outputs": json.dumps([{"type": "tensor",
                            "tensor-spec": {"dtype": "int64", "shape": [-1]}}]),
}


def _make_tar(mlmodel: "dict | None", extra_files: "dict[str, bytes] | None" = None,
              prefix: str = "") -> str:
    fd, path = tempfile.mkstemp(suffix=".tar.gz")
    with os.fdopen(fd, "wb") as out, tarfile.open(fileobj=out, mode="w:gz") as tar:
        files = dict(extra_files or {})
        if mlmodel is not None:
            files["MLmodel"] = yaml.safe_dump(mlmodel).encode()
        for name, content in files.items():
            info = tarfile.TarInfo(f"{prefix}{name}")
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return path


@pytest.fixture
def cleanup():
    paths = []
    yield paths
    for p in paths:
        try:
            os.unlink(p)
        except OSError:
            pass


class TestInspectMlflowTar:
    def test_signed_xgboost_model_accepted(self, cleanup):
        path = _make_tar({"flavors": {"xgboost": {"data": "model.ubj"},
                                      "python_function": {}},
                          "signature": SIGNATURE})
        cleanup.append(path)
        result = inspect_mlflow_tar(path)
        assert result.ok
        assert result.flavor == "xgboost"
        assert result.signature["inputs"][0]["name"] == "age"

    def test_unsigned_model_rejected_with_fix(self, cleanup):
        path = _make_tar({"flavors": {"sklearn": {}}})
        cleanup.append(path)
        result = inspect_mlflow_tar(path)
        assert not result.ok
        assert "infer_signature" in result.message

    def test_empty_signature_rejected(self, cleanup):
        path = _make_tar({"flavors": {"sklearn": {}},
                          "signature": {"inputs": "[]", "outputs": "[]"}})
        cleanup.append(path)
        result = inspect_mlflow_tar(path)
        assert not result.ok
        assert "infer_signature" in result.message

    def test_missing_mlmodel_rejected(self, cleanup):
        path = _make_tar(None, {"model.pkl": b"x"})
        cleanup.append(path)
        result = inspect_mlflow_tar(path)
        assert not result.ok
        assert "MLmodel" in result.message

    def test_unsupported_flavor_rejected(self, cleanup):
        path = _make_tar({"flavors": {"pytorch": {}}, "signature": SIGNATURE})
        cleanup.append(path)
        result = inspect_mlflow_tar(path)
        assert not result.ok
        assert "pytorch" in result.message

    def test_mlmodel_one_dir_deep_found(self, cleanup):
        path = _make_tar({"flavors": {"sklearn": {}}, "signature": SIGNATURE},
                         prefix="my-model/")
        cleanup.append(path)
        result = inspect_mlflow_tar(path)
        assert result.ok
        assert result.flavor == "sklearn"

    def test_requirements_extracted(self, cleanup):
        path = _make_tar(
            {"flavors": {"python_function": {}}, "signature": SIGNATURE},
            {"requirements.txt": b"pandas==2.0.0\n# comment\nscikit-learn\n"})
        cleanup.append(path)
        result = inspect_mlflow_tar(path)
        assert result.ok
        assert result.flavor == "pyfunc"
        assert result.requirements == ["pandas==2.0.0", "scikit-learn"]

    def test_garbage_file_rejected(self, cleanup):
        fd, path = tempfile.mkstemp(suffix=".tar.gz")
        with os.fdopen(fd, "wb") as f:
            f.write(b"not a tarball")
        cleanup.append(path)
        result = inspect_mlflow_tar(path)
        assert not result.ok


class TestSidecarSignature:
    def test_valid(self):
        parsed = parse_sidecar_signature(json.dumps({
            "inputs": [{"name": "age", "type": "double"}],
            "outputs": [{"type": "double"}],
        }))
        assert parsed is not None
        assert parsed["inputs"][0]["name"] == "age"

    @pytest.mark.parametrize("raw", [
        "not json", "[]", "{}",
        json.dumps({"inputs": [], "outputs": [{"type": "double"}]}),
        json.dumps({"inputs": [{"type": "double"}], "outputs": [{"type": "double"}]}),
        json.dumps({"inputs": [{"name": "a", "type": "double"}]}),
    ])
    def test_invalid(self, raw):
        assert parse_sidecar_signature(raw) is None


class TestWrapBareBooster:
    def test_wrap_produces_valid_mlflow_tar(self, cleanup):
        fd, booster = tempfile.mkstemp(suffix=".ubj")
        with os.fdopen(fd, "wb") as f:
            f.write(b"fake-booster-bytes")
        cleanup.append(booster)

        signature = {"inputs": [{"name": "age", "type": "double"}],
                     "outputs": [{"type": "double"}]}
        tar_path = wrap_bare_booster(booster, "model.ubj", signature)
        cleanup.append(tar_path)

        result = inspect_mlflow_tar(tar_path)
        assert result.ok
        assert result.kind == "mlflow"
        assert result.flavor == "xgboost"
        assert result.signature == signature

        with tarfile.open(tar_path, "r:gz") as tar:
            names = {m.name for m in tar.getmembers()}
        assert names == {"MLmodel", "model.ubj"}
