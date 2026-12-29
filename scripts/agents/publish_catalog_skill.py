"""Publish a new version of a CATALOG skill (catalog skills are seeded once per slug; there is no API).

Mirrors seed_catalog_skills + the new_version route: validates the bundle, skips when the digest is
unchanged, otherwise inserts version = latest + 1 and uploads the bundle. Agents load the latest
non-deprecated version per family; earlier versions stay as history. Runs inside a compute pod:

  scp -r <catalog-skills>/<slug> + this file to compute1, then
  sudo kubectl cp <dir> catalyst/<compute-pod>:/tmp/pub
  sudo kubectl exec -n catalyst <compute-pod> -- sh -c "cd /app && python /tmp/pub/publish_catalog_skill.py /tmp/pub/<slug> <slug>"          # dry run
  ... same with --apply

Usage: python publish_catalog_skill.py <skill_dir> <slug> [--apply]
"""
import sys
from pathlib import Path
from uuid import UUID
sys.path.insert(0, "/app")
from core.compute import agent_skills as sk
from models.agents import Principal, Scope, SkillScope
from services.compute.agent_skills_routes import get_skill_store, read_catalog_skill_dirs
from services.compute.agents import get_agents_repository

skill_dir, slug, apply = Path(sys.argv[1]), sys.argv[2], "--apply" in sys.argv
files = read_catalog_skill_dirs(skill_dir.parent)[slug]
meta, clean = sk.validate_bundle(files)
digest = sk.bundle_digest(clean)
repo, store = get_agents_repository(), get_skill_store()
latest = repo.latest_skill(SkillScope.CATALOG, None, slug)
print("latest:", latest and {"id": str(latest.id), "version": latest.version, "source": latest.source,
      "bundle_ref": latest.bundle_ref, "digest": (latest.frontmatter or {}).get("digest"),
      "files": (latest.frontmatter or {}).get("files"), "deprecated_at": latest.deprecated_at})
print("new: files", sorted(clean), "digest", digest, "default_enabled", meta.default_enabled)
if latest and (latest.frontmatter or {}).get("digest") == digest:
    print("unchanged; nothing to do"); sys.exit(0)
if not apply:
    print("dry run; pass --apply"); sys.exit(0)
if store is None:
    sys.exit("skill store unavailable")
version = (latest.version if latest else 0) + 1
scope = Scope(workspace_ref="catalog", principal=Principal(user_id=UUID(int=0)))
row = repo.create_skill(scope, skill_scope=SkillScope.CATALOG, slug=slug,
                        frontmatter={"name": meta.name, "description": meta.description, "files": sorted(clean),
                                     "default_enabled": meta.default_enabled, "digest": digest},
                        bundle_ref=None, version=version, source="seed")
try:
    ref = store.put(f"{row.id}/v{row.version}.tar.gz", sk.pack_bundle(clean), content_type="application/gzip")
except Exception:
    repo.delete_skill_row(row.id)  # only deletes a row with no bundle
    raise
row = repo.set_skill_bundle(row.id, ref)
print("published:", {"id": str(row.id), "version": row.version, "bundle_ref": row.bundle_ref})
