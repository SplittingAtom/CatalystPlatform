# Skills for agents that use the platform

Skills here are written for agents outside the platform: a Kaiju agent, or
Claude Code. Each folder is one skill in the Agent Skills layout (`SKILL.md`
with `name` and `description` frontmatter, plus `references/`, `scripts/` and
`templates/`), and is used as it is by both.

They are not the catalog skills of Catalyst Agents, which live in
`docker/compute-runtimes/catalyst-agent-pi/catalog-skills/` and are seeded into
Foundry by the compute service. Nothing in this folder is seeded, built into an
image or rolled out: a skill reaches an agent only by the steps below.

| Skill | For |
|---|---|
| [deploy-to-foundry](deploy-to-foundry/SKILL.md) | Taking a model and a Flask or Django application from a sandbox to a working URL on Foundry, with git and the Foundry MCP task tools (CAT-394; spec "Foundry for Kaiju Agents", section 4.4) |

## Install in a Kaiju Workspace

1. Build the zip. The script checks Kaiju's upload rules first (at most 200
   files and 5 MiB, a slug `name`, a description of at most 1024 characters):

   ```bash
   python scripts/skills/package_skill.py skills/deploy-to-foundry -o /tmp/deploy-to-foundry.zip
   ```

2. In Kaiju: **Skills** → **Workbench** → **New draft** → **Upload a zip or
   SKILL.md**. Review the scan (the scripts' network calls and the package
   installs may be reported as cautions), then **Save version** as a **Team skill**. A team
   admin sets its access; **On by default** suits a Workspace whose agents
   deploy to Foundry.
3. The Workspace also needs, once: the Foundry connector (the Foundry MCP
   server), the git connection to the Foundry workspace's organization
   ([docs/workspaces/kaiju-git-connection.md](../docs/workspaces/kaiju-git-connection.md)),
   and `pypi.org` and `files.pythonhosted.org` on its Egress page, because a
   sandbox has no XGBoost, MLflow, Flask or Django.

`kaiju.skill.yaml` holds what the Skill Registry asks for (summary, license,
the hosts and packages the skill needs). Kaiju sets its `version` when a
version is saved.

## Use in Claude Code

Copy or link the folder into a skills directory Claude Code reads, keeping its
name:

```bash
ln -s "$PWD/skills/deploy-to-foundry" ~/.claude/skills/deploy-to-foundry     # or <project>/.claude/skills/
```

Claude Code also needs the Foundry MCP server connected and git credentials
for Foundry's git host.

## Keeping a skill true

`tests/unit/test_deploy_to_foundry_skill.py` fails when the skill's library
versions differ from the serving image
(`docker/compute-runtimes/mlserver/Dockerfile`), when it names a tool or an
argument the Foundry MCP server does not have, or when the package no longer
fits Kaiju's rules. The `skills` workflow starts both templates and checks
their health path, trains a model with the skill's script and loads it with the
serving image's packages. After changing a skill, upload the new zip to Kaiju
as its next version: nothing updates an installed copy by itself.
