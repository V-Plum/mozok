"""Підпис у форматі minisign, як у Tauri, разовим ключем CI: python sign.py <ключ> <файл> <версія> [назва у підписі].

Запускається Python із самого Mozok: там є cryptography. Ключа ще немає — створює; друкує його публічну частину.
"""
import base64
import hashlib
import pathlib
import sys

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

b64 = lambda raw: base64.b64encode(raw).decode()
wrap = lambda *lines: b64(("\n".join(lines) + "\n").encode())


def main(keyfile, file, version, name=""):
    k = pathlib.Path(keyfile)
    if not k.exists():
        k.write_bytes(Ed25519PrivateKey.generate().private_bytes_raw())
    key = Ed25519PrivateKey.from_private_bytes(k.read_bytes())
    file = pathlib.Path(file)
    sig = key.sign(hashlib.blake2b(file.read_bytes()).digest())
    said = f"timestamp:1\tfile:{name or file.name}\tversion:{version}"
    pathlib.Path(f"{file}.sig").write_text(wrap("untrusted comment: CI", b64(b"ED" + b"CI-CI-CI" + sig), "trusted comment: " + said, b64(key.sign(sig + said.encode()))))
    print(wrap("untrusted comment: CI", b64(b"Ed" + b"CI-CI-CI" + key.public_key().public_bytes_raw())))


if __name__ == "__main__":
    main(*sys.argv[1:])
