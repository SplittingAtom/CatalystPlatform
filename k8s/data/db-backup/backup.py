"""Encrypt database dumps, store them in S3 and get them back (CAT-374).

    backup.py upload          encrypt every file of $WORK_DIR, store them as one set, prune old sets
    backup.py list            the complete sets, newest first
    backup.py fetch <set>     download a set ("latest" for the newest) and decrypt it into $WORK_DIR

A set is <prefix>/<UTC time>/ with one <file>.enc per dump and a manifest.json. The manifest is
written last, after every file was read back and decrypted, so a set without one is not complete.

The files are what `openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -salt` writes, so openssl and the
passphrase are enough to open them without this script.

Environment: BACKUP_S3_ENDPOINT, BACKUP_S3_BUCKET, BACKUP_S3_PREFIX, BACKUP_S3_ACCESS_KEY,
BACKUP_S3_SECRET_KEY, BACKUP_PASSPHRASE, WORK_DIR, KEEP_DAYS, KEEP_MIN.
"""

import hashlib
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.hazmat.primitives import hashes, padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITERATIONS = 600_000
STAMP = "%Y%m%dT%H%M%SZ"
SET_RE = re.compile(r"^\d{8}T\d{6}Z$")


def _cipher(passphrase: str, salt: bytes) -> Cipher:
    raw = PBKDF2HMAC(hashes.SHA256(), 48, salt, ITERATIONS).derive(passphrase.encode())
    return Cipher(algorithms.AES(raw[:32]), modes.CBC(raw[32:]))


def encrypt(data: bytes, passphrase: str) -> bytes:
    salt = os.urandom(8)
    pad = padding.PKCS7(128).padder()
    enc = _cipher(passphrase, salt).encryptor()
    return b"Salted__" + salt + enc.update(pad.update(data) + pad.finalize()) + enc.finalize()


def decrypt(data: bytes, passphrase: str) -> bytes:
    if data[:8] != b"Salted__":
        raise ValueError("not an encrypted backup file")
    dec = _cipher(passphrase, data[8:16]).decryptor()
    unpad = padding.PKCS7(128).unpadder()
    return unpad.update(dec.update(data[16:]) + dec.finalize()) + unpad.finalize()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Store:
    def __init__(self, s3, bucket: str, prefix: str, passphrase: str):
        if len(passphrase) < 24:
            raise ValueError("BACKUP_PASSPHRASE is shorter than 24 characters")
        if not prefix.strip("/"):
            raise ValueError("BACKUP_S3_PREFIX is empty")
        self.s3, self.bucket, self.prefix, self.passphrase = s3, bucket, prefix.strip("/") + "/", passphrase

    def _get(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=self.bucket, Key=self.prefix + key)["Body"].read()

    def _put(self, key: str, body: bytes) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=self.prefix + key, Body=body)

    def _keys(self) -> list[str]:
        """Every key below the prefix that belongs to a set, without the prefix."""
        keys: list[str] = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self.prefix):
            keys += [o["Key"][len(self.prefix):] for o in page.get("Contents", [])]
        return [k for k in keys if k.count("/") == 1 and SET_RE.match(k.split("/")[0])]

    def sets(self) -> list[str]:
        return sorted((k.split("/")[0] for k in self._keys() if k.endswith("/manifest.json")), reverse=True)

    def upload(self, work: Path, now: datetime) -> str:
        files = sorted(p for p in work.iterdir() if p.is_file())
        if not files:
            raise ValueError(f"nothing to back up in {work}")
        name, entries = now.strftime(STAMP), {}
        for path in files:
            plain = path.read_bytes()
            if not plain:
                raise ValueError(f"{path.name} is empty")
            self._put(f"{name}/{path.name}.enc", encrypt(plain, self.passphrase))
            if sha256(decrypt(self._get(f"{name}/{path.name}.enc"), self.passphrase)) != sha256(plain):
                raise ValueError(f"{path.name} did not read back as written")
            entries[path.name] = {"bytes": len(plain), "sha256": sha256(plain)}
        self._put(f"{name}/manifest.json", json.dumps({"created": now.isoformat(), "files": entries}, indent=1).encode())
        return name

    def prune(self, now: datetime, keep_days: int, keep_min: int) -> list[str]:
        """Delete sets older than keep_days, always keeping the keep_min newest complete ones."""
        if keep_days < 1 or keep_min < 1:
            raise ValueError("KEEP_DAYS and KEEP_MIN must be at least 1")
        limit = (now - timedelta(days=keep_days)).strftime(STAMP)
        keep = set(self.sets()[:keep_min])
        old = [k for k in self._keys() if k.split("/")[0] < limit and k.split("/")[0] not in keep]
        # The manifest goes first: a set that is half deleted must not look complete.
        for key in sorted(old, key=lambda k: not k.endswith("/manifest.json")):
            self.s3.delete_object(Bucket=self.bucket, Key=self.prefix + key)
        return sorted({k.split("/")[0] for k in old})

    def fetch(self, name: str, work: Path) -> str:
        if name == "latest":
            found = self.sets()
            if not found:
                raise ValueError("there is no complete backup")
            name = found[0]
        elif not SET_RE.match(name):
            raise ValueError(f"{name} is not the name of a set")
        for file, entry in json.loads(self._get(f"{name}/manifest.json"))["files"].items():
            plain = decrypt(self._get(f"{name}/{file}.enc"), self.passphrase)
            if sha256(plain) != entry["sha256"]:
                raise ValueError(f"{file} does not match its manifest")
            (work / Path(file).name).write_bytes(plain)
        return name


def main(args: list[str]) -> int:
    import boto3

    env = os.environ
    s3 = boto3.client(
        "s3",
        endpoint_url=env["BACKUP_S3_ENDPOINT"],
        aws_access_key_id=env["BACKUP_S3_ACCESS_KEY"],
        aws_secret_access_key=env["BACKUP_S3_SECRET_KEY"],
        region_name=env.get("BACKUP_S3_REGION", "us-east-1"),
    )
    store = Store(s3, env["BACKUP_S3_BUCKET"], env.get("BACKUP_S3_PREFIX", "catalyst"), env["BACKUP_PASSPHRASE"])
    work, now = Path(env.get("WORK_DIR", "/work")), datetime.now(timezone.utc)
    if args == ["upload"]:
        print("stored and read back:", store.upload(work, now))
        print("deleted as too old:", store.prune(now, int(env.get("KEEP_DAYS", "30")), int(env.get("KEEP_MIN", "7"))))
    elif args == ["list"]:
        print("\n".join(store.sets()) or "no complete backup")
    elif len(args) == 2 and args[0] == "fetch":
        print("fetched:", store.fetch(args[1], work))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
