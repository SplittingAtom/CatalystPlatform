"""The "Deploy to Foundry" skill (CAT-394): `skills/deploy-to-foundry/`.

These tests hold the skill to the platform it describes:

* the library versions it tells an agent to train with are the serving
  image's, so a model saved by following the skill loads in Model Serving;
* the tools it names exist in the Foundry MCP server;
* its templates declare what the provisioner reads from ``foundry.yaml``;
* the package fits Kaiju's upload rules.

Starting the templates and training a model need packages this suite does not
install; the `skills` workflow (.github/workflows/skills.yml) does both.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

from core.compute.lake_declaration import declared_lake_tables

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "skills" / "deploy-to-foundry"
SERVING_IMAGE = ROOT / "docker" / "compute-runtimes" / "mlserver" / "Dockerfile"
TEMPLATES = ("flask", "django")
# The model libraries a person trains with. MLServer's own packages are the
# server, not something a model is saved with.
MODEL_LIBRARIES = {"xgboost", "scikit-learn", "lightgbm", "pandas", "mlflow"}
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([0-9][A-Za-z0-9.+!-]*)$")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


package_skill = _load("package_skill", ROOT / "scripts" / "skills" / "package_skill.py")
check_app = _load("deploy_to_foundry_check_app", SKILL / "scripts" / "check_app.py")


def serving_image_pins(dockerfile: str) -> dict[str, str]:
    """``name==version`` for every package the serving image installs."""
    pins = {}
    for token in re.split(r"[\s\\]+", dockerfile):
        match = PIN.match(token)
        if match:
            pins[match.group(1).lower()] = match.group(2)
    return pins


def requirement_pins(text: str) -> dict[str, str]:
    pins = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        match = PIN.match(line)
        assert match, f"{line!r} is not pinned as name==version"
        pins[match.group(1).lower()] = match.group(2)
    return pins


def skill_md_version_table() -> dict[str, str]:
    """The "Version in Foundry's serving image" table of SKILL.md."""
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    start = text.index("| Library | Version in Foundry's serving image |")
    rows = {}
    for line in text[start:].splitlines()[2:]:
        if not line.startswith("|"):
            break
        name, version = (cell.strip() for cell in line.strip("|").split("|"))
        rows[name.lower()] = version
    return rows


# ── ac-3: versions match the serving image, and drift fails ─────────────────


def test_serving_image_still_pins_the_model_libraries():
    pins = serving_image_pins(SERVING_IMAGE.read_text(encoding="utf-8"))
    assert MODEL_LIBRARIES <= set(pins), (
        "the serving image no longer pins every model library; update MODEL_LIBRARIES and the skill")


def test_training_requirements_are_the_serving_images_versions():
    image = serving_image_pins(SERVING_IMAGE.read_text(encoding="utf-8"))
    train = requirement_pins((SKILL / "templates" / "train" / "requirements.txt").read_text(encoding="utf-8"))
    assert {"xgboost", "mlflow", "pandas", "scikit-learn"} <= set(train)
    for name, version in train.items():
        assert name in image, f"{name} is not in the serving image: a model saved with it may not load"
        assert version == image[name], (
            f"the skill trains with {name}=={version} but the serving image has {name}=={image[name]}: "
            "update skills/deploy-to-foundry (templates/train/requirements.txt, SKILL.md, kaiju.skill.yaml)")


def test_skill_md_states_the_serving_images_versions():
    image = serving_image_pins(SERVING_IMAGE.read_text(encoding="utf-8"))
    table = skill_md_version_table()
    assert set(table) == MODEL_LIBRARIES
    assert table == {name: image[name] for name in MODEL_LIBRARIES}


def test_the_version_check_fails_on_drift():
    """The comparison above is real: a serving image with another XGBoost is caught."""
    drifted = SERVING_IMAGE.read_text(encoding="utf-8").replace("xgboost==3.2.0", "xgboost==3.3.0")
    image = serving_image_pins(drifted)
    train = requirement_pins((SKILL / "templates" / "train" / "requirements.txt").read_text(encoding="utf-8"))
    assert image["xgboost"] == "3.3.0" and train["xgboost"] != image["xgboost"]
    assert skill_md_version_table()["xgboost"] != image["xgboost"]


def test_manifest_packages_are_the_pinned_ones():
    manifest = yaml.safe_load((SKILL / "kaiju.skill.yaml").read_text(encoding="utf-8"))
    declared = requirement_pins("\n".join(manifest["capabilities"]["packages"]["pip"]))
    expected = {}
    for path in ("templates/train/requirements.txt", "templates/flask/requirements.txt",
                 "templates/django/requirements.txt"):
        expected.update(requirement_pins((SKILL / path).read_text(encoding="utf-8")))
    assert declared == expected


# ── the tools the skill names are the server's ───────────────────────────────


def test_every_tool_the_skill_names_exists_in_the_foundry_mcp_server():
    listed = json.loads((ROOT / "mcp" / "testdata" / "foundry-tools-list.json").read_text(encoding="utf-8"))
    tools = {tool["name"] for tool in (listed["tools"] if isinstance(listed, dict) else listed)}
    task_tools = {"deploy_model", "test_model", "deploy_app", "get_deployment", "rollback_deployment",
                  "share_deployment", "release_update", "delete_deployment"}
    assert task_tools <= tools
    verbs = ("deploy", "test", "get", "rollback", "share", "release", "delete", "list", "create", "write",
             "start", "stop", "update", "hibernate", "upgrade", "open")
    for doc in ("SKILL.md", "references/tools.md", "references/troubleshooting.md"):
        text = (SKILL / doc).read_text(encoding="utf-8")
        named = {name for name in re.findall(r"`([a-z]+(?:_[a-z]+)+)`|^## ([a-z_]+)$", text, flags=re.M)
                 for name in name if name and name.split("_")[0] in verbs}
        assert named <= tools, f"{doc} names tools the server does not have: {sorted(named - tools)}"
        if doc != "references/troubleshooting.md":
            assert task_tools <= named, f"{doc} does not cover {sorted(task_tools - named)}"


def test_the_skill_does_not_delete_an_application_to_fix_it():
    """A failed first start takes a deploy like any other (CAT-415)."""
    for doc in ("SKILL.md", "references/troubleshooting.md"):
        text = " ".join((SKILL / doc).read_text(encoding="utf-8").split())
        assert not re.search(r"delete and create|`delete_deployment` for the failed|create(?:d)? (?:it )?again", text), doc
    assert "also when the application has never started" in " ".join(
        (SKILL / "SKILL.md").read_text(encoding="utf-8").split())


def go_tool_arguments() -> dict[str, set[str]]:
    """The arguments of each task tool, from the Go structs the server decodes them into."""
    source = "".join((ROOT / "mcp" / "internal" / "foundrytools" / name).read_text(encoding="utf-8")
                     for name in ("tasks.go", "tasks_model.go", "tasks_app.go"))
    structs = {}
    for name, body in re.findall(r"^type (\w+Args) struct \{\n(.*?)^\}", source, flags=re.M | re.S):
        fields = set(re.findall(r'json:"([a-z_]+)', body))
        structs[name] = (fields, "targetArgs" in re.findall(r"^\t(\w+)$", body, flags=re.M))
    target = structs["targetArgs"][0]
    by_tool = {"deploy_model": "deployModelArgs", "test_model": "testModelArgs", "deploy_app": "deployAppArgs",
               "get_deployment": "getDeploymentArgs", "rollback_deployment": "rollbackDeploymentArgs",
               "share_deployment": "shareDeploymentArgs", "release_update": "releaseUpdateArgs",
               "delete_deployment": "deleteDeploymentArgs"}
    return {tool: structs[name][0] | (target if structs[name][1] else set()) for tool, name in by_tool.items()}


def test_tool_arguments_in_the_reference_are_the_servers():
    """Each task tool's argument table in the reference lists exactly the arguments the server takes."""
    schemas = go_tool_arguments()
    assert schemas["get_deployment"] == {"workspace_ref", "project_ref", "kind", "name", "operation_id"}
    text = (SKILL / "references" / "tools.md").read_text(encoding="utf-8")
    checked = 0
    for section in re.split(r"^## ", text, flags=re.M):
        tool = section.split("\n", 1)[0].strip()
        if tool not in schemas:
            continue
        table = section.split("| Argument |", 1)[1].split("\n\n", 1)[0]
        named = set()
        for row in table.splitlines()[2:]:
            named.update(re.findall(r"`([a-z_]+)`", row.strip("|").split("|")[0]))
        assert named == schemas[tool], f"{tool}: the reference lists {sorted(named)}, the server takes {sorted(schemas[tool])}"
        checked += 1
    assert checked == 8


