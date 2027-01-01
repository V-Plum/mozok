"""Те, що їде в інсталятор разом із вікном: власний Python і ядро (AH-159).

    python stage.py           # зібрати target/stage/{python,core}; незмінне не перебудовується
    python stage.py --lock    # перезняти точні версії з core/requirements.txt: на Windows — core/requirements.lock,
                              # на Linux (x86_64) — core/requirements-linux.lock (спільні пакети — тих самих версій,
                              # що у Windows, тож спершу Windows); pip знає залежності лише своєї системи

Python — офіційний embeddable-архів, залежності — лише з requirements.lock зі звіркою SHA-256. Python
ізольований (python313._pth): ні системного Python, ні PYTHONPATH користувача він не бачить.
Тека target/ не йде ні в git, ні в бекапи.
"""
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import venv
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
CORE = ROOT / "core"
OUT = ROOT / "app" / "src-tauri" / "target" / "stage"
PY = "3.13.14"
PY_SHA = "90b4e5b9898b72d744650524bff92377c367f44bd5fbd09e3148656c080ad907"
PTH = "python313.zip\n.\nLib\\site-packages\n..\\core\nimport site\n"


def python_dir() -> None:
    lock = (CORE / "requirements.lock").read_bytes()
    stamp = hashlib.sha256(PY_SHA.encode() + PTH.encode() + lock).hexdigest()
    dst, mark = OUT / "python", OUT / "python.stamp"
    if mark.is_file() and mark.read_text() == stamp and (dst / "pythonw.exe").is_file():
        print("python: без змін")
        return
    if sys.version_info[:2] != (3, 13):
        sys.exit("Збирати треба Python 3.13: колеса мають збігатися з вбудованим.")
    mark.unlink(missing_ok=True)
    shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True)
    raw = urllib.request.urlopen(f"https://www.python.org/ftp/python/{PY}/python-{PY}-embed-amd64.zip", timeout=120).read()
    if hashlib.sha256(raw).hexdigest() != PY_SHA:
        sys.exit("Архів Python не збігається з очікуваним SHA-256.")
    with tempfile.TemporaryDirectory() as tmp:
        z = pathlib.Path(tmp) / "p.zip"
        z.write_bytes(raw)
        zipfile.ZipFile(z).extractall(dst)
    (dst / "python313._pth").write_text(PTH, encoding="ascii")
    site = dst / "Lib" / "site-packages"
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--no-deps", "--require-hashes",
                    "--only-binary=:all:", "--target", str(site), "-r", str(CORE / "requirements.lock")], check=True)
    for junk in ("bin", "pythonwin", "PyWin32.chm"):      # приклади й редактор pywin32 ядру не потрібні
        p = site / junk
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    subprocess.run([str(dst / "python.exe"), "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash", str(site)], check=False)
    mark.write_text(stamp)
    print("python: зібрано")


def copy_core(dst: pathlib.Path) -> None:
    """Ядро й сторінка — те, що однакове для обох систем."""
    skip = shutil.ignore_patterns("__pycache__", "*.pyc", "*.bak*", "tests", "state", "logs", "*.lock", "requirements.txt")
    shutil.copytree(CORE, dst, ignore=skip)
    web = ROOT / "app" / "build"
    if not (web / "index.html").is_file():
        sys.exit("Спершу збірка сторінок: bun run build")
    shutil.copytree(web, dst / "web")


def core_dir() -> None:
    dst = OUT / "core"
    shutil.rmtree(dst, ignore_errors=True)
    copy_core(dst)
    # Скомпільоване — одразу в інсталятор: інакше Python допише __pycache__ під час роботи, деінсталятор про ці
    # файли не знатиме, і після видалення програми лишиться тека. Саме checked-hash: після повернення на
    # попередню версію її .py не збіжаться з новішим .pyc, і Python візьме .py. -s — без шляху машини збірки.
    subprocess.run([str(OUT / "python" / "python.exe"), "-m", "compileall", "-q", "-f", "--invalidation-mode", "checked-hash",
                    "-s", str(OUT), str(dst)], check=True)
    print("core: скопійовано")


def relock() -> None:
    win = sys.platform == "win32"
    if sys.version_info[:2] != (3, 13):
        sys.exit("Перезнімати треба Python 3.13: набір коліс залежить від версії.")
    with tempfile.TemporaryDirectory() as tmp:
        venv.create(tmp, with_pip=True)
        rep, same = pathlib.Path(tmp) / "r.json", pathlib.Path(tmp) / "same.txt"
        lines = [] if win else (CORE / "requirements.lock").read_text(encoding="utf-8").splitlines()
        same.write_text("\n".join(x.split(" --hash")[0] for x in lines if not x.startswith("#")), encoding="utf-8")
        subprocess.run([str(pathlib.Path(tmp) / ("Scripts/python.exe" if win else "bin/python")), "-m", "pip", "install", "--quiet", "--dry-run",
                        "--ignore-installed", "--only-binary=:all:", "--report", str(rep), "-c", str(same), "-r", str(CORE / "requirements.txt")], check=True)
        rows = json.loads(rep.read_text(encoding="utf-8"))["install"]
    where = "вбудованого Python 3.13 (win_amd64)" if win else "Python 3.13 у Linux (x86_64)"
    text = f"# Точне дерево залежностей ядра для {where}. Не правити руками: python stage.py --lock\n"
    for i in sorted(rows, key=lambda x: x["metadata"]["name"].lower()):
        text += f"{i['metadata']['name']}=={i['metadata']['version']} --hash=sha256:{i['download_info']['archive_info']['hashes']['sha256']}\n"
    (CORE / ("requirements.lock" if win else "requirements-linux.lock")).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if "--lock" in sys.argv:
        relock()
    else:
        python_dir()
        core_dir()
