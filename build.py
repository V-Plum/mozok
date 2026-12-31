"""Local release build of Mozok, signed with the update key when it is available.

    python build.py            # exe + NSIS installer + .sig
    python build.py --debug    # extra args go to `tauri build`

The key lives outside the repository (keys/README.md in the owner's workspace);
set MOZOK_KEYS_DIR to point elsewhere. Nothing secret is printed. Without the key no
update artifacts are produced; the app still checks for official releases.
"""
import json
import os
import pathlib
import subprocess
import sys

# Ключ підпису оновлень: тека з MOZOK_KEYS_DIR, інакше «keys» двома рівнями вище за репозиторій.
keys = pathlib.Path(os.environ.get("MOZOK_KEYS_DIR") or pathlib.Path(__file__).resolve().parents[2] / "keys")
key, pw = keys / "mozok_updater.key", keys / "mozok_updater.key.pass"
root = pathlib.Path(__file__).parent
app = pathlib.Path(__file__).parent / "app"
env, extra = dict(os.environ), []
if key.exists() and pw.exists():
    env["TAURI_SIGNING_PRIVATE_KEY"] = key.read_text(encoding="utf-8").strip()
    env["TAURI_SIGNING_PRIVATE_KEY_PASSWORD"] = pw.read_text(encoding="utf-8").strip()
else:                                    # чужа збірка: без підпису оновлень, щоб Tauri не вимагав ключа
    print(f"Signing key not found in {keys}: building unsigned (no update artifacts)")
    unsigned = app / "src-tauri" / "target" / "unsigned.conf.json"
    unsigned.parent.mkdir(parents=True, exist_ok=True)
    unsigned.write_text(json.dumps({"bundle": {"createUpdaterArtifacts": False}}), encoding="utf-8")
    extra = ["--config", "src-tauri/target/unsigned.conf.json"]
# Сторінки → Python і ядро для інсталятора (stage.py) → збірка. Ядро в розробницьких збірках не їде.
if subprocess.run(["bun", "run", "build"], cwd=app, shell=True).returncode or subprocess.run([sys.executable, "stage.py"], cwd=root).returncode:
    sys.exit("Stage failed")
sys.exit(subprocess.run(["bun", "run", "tauri", "build", "--config", "src-tauri/bundle.conf.json", *extra, *sys.argv[1:]],
                        cwd=app, env=env, shell=True).returncode)