# ── the templates declare what the provisioner reads ────────────────────────


@pytest.mark.parametrize("template", TEMPLATES)
def test_template_foundry_yaml_is_what_the_provisioner_reads(template):
    folder = SKILL / "templates" / template
    app = yaml.safe_load((folder / "foundry.yaml").read_text(encoding="utf-8"))["app"]
    assert set(app) == {"command", "port", "health_path", "lake_tables"}
    assert app["command"].startswith("foundry-app-run -- ")
    assert f"0.0.0.0:{app['port']}" in app["command"]
    assert app["health_path"] == "/healthz"
    assert declared_lake_tables(app) == ()  # no lake key unless tables are listed
    # the skill's own pre-push check reads the file the same way, with or without PyYAML
    assert check_app._read_app_plain((folder / "foundry.yaml").read_text(encoding="utf-8")) == app
    assert check_app.problems_in(app, folder) == ([], [])


def test_the_pre_push_check_reads_a_lake_table_list_and_catches_mistakes(tmp_path):
    text = ("app:\n  command: foundry-app-run -- gunicorn --bind 0.0.0.0:8080 app:app\n  port: 8080\n"
            "  health_path: /healthz\n  lake_tables:\n    - nyc.tlc_gold.daily_trips  # one per line\n")
    app = check_app._read_app_plain(text)
    assert app == yaml.safe_load(text)["app"]
    assert declared_lake_tables(app) == ("nyc.tlc_gold.daily_trips",)
    (tmp_path / "requirements.txt").write_text("Flask==3.1.3\nxgboost==3.2.0\n")
    errors, warnings = check_app.problems_in(app, tmp_path)
    assert errors == [] and "xgboost" in warnings[0]
    bad = dict(app, command="python app.py", port=9000, health_path="healthz", lake_tables=["daily_trips"])
    errors, _ = check_app.problems_in(bad, tmp_path)
    assert len(errors) == 4


