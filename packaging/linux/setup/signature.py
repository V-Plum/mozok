"""The signature of a release: minisign, made with the same key as the updates of the Windows app (docs/RELEASING.md).

The signed comment names the file and the version, so an old or a different file cannot be passed off as a new release.
"""
import base64
import hashlib
import pathlib
import re

from words import Fail, t

COMMENT = b"trusted comment: "


def _bad() -> Fail:
    return Fail(t("Підпис випуску не збігається. Нічого не змінено.", "The signature of the release does not match. Nothing has been changed."))


def _line(text: bytes, n: int, size: int) -> bytes:
    raw = base64.b64decode(text.splitlines()[n], validate=True)
    if len(raw) != size:
        raise ValueError
    return raw


def comment(sig: bytes, key: str) -> dict:
    """What was signed, before the file itself is here: {file, version}. key - as in tauri.conf.json."""
    return _read(sig, key)[0]


def _read(sig: bytes, key: str) -> tuple:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        text = base64.b64decode(sig, validate=True)      # Tauri wraps the whole minisign file once more
        mine, its = _line(base64.b64decode(key), 1, 42), _line(text, 1, 74)
        line = text.splitlines()[2]
        if mine[:2] != b"Ed" or its[:2] != b"ED" or its[2:10] != mine[2:10] or not line.startswith(COMMENT):      # ED: the file is hashed first
            raise ValueError
        public = Ed25519PublicKey.from_public_bytes(mine[10:])
        public.verify(_line(text, 3, 64), its[10:] + line[len(COMMENT):])
        said = dict(x.split(":", 1) for x in line[len(COMMENT):].decode("utf-8").split("\t"))
        if not re.fullmatch(r"\d{1,6}\.\d{1,6}\.\d{1,6}", said["version"]) or not said["file"]:
            raise ValueError
    except (ValueError, IndexError, KeyError, InvalidSignature):
        raise _bad() from None
    return said, public, its[10:]


def check(file: pathlib.Path, sig: bytes, key: str) -> None:
    from cryptography.exceptions import InvalidSignature
    _, public, signed = _read(sig, key)
    h = hashlib.blake2b()
    with open(file, "rb") as f:
        while part := f.read(1 << 20):
            h.update(part)
    try:
        public.verify(signed, h.digest())
    except InvalidSignature:
        raise _bad() from None
