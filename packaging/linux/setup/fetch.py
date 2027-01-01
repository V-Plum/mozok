"""The newest release from GitHub: is there one, and its files, with the signature checked before anything is unpacked."""
import json
import pathlib
import shutil
import ssl
import subprocess
import tarfile
import urllib.error
import urllib.request

import layout
import server
import signature
from words import Fail, t

NAME = "mozok-linux-x86_64.tar.gz"
SOURCE = pathlib.Path(__file__).resolve().parent / "source.json"      # {url, key}, written by stage_linux.py
LIMIT = 2 ** 30                      # no release is that large
TRY = "import aihome_cc, cryptography, duckdb, keyring, numpy, starlette, uvicorn, yaml"


def number(version: str) -> tuple:
    return tuple(int(x) for x in version.split("."))


def _open(url: str):
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozok"}), timeout=60, context=ssl.create_default_context(cafile=server.ROOTS))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise Fail(t(f"GitHub відповів помилкою {e.code}. Спробуйте пізніше.", f"GitHub answered with error {e.code}. Try later.")) from None
    except OSError as e:
        raise Fail(t("Не вдалося з'єднатися з GitHub: ", "Could not reach GitHub: ") + str(getattr(e, "reason", e))) from None


def newer(now: str) -> tuple | None:
    """(version, signature) of a release newer than this one; None - there is none, or it has no file for Linux."""
    got = _signature(NAME, "latest/download")
    return got if got and number(got[0]) > number(now) else None


def _signature(name: str, place: str) -> tuple | None:
    """(version, signature) of a file of a release; None - it is not there."""
    src = json.loads(SOURCE.read_text(encoding="utf-8"))
    got = _open(f"{src['url']}/{place}/{name}.sig")
    if not got:
        return None
    with got:
        sig = got.read(4096).strip()
    said = signature.comment(sig, src["key"])
    if said["file"] != name:
        raise Fail(t("Підписано інший файл: ", "Another file was signed: ") + said["file"][:80])
    return said["version"], sig


def signed(name: str, version: str) -> bytes:
    """The signature of a file of exactly this release."""
    got = _signature(name, f"download/v{version}")
    if not got or got[0] != version:
        raise Fail(t(f"У випуску {version} немає файла {name}.", f"Release {version} has no file {name}."))
    return got[1]


def get(version: str, sig: bytes, work: pathlib.Path) -> pathlib.Path:
    """Download into an empty folder of root's own, check, unpack; → the folder of the release."""
    archive = file(NAME, version, sig, work)
    with tarfile.open(archive) as z:
        z.extractall(work, filter="data")
    archive.unlink()
    place = work / f"mozok-{version}"
    if layout.release(place)["version"] != version:
        raise Fail(t("Усередині випуску — інша версія.", "There is another version inside the release."))
    return place


def file(name: str, version: str, sig: bytes, work: pathlib.Path) -> pathlib.Path:
    """One file of a release, downloaded into a folder of root's own and checked there."""
    src = json.loads(SOURCE.read_text(encoding="utf-8"))
    file = work / name
    got = _open(f"{src['url']}/download/v{version}/{name}")
    if not got:
        raise Fail(t(f"У випуску {version} немає файла {name}.", f"Release {version} has no file {name}."))
    try:
        with got, open(file, "wb") as f:
            size = 0
            while part := got.read(1 << 20):
                size += len(part)
                if size > LIMIT:
                    raise Fail(t("Файл випуску завеликий.", "The file of the release is too large."))
                f.write(part)
    except OSError as e:
        raise Fail(t("Завантаження перервалось: ", "The download was cut short: ") + str(e)) from None
    signature.check(file, sig, src["key"])
    return file


def try_out(place: pathlib.Path) -> None:
    """Do its Python and libraries start here? The processor or the system may be too old; nothing has been changed yet."""
    r = subprocess.run([place / "python/bin/python3", "-I", "-B", "-c", f"import sys; sys.path.insert(0, {str(place / 'core')!r}); {TRY}"],
                       capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if r.returncode:
        raise Fail(t("Ця версія Mozok на цьому комп'ютері не запускається: ", "This version of Mozok does not run on this computer: ") + (r.stderr.strip().splitlines() or [f"code {r.returncode}"])[-1][:300])


def empty(work: pathlib.Path) -> pathlib.Path:
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(mode=0o700)
    return work