@pytest.mark.parametrize("template", TEMPLATES)
def test_template_requirements_are_pinned_and_hold_no_model_library(template):
    pins = requirement_pins((SKILL / "templates" / template / "requirements.txt").read_text(encoding="utf-8"))
    assert "gunicorn" in pins and not MODEL_LIBRARIES & set(pins)


def test_both_templates_share_the_same_helper_files():
    for name in ("foundry_client.py", "features.py", "config.py"):
        assert (SKILL / "templates" / "flask" / name).read_bytes() == (SKILL / "templates" / "django" / name).read_bytes()


def test_templates_hold_no_address_or_key_of_a_real_installation():
    for path, content in package_skill.read_skill(SKILL).items():
        text = content.decode("utf-8")
        assert "splittingatom" not in text.lower(), path
        assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text.replace("0.0.0.0", "").replace("127.0.0.1", "")), path
        assert not re.search(r"\b(?:pk|sk|csk)_(?:live_)?[A-Za-z0-9]{8,}", text), path
        assert ".svc" not in text, path


# ── installable in Kaiju ─────────────────────────────────────────────────────


def test_the_skill_fits_kaijus_upload_rules():
    files = package_skill.read_skill(SKILL)
    assert package_skill.problems(files) == []
    assert len(files) <= package_skill.MAX_FILES
    assert len(package_skill.build_zip(files)) <= package_skill.MAX_ZIP_BYTES
    meta = package_skill.frontmatter(files["SKILL.md"])
    assert meta["name"] == "deploy-to-foundry" == SKILL.name  # Claude Code names a skill by its folder
    assert set(meta) == {"name", "description"}
    assert package_skill.build_zip(files) == package_skill.build_zip(dict(reversed(list(files.items()))))


def test_the_packager_refuses_what_kaiju_refuses():
    files = package_skill.read_skill(SKILL)
    renamed = dict(files, **{"SKILL.md": files["SKILL.md"].replace(b"name: deploy-to-foundry", b"name: Deploy to Foundry")})
    assert any("name must be lower case" in p for p in package_skill.problems(renamed))
    assert any("name must equal" in p for p in package_skill.problems(
        dict(files, **{"kaiju.skill.yaml": files["kaiju.skill.yaml"].replace(b"name: deploy-to-foundry", b"name: other")})))
    assert any("reserved" in p for p in package_skill.problems(dict(files, **{"Evals/cases.yaml": b"x"})))
    assert any("at most 200" in p for p in package_skill.problems(dict(files, **{f"x/{i}.txt": b"" for i in range(200)})))
    assert package_skill.problems({"README.md": b""}) == ["SKILL.md is missing from the skill's root"]
