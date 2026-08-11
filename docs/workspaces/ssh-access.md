# SSH Access — Terminal & VS Code Remote-SSH

Every **running development Runtime** in Foundry exposes an SSH endpoint, so
you can work in it with a real terminal or attach a full local editor (VS
Code Remote-SSH, JetBrains Gateway, plain `ssh`/`scp`/`sftp`). Access is
**public-key only** — no passwords, no root login.

Supported development containers (all verified): **JupyterLab AI**,
**VS Code (code-server)**, **Marimo**, **Marimo AI**, and **n8n**.
Application, model, and agent Runtimes do not expose SSH.

## 1. Register your public key (once)

If you don't have a key yet, create one on your laptop:

```bash
ssh-keygen -t ed25519
```

Then register the public half (`~/.ssh/id_ed25519.pub`) in Foundry, either:

- **Settings → SSH keys** — paste the output of `cat ~/.ssh/id_ed25519.pub`,
  give it a name (e.g. "laptop"), Add; or
- the **key icon** on any running development Workload tile, which embeds the
  same key manager.

Keys are installed into your running development Runtimes within seconds and
into new ones as they start. RSA, ECDSA, and security-key (`sk-*`) types are
accepted alongside ed25519; DSA is rejected.

> These keys are for **container access only** — they are separate from any
> git/Forgejo SSH keys.

## 2. Connect

Click the **key icon** on a running development tile. The dialog shows your
Runtime's exact endpoint, ready to copy:

```bash
ssh -p <port> workspace@compute1.atom.splittingatom.io
```

The username is `workspace` (the `n8n` runtime uses `node`); the dialog
always shows the right one. Your project files are in `/home/workspace`,
which is the same persistent volume the in-browser editor uses.

Each Runtime gets its own port. The port **stays stable across
hibernate/resume**, so saved commands and editor configs keep working. (In
the rare case the port is taken while the Runtime was hibernated, a new one
is assigned — the dialog and API always show the current value.)

## 3. VS Code Remote-SSH

1. Install the **Remote — SSH** extension in your local VS Code.
2. Copy the `~/.ssh/config` block from the connect dialog — it looks like:

   ```
   Host foundry-<slug>
     HostName compute1.atom.splittingatom.io
     Port <port>
     User workspace
     StrictHostKeyChecking accept-new
   ```

   and append it to `~/.ssh/config` on your laptop.
3. In VS Code: **Connect to Host…** → `foundry-<slug>` → open the
   `/home/workspace` folder.

You now get local-editor ergonomics (extensions, debugger, terminals)
against the container's filesystem, packages, and injected lake
credentials. `scp`/`sftp`/`rsync` against the same host/port work too.

## API access

Everything the dialog shows is available programmatically (Bearer token or
API key, editor access to the Runtime required):

```bash
# Endpoint discovery — 409 with a reason unless the Runtime is a ready
# development type
GET https://foundry.atom.splittingatom.io/bff/runtimes/{id}/ssh
# → {host, port, user, ssh_command, ssh_config, has_keys, ...}

# Key management (your own keys only)
GET    /bff/me/workspace-ssh-keys
POST   /bff/me/workspace-ssh-keys        {"name": "...", "public_key": "ssh-ed25519 AAAA..."}
DELETE /bff/me/workspace-ssh-keys/{key_id}
```

The Runtime list DTO also carries `ssh_nodeport` for ready development
Runtimes.

## Revoking access

Delete the key in **Settings → SSH keys**. Running Runtimes are updated
within seconds; the key can no longer open new sessions anywhere. (Sessions
already established stay open — restart the Runtime to sever them.)

## Troubleshooting

| Symptom | Cause & fix |
|---|---|
| `Permission denied (publickey)` | The Runtime owner's registered keys are the only ones authorized. Confirm you're the owner, your key is listed in Settings → SSH keys, and you're passing the matching private key (`ssh -i`). Shared editors: use the in-browser Terminal instead. |
| `Connection refused` | The Runtime isn't running, or it predates SSH support and hasn't been restarted since — hibernate and resume it once. |
| `REMOTE HOST IDENTIFICATION HAS CHANGED` | Host keys are baked into the runtime image, so a platform image upgrade rotates them. Remove the stale line (`ssh-keygen -R "[compute1.atom.splittingatom.io]:<port>"`) and reconnect. |
| Session dies while idle | Idle Runtimes hibernate automatically (default 30 min). Resume from the portal — the port is unchanged, just reconnect. |
| Old runtime container without sshd | Runtimes provisioned from container versions older than JupyterLab AI v9 / Marimo AI v5 have no SSH daemon. Delete and re-provision (project files live on the volume and in git). |

## Security model

- Public-key auth only; password auth and root login are disabled in every
  runtime image, and accounts have no usable password.
- Only the **owner's** keys are authorized (v1). Shared editors can see the
  endpoint but their keys are not installed — they use the in-browser
  Terminal, which enforces platform permissions.
- The SSH port is reachable on the LAN via the cluster NodePort range; every
  other container port stays namespace-isolated.
