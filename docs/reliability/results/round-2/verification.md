# Round 2 — Runtime construction fixes, on-cluster verification (2026-07-26)

Images rebuilt and pushed to `git.atom.splittingatom.io/catalyst-containers`
(the registry pods actually pull from — deploy-compute-module.sh now defaults
there, ticket 260faff4):

- `workspace-claude-code:latest` → sha256:21274a5a65c7…
- `workspace-opencode:latest`    → sha256:89fb0ec9237a…

## claude-code (`r2-verify-claude`, fresh runtime, ready in <60s)

```
imageID: …workspace-claude-code@sha256:21274a5a…   (new digest pulled)
gosu workspace bash -lc 'command -v claude'  → /opt/claude-code/claude
claude --version                             → 2.1.220 (Claude Code)
grep -c claude-code ~/.bashrc                → 0   (no append-per-boot)
ttyd via ingress                             → HTTP 200
```

The "before" state (claude: command not found in the ttyd login shell) is
established analytically (Debian /etc/profile PATH reassignment + PVC-shadowed
~/.profile, confirmed by independent review) — the old image tag was already
replaced when live verification ran.

## opencode (`r2-verify-oc`, opencode-tui, ready in <60s)

```
imageID: …workspace-opencode@sha256:89fb0ec9…      (new digest pulled)
fail-fast guard present in /entrypoint.sh          (1 match)
gosu workspace bash -lc 'command -v opencode'      → /usr/bin/opencode (1.18.5)
ttyd via ingress                                   → HTTP 200
```

Both verification runtimes deleted + volumes purged. Frozen harness round-2
chain (create 100 + lifecycle 50) results land in this directory.
