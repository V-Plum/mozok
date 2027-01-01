"""Архів Mozok для Linux: власний Python, ядро, сторінка, юніти systemd і установник (AH-318).

    python3.13 stage_linux.py     # лише на Linux x86_64, після `bun run build`; → target/linux/mozok-linux-x86_64.tar.gz

Python — збірка python-build-standalone (потрібна лише glibc від 2.17), пакети — з core/requirements-linux.lock; і те, і те
звіряється за SHA-256. Версія — з aihome_cc/__init__.py.
"""
import hashlib
import json
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request

from stage import CORE, ROOT, copy_core

OUT = ROOT / "target" / "linux"
PACK = ROOT / "packaging" / "linux"
PY_TAG, PY = "20261215", "3.13.18"
PY_SHA = "ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7"
PY_URL = f"https://github.com/astral-sh/python-build-standalone/releases/download/{PY_TAG}/cpython-{PY}%2B{PY_TAG}-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
NAME = "mozok-linux-x86_64"
FORMAT = 1                         # розкладка випуску: packaging/linux/setup/layout.py
# Чого ядру не треба: вікна Tk, заголовки C, приклади, тести, сам pip.
JUNK = ("include", "share", "lib/pkgconfig", "lib/python3.13/test", "lib/python3.13/idlelib", "lib/python3.13/tkinter", "lib/python3.13/turtledemo",
        "lib/python3.13/ensurepip", "lib/python3.13/lib2to3", "lib/tcl*", "lib/tk*", "lib/libtcl*", "lib/libtk*", "lib/itcl*", "lib/thread*",
        "lib/python3.13/lib-dynload/_tkinter*", "lib/python3.13/config-*", "lib/python3.13/site-packages/pip*")


def python_dir(dst: pathlib.Path) -> None:
    raw = urllib.request.urlopen(PY_URL, timeout=300).read()
    if hashlib.sha256(raw).hexdigest() != PY_SHA:
        sys.exit("Архів Python не збігається з очікуваним SHA-256.")
    tar = dst.parent / "python.tar.gz"
    tar.write_bytes(raw)
    with tarfile.open(tar) as z:
        z.extractall(dst.parent, filter="data")          # усередині — одна тека python/
    tar.unlink()
    py = dst / "bin/python3"
    subprocess.run([py, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-deps", "--require-hashes", "--only-binary=:all:",
                    "-r", CORE / "requirements-linux.lock"], check=True)
    for pattern in JUNK:
        for p in dst.glob(pattern):
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    for p in (dst / "bin").iterdir():                    # команди пакетів пам'ятають теку збірки
        if not re.fullmatch(r"python3?(\.13)?", p.name):
            p.unlink()
    _compile(py, dst / "lib", "unchecked-hash")


def _compile(py: pathlib.Path, where: pathlib.Path, mode: str) -> None:
    """Скомпільоване їде в архіві: теку програми на сервері ніхто не змінює."""
    subprocess.run([py, "-m", "compileall", "-q", "-f", "--invalidation-mode", mode, "-s", where.parent.parent, where], check=mode != "unchecked-hash")


def build(version: str) -> pathlib.Path:
    top = OUT / f"mozok-{version}"
    updater = json.loads((ROOT / "app/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["plugins"]["updater"]      # той самий ключ підпису, що й у Windows
    shutil.rmtree(OUT, ignore_errors=True)
    top.mkdir(parents=True)
    python_dir(top / "python")
    copy_core(top / "core")
    _compile(top / "python/bin/python3", top / "core", "unchecked-hash")
    shutil.copytree(PACK / "setup", top / "setup", ignore=shutil.ignore_patterns("__pycache__"))
    (top / "setup/source.json").write_text(json.dumps({"url": "https://github.com/V-Plum/mozok/releases", "key": updater["pubkey"]}) + "\n", encoding="utf-8")
    (top / "units").mkdir()
    units = sorted(p.name for p in PACK.iterdir() if p.suffix in (".service", ".socket"))
    for u in units:
        shutil.copy(PACK / u, top / "units" / u)
    for name in ("mozok", "install"):
        shutil.copy(PACK / name, top / name)
        (top / name).chmod(0o755)
    shutil.copy(ROOT / "LICENSE", top / "LICENSE")
    (top / "release.json").write_text(json.dumps({"version": version, "arch": "x86_64", "format": FORMAT, "units": units}, indent=1) + "\n", encoding="utf-8")
    out = OUT / f"{NAME}.tar.gz"

    def nobody(i: tarfile.TarInfo) -> tarfile.TarInfo:   # хто й коли збирав, в архіві не лишається
        i.uid = i.gid = i.mtime = 0
        i.uname = i.gname = "root"
        return i
    with tarfile.open(out, "w:gz", compresslevel=6) as z:
        z.add(top, top.name, filter=nobody)
    print(f"{out}: {out.stat().st_size / 2**20:.0f} МБ")
    return out


if __name__ == "__main__":
    if sys.platform != "linux" or platform.machine() != "x86_64":
        sys.exit("Збирати треба на Linux x86_64.")
    build(re.search(r'(?m)^__version__ = "(.+)"$', (CORE / "aihome_cc/__init__.py").read_text(encoding="utf-8"))[1])
