"""Одна команда оновлює і службу, і вікно (AH-322); частина window_app.py, лише для CI, від root."""
import json
import os
import pathlib
import shutil
import tarfile
import tempfile

import package_update as pu
from package import OPT, sh

DEB = "mozok-desktop_amd64.deb"
SOURCE = OPT / "current/setup/source.json"


def newer(deb, version, tmp):
    """Той самий пакет з іншою версією."""
    top = tmp / ("deb-" + version)
    assert sh("dpkg-deb", "-R", deb, str(top)).returncode == 0
    control = top / "DEBIAN/control"
    control.write_text("".join("Version: %s\n" % version if x.startswith("Version:") else x for x in control.read_text().splitlines(True)))
    out = tmp / DEB
    assert sh("dpkg-deb", "--root-owner-group", "-Zgzip", "-z1", "-b", str(top), str(out)).returncode == 0
    shutil.rmtree(str(top))
    return out


def window():
    return sh("dpkg-query", "-W", "-f", "${Version}", "mozok-desktop").stdout.strip()


def update(check, deb):
    tmp = pathlib.Path(tempfile.mkdtemp(dir="/var/tmp"))
    os.chmod(str(tmp), 0o755)
    with tarfile.open("/usr/lib/mozok-desktop/mozok-linux-x86_64.tar.gz") as z:
        z.extractall(str(tmp))
    top, first = next(tmp.glob("mozok-*")), window()
    check("the window and the service are of one version", first == pu.version(), (first, pu.version()))
    (tmp / "x").write_text("x")
    key = sh(str(top / "python/bin/python3"), str(pathlib.Path(__file__).parent / "sign.py"), str(tmp / "key"), str(tmp / "x"), "1.0.0").stdout.strip()
    source = json.dumps({"url": "http://127.0.0.1:%d" % pu.PORT, "key": key})
    SOURCE.write_text(source)
    (top / "setup/source.json").write_text(source)               # нова служба далі питає там само
    shop = pu.Releases(top, tmp)

    shop.publish("99.1.0")                                       # випуск, у якому пакета вікна немає
    r, last = pu.update()
    check("no package in the release: the service is updated, and the command says what became of the window",
          r.returncode == 0 and last["result"] == "updated" and pu.version() == "99.1.0" and window() == first and DEB in last.get("window_why", "") and DEB in r.stderr, (r, last))

    file = shutil.copy(str(newer(deb, "99.1.0", tmp)), str(shop.web / "download/v99.1.0" / DEB))
    shop.sign(file, "99.0.9", DEB)
    r, last = pu.update()
    check("a signature for another version is refused", window() == first and last.get("window_why") and last["result"] == "none", (r, last))
    shop.sign(file, "99.1.0", DEB)
    r, last = pu.update()
    check("the next time the window catches up, though the service has nothing to do", r.returncode == 0 and last["result"] == "none" and window() == "99.1.0" and last.get("window") == "99.1.0", (r, last))

    shop.publish("99.1.1")
    file = shutil.copy(str(newer(deb, "99.1.1", tmp)), str(shop.web / "download/v99.1.1" / DEB))
    shop.sign(file, "99.1.1", DEB)
    r, last = pu.update()
    check("one command updates both", r.returncode == 0 and last["result"] == "updated" and pu.version() == window() == "99.1.1", (r, last))
    shutil.rmtree(str(tmp), ignore_errors=True)
