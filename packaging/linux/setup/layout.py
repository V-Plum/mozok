"""Where everything lies, and how a release gets there.

    /opt/mozok/releases/<version>/    the program; root owns it and nobody else can write to it
    /opt/mozok/current                a link to the release in use
    /usr/local/lib/systemd/system     the units; /etc stays for the owner's own changes
    /etc/mozok/vault.key              the key to the password store
    /var/lib/mozok, /var/lib/mozok-agent    data of the core and of the agents
    /var/lib/mozok-update             what the updater remembers (record.py)

Root never reads or writes inside the two data folders: their owners could put a link there.
"""
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import tempfile

from words import Fail, t

OPT = pathlib.Path("/opt/mozok")
RELEASES, CURRENT, RECOVER = OPT / "releases", OPT / "current", OPT / "recover"
UNITS = pathlib.Path("/usr/local/lib/systemd/system")
COMMAND = pathlib.Path("/usr/local/bin/mozok")
ETC = pathlib.Path("/etc/mozok")
CORE, AGENT = pathlib.Path("/var/lib/mozok"), pathlib.Path("/var/lib/mozok-agent")
PARTS = ("python", "core", "setup", "units", "mozok", "install", "release.json", "LICENSE")
VERSION = re.compile(r"\d{1,6}\.\d{1,6}\.\d{1,6}")
FORMAT = 1                           # layout of a release; a newer one may need a step in between


def run(*argv: str, ok: bool = False) -> subprocess.CompletedProcess:
    """ok: a failure is for the caller to judge."""
    r = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if r.returncode and not ok:
        raise Fail(f"{' '.join(argv)}: {(r.stderr or r.stdout).strip()[:600]}")
    return r


def release(folder: pathlib.Path) -> dict:
    """What lies in a folder: {version, arch, format, units}."""
    try:
        r = json.loads((folder / "release.json").read_text(encoding="utf-8"))
        good = VERSION.fullmatch(r["version"]) and r["format"] == FORMAT and all(re.fullmatch(r"mozok[a-z0-9-]*\.(service|socket)", u) for u in r["units"])
    except (OSError, ValueError, KeyError, TypeError):
        good = False
    if not good:
        raise Fail(t("Це не випуск Mozok або він пошкоджений: ", "This is not a Mozok release, or it is damaged: ") + str(folder))
    return r


def installed() -> str | None:
    """The version in use."""
    try:
        return release(CURRENT.resolve(strict=True))["version"]
    except FileNotFoundError:
        return None


def _flush(path: pathlib.Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _copy(src: pathlib.Path, dst: pathlib.Path, top: pathlib.Path) -> None:
    """Files, folders and links that stay inside. Owner and mode are ours, whatever they were in the archive."""
    st = os.lstat(src)
    if stat.S_ISLNK(st.st_mode):
        to = os.readlink(src)
        if os.path.isabs(to) or not (src.parent / to).resolve().is_relative_to(top):
            raise Fail(t("Посилання веде за межі випуску: ", "A link leads out of the release: ") + str(src))
        os.symlink(to, dst)
    elif stat.S_ISDIR(st.st_mode):
        os.mkdir(dst, 0o755)
        os.chmod(dst, 0o755)
        for name in sorted(os.listdir(src)):
            _copy(src / name, dst / name, top)
    elif stat.S_ISREG(st.st_mode):
        shutil.copyfile(src, dst)
        os.chmod(dst, 0o755 if st.st_mode & 0o100 else 0o644)
    else:
        raise Fail(t("Зайвий файл у випуску: ", "An unexpected file in the release: ") + str(src))


def put(src: pathlib.Path) -> pathlib.Path:
    """Copy a release into its place. It is not in use until `switch`."""
    src = src.resolve()
    place = RELEASES / release(src)["version"]
    for d in (OPT, RELEASES):
        d.mkdir(mode=0o755, exist_ok=True)
        os.chown(d, 0, 0)
        os.chmod(d, 0o755)
    for old in RELEASES.glob(".new-*"):  # a copy that was cut short
        shutil.rmtree(old)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=".new-", dir=RELEASES))
    try:
        for name in PARTS:
            _copy(src / name, tmp / name, src)
        os.chmod(tmp, 0o755)
        os.sync()
        if place.exists():
            shutil.rmtree(place)
        os.rename(tmp, place)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    _flush(RELEASES)
    return place


def switch(place: pathlib.Path) -> None:
    """Make a release the one in use, in one step."""
    link(CURRENT, place)


def link(name: pathlib.Path, place: pathlib.Path) -> None:
    tmp = OPT / ("." + name.name)
    tmp.unlink(missing_ok=True)
    os.symlink(place.relative_to(OPT), tmp)
    os.replace(tmp, name)
    _flush(OPT)
