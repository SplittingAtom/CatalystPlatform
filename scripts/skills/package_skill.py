"""Check a skill folder against Kaiju's upload rules and write it as a zip.

    python scripts/skills/package_skill.py skills/deploy-to-foundry            # check only
    python scripts/skills/package_skill.py skills/deploy-to-foundry -o /tmp/deploy-to-foundry.zip

The zip is what a person uploads in Kaiju (Skills, Workbench, New draft, Upload
a zip or SKILL.md). The rules are Kaiju's own, copied from its repository
(`services/server/src/skills/limits.ts`, `skill-md.ts` and
`packages/protocol/src/skill-package/`): at most 200 files and 5 MiB zipped, a
SKILL.md whose frontmatter has a slug `name` and a `description` of at most
1024 characters, and a `kaiju.skill.yaml` that names the same skill. The same
folder works unchanged as a Claude Code skill.

The zip is byte-for-byte reproducible: files are stored uncompressed, in sorted
order, with a fixed date.
"""

from __future__ import annotations

import argparse
import io
import re
import sys
import zipfile
from pathlib import Path

import yaml

MAX_FILES = 200
MAX_ZIP_BYTES = 5 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_SKILL_MD_BYTES = 100 * 1024
MAX_PATH_BYTES = 240
MAX_DESCRIPTION = 1024
MAX_SUMMARY = 280
SKILL_NAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,62}[a-z0-9])?$")
SEMVER = re.compile(r"^\d{1,9}\.\d{1,9}\.\d{1,9}$")
FRONTMATTER = re.compile(r"^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)")
MANIFEST = "kaiju.skill.yaml"
RESERVED_ROOT = {"skill.md": "SKILL.md", "evals": "evals", MANIFEST: MANIFEST,
                 "kobe.skill.yaml": "kobe.skill.yaml", "provenance.json": "provenance.json"}
MANIFEST_KEYS = {"apiVersion", "name", "version", "summary", "tags", "license", "maintainers",
                 "capabilities", "compatibility", "changelog"}
SKIP_DIRS = {"__pycache__"}


def read_skill(folder: Path) -> dict[str, bytes]:
    """Every file of the skill, by its path inside the package."""
    files: dict[str, bytes] = {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"{path.relative_to(folder)}: symlinks are not allowed in a skill package")
        if not path.is_file() or SKIP_DIRS & set(path.relative_to(folder).parts) or path.suffix == ".pyc":
            continue
        files[path.relative_to(folder).as_posix()] = path.read_bytes()
    return files


def frontmatter(skill_md: bytes) -> dict:
    match = FRONTMATTER.match(skill_md.decode("utf-8").lstrip("\ufeff"))
    if not match:
        raise ValueError("SKILL.md must start with a YAML frontmatter block between --- lines")
    data = yaml.safe_load(match.group(1))
    if not isinstance(data, dict):
        raise ValueError("the SKILL.md frontmatter must be a mapping with name and description")
    return data


def problems(files: dict[str, bytes]) -> list[str]:
    """Everything Kaiju would refuse the package for; empty when it is acceptable."""
    found: list[str] = []
    if "SKILL.md" not in files:
        return ["SKILL.md is missing from the skill's root"]
    if len(files) > MAX_FILES:
        found.append(f"{len(files)} files: Kaiju accepts at most {MAX_FILES}")
    if sum(map(len, files.values())) > MAX_UNCOMPRESSED_BYTES:
        found.append("the files are larger than 25 MiB in all")
    if len(files["SKILL.md"]) > MAX_SKILL_MD_BYTES:
        found.append("SKILL.md is larger than 100 KiB")
    folded: dict[str, str] = {}
    for name, content in files.items():
        if len(name.encode("utf-8")) > MAX_PATH_BYTES:
            found.append(f"{name}: the path is longer than {MAX_PATH_BYTES} bytes")
        if len(content) > MAX_FILE_BYTES:
            found.append(f"{name}: larger than 10 MiB")
        if not re.fullmatch(r"[A-Za-z0-9._/-]+", name) or any(p in ("", ".", "..") for p in name.split("/")):
            found.append(f"{name}: use letters, digits, '.', '_' and '-' in file names")
        root = name.split("/")[0]
        if root.lower() in RESERVED_ROOT and root != RESERVED_ROOT[root.lower()]:
            found.append(f"{name}: {root!r} is a case variant of a reserved name")
        if name == "provenance.json":
            found.append("provenance.json is written by Kaiju and may not be in an upload")
        if name.lower() in folded:
            found.append(f"{name} and {folded[name.lower()]} differ only by letter case")
        folded[name.lower()] = name
    if MANIFEST in files and "kobe.skill.yaml" in files:
        found.append("keep one of kaiju.skill.yaml and kobe.skill.yaml")
    try:
        meta = frontmatter(files["SKILL.md"])
    except (ValueError, yaml.YAMLError, UnicodeDecodeError) as error:
        return found + [str(error)]
    name, description = meta.get("name"), meta.get("description")
    if not isinstance(name, str) or not SKILL_NAME.match(name):
        found.append("SKILL.md: name must be lower case letters, digits and hyphens (up to 64 characters)")
    if not isinstance(description, str) or not description.strip() or len(description) > MAX_DESCRIPTION:
        found.append(f"SKILL.md: description is required (up to {MAX_DESCRIPTION} characters)")
    if MANIFEST in files:
        try:
            manifest = yaml.safe_load(files[MANIFEST].decode("utf-8"))
        except (yaml.YAMLError, UnicodeDecodeError) as error:
            return found + [f"{MANIFEST}: {error}"]
        if not isinstance(manifest, dict):
            return found + [f"{MANIFEST}: must be a mapping"]
        unknown = sorted(set(manifest) - MANIFEST_KEYS)
        if unknown:
            found.append(f"{MANIFEST}: unknown keys {', '.join(unknown)}")
        if manifest.get("apiVersion") != "kobe.dev/skill/v1":
            found.append(f"{MANIFEST}: apiVersion must be kobe.dev/skill/v1")
        if manifest.get("name") != name:
            found.append(f"{MANIFEST}: name must equal the SKILL.md name")
        if not SEMVER.match(str(manifest.get("version", ""))):
            found.append(f"{MANIFEST}: version must be MAJOR.MINOR.PATCH")
        summary = manifest.get("summary")
        if not isinstance(summary, str) or not 1 <= len(summary.strip()) <= MAX_SUMMARY:
            found.append(f"{MANIFEST}: summary is required (up to {MAX_SUMMARY} characters)")
    return found


def build_zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 12, 0, 0))
            info.external_attr = 0o644 << 16
            archive.writestr(info, files[name])
    return buffer.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description="Check a skill against Kaiju's upload rules and zip it.")
    parser.add_argument("folder", type=Path)
    parser.add_argument("-o", "--output", type=Path, help="write the zip here")
    args = parser.parse_args()
    files = read_skill(args.folder)
    found = problems(files)
    data = build_zip(files)
    if len(data) > MAX_ZIP_BYTES:
        found.append(f"the zip is {len(data)} bytes: Kaiju accepts at most {MAX_ZIP_BYTES}")
    for problem in found:
        print(f"FAIL: {problem}")
    if found:
        return 1
    print(f"ok: {len(files)} files, {len(data)} bytes zipped (limits: {MAX_FILES} files, {MAX_ZIP_BYTES} bytes)")
    if args.output:
        args.output.write_bytes(data)
        print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
