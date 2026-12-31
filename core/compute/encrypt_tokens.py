"""Encrypt the Runtime URL tokens that were stored readable (CAT-424).

    python -m core.compute.encrypt_tokens            count them, change nothing
    python -m core.compute.encrypt_tokens --apply    encrypt them

Run it in the compute pod, once COMPUTE_TOKEN_ENCRYPTION_KEY is set on both api
and compute and every old pod is gone: a pod without the key cannot read an
encrypted token. The tokens themselves do not change, so Runtimes keep running
and their addresses keep working. Prints counts, never a token. Can be run again.
"""

from __future__ import annotations

import sys
from typing import Any

from core.compute.config import get_compute_settings
from core.compute.provisioner import _decrypt_token, _encrypt_token


def encrypt_stored(cursor: Any, key: str, apply: bool) -> tuple[int, int]:
    """(readable tokens found, tokens encrypted)."""
    if not key:
        raise ValueError("COMPUTE_TOKEN_ENCRYPTION_KEY is not set")
    cursor.execute("SELECT id, access_token_enc FROM compute_workspaces "
                   "WHERE access_token_enc IS NOT NULL AND access_token_enc NOT LIKE 'fernet:%'")
    rows = cursor.fetchall()
    changed = 0
    for row in rows:
        old = row["access_token_enc"]
        token = _decrypt_token(old, key)
        new = _encrypt_token(token, key)
        if _decrypt_token(new, key) != token:
            raise ValueError("an encrypted token did not read back; nothing was changed")
        if apply:
            # Only if nobody replaced it meanwhile.
            cursor.execute("UPDATE compute_workspaces SET access_token_enc = %s "
                           "WHERE id = %s AND access_token_enc = %s", (new, row["id"], old))
            changed += cursor.rowcount
    return len(rows), changed


def main(args: list[str]) -> int:
    if args not in ([], ["--apply"]):
        print(__doc__)
        return 2
    from api.routes.workspaces import get_repository

    with get_repository()._get_cursor() as cursor:  # noqa: SLF001  one transaction
        found, changed = encrypt_stored(cursor, get_compute_settings().token_encryption_key, bool(args))
    print(f"readable tokens: {found}, encrypted now: {changed}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
