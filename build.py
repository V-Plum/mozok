"""Local release build of Mozok, signed with the update key.

    python build.py            # exe + NSIS installer + .sig
    python build.py --debug    # extra args go to `tauri build`

The key lives outside the repository (keys/README.md in the owner's workspace);
set MOZOK_KEYS_DIR to point elsewhere. Nothing secret is printed.
"""
import os
import pathlib
import subprocess
import sys

# Ключ підпису оновлень: тека з MOZOK_KEYS_DIR, інакше «keys» двома рівнями вище за репозиторій.
keys = pathlib.Path(os.environ.get("MOZOK_KEYS_DIR") or pathlib.Path(__file__).resolve().parents[2] / "keys")
key, pw = keys / "mozok_updater.key", keys / "mozok_updater.key.pass"
if not key.exists() or not pw.exists():
    sys.exit(f"Signing key not found in {keys}")
env = dict(os.environ)
env["TAURI_SIGNING_PRIVATE_KEY"] = key.read_text(encoding="utf-8").strip()
env["TAURI_SIGNING_PRIVATE_KEY_PASSWORD"] = pw.read_text(encoding="utf-8").strip()
root = pathlib.Path(__file__).parent
app = pathlib.Path(__file__).parent / "app"
# Сторінки → Python і ядро для інсталятора (stage.py) → збірка. Ядро в розробницьких збірках не їде.
if subprocess.run(["bun", "run", "build"], cwd=app, shell=True).returncode or subprocess.run([sys.executable, "stage.py"], cwd=root).returncode:
    sys.exit("Stage failed")
sys.exit(subprocess.run(["bun", "run", "tauri", "build", "--config", "src-tauri/bundle.conf.json", *sys.argv[1:]],
                        cwd=app, env=env, shell=True).returncode)
