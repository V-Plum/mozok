"""winget manifests for a published release.

    python -X utf8 scripts/winget.py 0.2.1 --out <folder>     # four YAML files under manifests/v/VPlum/Mozok/0.2.1
    winget validate --manifest <that folder>

Reads only the public GitHub release: the address of the installer and the SHA-256 GitHub counted for it. Sends
nothing. Submitting is a pull request to microsoft/winget-pkgs, made by a person (docs/RELEASING.md).
"""
import argparse
import json
import pathlib
import re
import sys
import urllib.request

REPO, ID, SCHEMA = "V-Plum/mozok", "VPlum.Mozok", "1.28.0"


# /R: тихий інсталятор закриває Mozok, а знову запускає його лише з цим ключем — інакше `winget upgrade` зупинив би нагляд.
def manifests(release: dict) -> dict[str, str]:
    """{ім'я файлу: вміст} з відповіді GitHub про випуск."""
    v = release["tag_name"].removeprefix("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+", v) or release.get("draft") or release.get("prerelease"):
        raise ValueError(f"not a plain published release: {release['tag_name']}")
    name = f"Mozok_{v}_x64-setup.exe"
    a = next((x for x in release["assets"] if x["name"] == name), None)
    if a is None:
        raise ValueError(f"no {name} in the release")
    sha = re.fullmatch(r"sha256:([0-9a-f]{64})", a.get("digest") or "")
    url = f"https://github.com/{REPO}/releases/download/v{v}/{name}"
    if not sha or a["browser_download_url"] != url:
        raise ValueError(f"{name}: unexpected address or no SHA-256")

    def page(kind: str, body: str) -> str:
        return (f"# yaml-language-server: $schema=https://aka.ms/winget-manifest.{kind}.{SCHEMA}.schema.json\n"
                f"PackageIdentifier: {ID}\nPackageVersion: {v}\n{body}ManifestType: {kind}\nManifestVersion: {SCHEMA}\n")

    return {
        f"{ID}.yaml": page("version", "DefaultLocale: en-US\n"),
        f"{ID}.installer.yaml": page("installer", f"""\
Platform:
- Windows.Desktop
MinimumOSVersion: 10.0.17763.0
InstallerType: nullsoft
Scope: user
InstallerSwitches:
  Custom: /R
UpgradeBehavior: install
ProductCode: Mozok
ReleaseDate: {release["published_at"][:10]}
Installers:
- Architecture: x64
  InstallerUrl: {url}
  InstallerSha256: {sha[1].upper()}
"""),
        f"{ID}.locale.en-US.yaml": page("defaultLocale", f"""\
PackageLocale: en-US
Publisher: Mozok
PublisherUrl: https://github.com/V-Plum
PublisherSupportUrl: https://github.com/{REPO}/issues
PackageName: Mozok
PackageUrl: https://github.com/{REPO}
License: Proprietary
LicenseUrl: https://github.com/{REPO}/blob/main/LICENSE
ShortDescription: Watches over a Home Assistant home and runs AI agents for it, with your approval.
Tags:
- home-assistant
- smart-home
- monitoring
ReleaseNotesUrl: https://github.com/{REPO}/releases/tag/v{v}
"""),
        f"{ID}.locale.uk-UA.yaml": page("locale", """\
PackageLocale: uk-UA
Publisher: Mozok
PackageName: Mozok
License: Власницька
ShortDescription: Доглядає за домом на Home Assistant і веде для нього агентів ШІ — з вашого дозволу.
"""),
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("version")
    p.add_argument("--out", type=pathlib.Path, required=True)
    o = p.parse_args()
    v = o.version.removeprefix("v")
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/tags/v{v}", headers={"User-Agent": "mozok-winget"})
    with urllib.request.urlopen(req, timeout=30) as r:
        files = manifests(json.load(r))
    out = o.out / "manifests" / "v" / "VPlum" / "Mozok" / v
    out.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
    print(out)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as e:
        sys.exit(str(e))
