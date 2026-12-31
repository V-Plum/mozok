"""Маніфести winget: беруться лише зі звичайного опублікованого випуску, з точною адресою й сумою від GitHub (AH-215)."""
import copy
import pathlib
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import winget as w  # noqa: E402

ok = fail = 0


def check(name, cond):
    global ok, fail
    ok, fail = ok + bool(cond), fail + (not cond)
    if not cond:
        print("FAIL", name)


N = "Mozok_1.2.3_x64-setup.exe"
REL = {"tag_name": "v1.2.3", "draft": False, "prerelease": False, "published_at": "2026-12-31T10:00:00Z",
       "assets": [{"name": "latest.json", "digest": "sha256:" + "0" * 64, "browser_download_url": "x"},
                  {"name": N, "digest": "sha256:" + "ab" * 32, "browser_download_url": f"https://github.com/{w.REPO}/releases/download/v1.2.3/{N}"}]}


def refused(change):
    r = copy.deepcopy(REL)
    change(r)
    try:
        w.manifests(r)
    except ValueError:
        return True
    return False


docs = {k: yaml.safe_load(v) for k, v in w.manifests(REL).items()}
inst = docs[w.ID + ".installer.yaml"]
check("сума — інсталятора, а не іншого файлу", inst["Installers"][0]["InstallerSha256"] == "AB" * 32)
check("адреса — саме цієї версії", inst["Installers"][0]["InstallerUrl"].endswith(f"/v1.2.3/{N}"))
check("кожен файл про ту саму версію", all(d["PackageVersion"] == "1.2.3" and d["PackageIdentifier"] == w.ID for d in docs.values()))
check("після оновлення Mozok запускається знову", inst["InstallerSwitches"] == {"Custom": "/R"})
check("види файлів", sorted(d["ManifestType"] for d in docs.values()) == ["defaultLocale", "installer", "locale", "version"])
check("чернетка — ні", refused(lambda r: r.update(draft=True)))
check("попередній випуск — ні", refused(lambda r: r.update(prerelease=True)))
check("версія із суфіксом — ні", refused(lambda r: r.update(tag_name="v1.2.3-beta")))
check("без суми — ні", refused(lambda r: r["assets"][1].update(digest=None)))
check("чужа адреса — ні", refused(lambda r: r["assets"][1].update(browser_download_url="https://example.com/x.exe")))
check("без інсталятора — ні", refused(lambda r: r["assets"].pop()))
print(f"{ok} ok, {fail} fail")
sys.exit(bool(fail))
