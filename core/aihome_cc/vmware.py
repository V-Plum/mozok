"""Віртуальні машини VMware Workstation / Player на цьому комп'ютері (AH-183).

Навіщо: Home Assistant часто живе у віртуальній машині, і коли він не відповідає, відповідь — у VMware, а не в мережі.
Читання: перелік машин, їхній стан, налаштування, кінець vmware.log. Зміни (запуск, перезапуск, створення) робить
лише той, хто отримав згоду людини: майстер або схвалений запит агента. Видаляти й вимикати машини Mozok не вміє.
Картинку консолі vmrun віддає тільки з паролем гостьової системи, тож «консоль» — це вікно VMware на екрані.
"""
from __future__ import annotations
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import urllib.request
import zipfile

_NO_WINDOW = 0x08000000
_KEYS = {"displayname": "name", "memsize": "memory_mb", "numvcpus": "cpus", "firmware": "firmware", "guestos": "guest_os",
         "ethernet0.connectiontype": "network", "ethernet0.present": "network_card"}
STABLE = "https://version.home-assistant.io/stable.json"
RELEASE = "https://api.github.com/repos/home-assistant/operating-system/releases/tags/{v}"
NEED_GB = 40                       # образ росте до 32 ГБ; лишаємо запас


class VmError(Exception):
    """Текст для людини."""


def _install_dir() -> pathlib.Path | None:
    """Де встановлено VMware: реєстр, далі звичні теки."""
    places = []
    if os.name == "nt":
        import winreg
        for name in ("VMware Workstation", "VMware Player"):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\VMware, Inc.\{name}", 0, winreg.KEY_READ | view) as k:
                        places.append(winreg.QueryValueEx(k, "InstallPath")[0])
                except OSError:
                    pass
    for base in ("ProgramFiles(x86)", "ProgramFiles"):
        places += [os.path.join(os.environ.get(base, ""), "VMware", n) for n in ("VMware Workstation", "VMware Player", "VMware VIX")]
    return next((pathlib.Path(p) for p in places if p and pathlib.Path(p, "vmrun.exe").is_file()), None)


def read_vmx(path) -> dict[str, str]:
    """Налаштування машини: рядки «ключ = "значення"». Ключі — малими літерами."""
    try:
        raw = pathlib.Path(path).read_bytes()
    except OSError:
        return {}
    text = raw.decode("utf-8", "replace")
    return {m[1].lower(): m[2] for m in re.finditer(r'^\s*([\w.:\-]+)\s*=\s*"(.*)"\s*$', text, re.M)}


class Vmware:
    def __init__(self, folder: pathlib.Path | None = None, run=subprocess.run, appdata: str | None = None, popen=subprocess.Popen):
        self._dir, self._run, self._popen = folder, run, popen
        self._appdata = appdata if appdata is not None else os.environ.get("APPDATA", "")
        self.job: dict | None = None            # створення машини: {"state", "text", "pct"}
        self._lock = threading.Lock()

    @property
    def folder(self) -> pathlib.Path | None:
        return self._dir or _install_dir()

    def _vmrun(self, *args: str, timeout: float = 60) -> str:
        d = self.folder
        if d is None:
            raise VmError("VMware Workstation на цьому комп'ютері не знайдено.")
        try:
            r = self._run([str(d / "vmrun.exe"), "-T", "ws", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=_NO_WINDOW if os.name == "nt" else 0)
        except subprocess.TimeoutExpired:
            raise VmError("VMware не відповіла вчасно.") from None
        except OSError as e:
            raise VmError(f"VMware не запустилась: {e.strerror or e}") from None
        out = (r.stdout or "") + (r.stderr or "")
        if r.returncode:
            raise VmError("VMware відмовила: " + (out.strip().splitlines() or ["без пояснення"])[-1][:300])
        return out

    # ---- читання ----
    def _known(self) -> list[str]:
        """Машини з бібліотеки VMware."""
        out = []
        for f in ("inventory.vmls", "preferences.ini"):
            vals = read_vmx(os.path.join(self._appdata, "VMware", f))
            out += [v for k, v in vals.items() if v.lower().endswith(".vmx") and (k.endswith(".config") or k.endswith(".filename"))]
        return out

    def running(self) -> list[str]:
        return [l.strip() for l in self._vmrun("list").splitlines()[1:] if l.strip().lower().endswith(".vmx")]

    def list(self) -> list[dict]:
        if self.folder is None:
            return []
        live = {os.path.normcase(p): p for p in self.running()}
        paths = dict(live)
        for p in self._known():
            paths.setdefault(os.path.normcase(p), p)
        out = []
        for key, p in paths.items():
            v = read_vmx(p)
            if not v and key not in live:
                continue                                       # запис у бібліотеці лишився, а машини вже немає
            name = v.get("displayname") or pathlib.PureWindowsPath(p).stem
            out.append({"path": p, "name": name, "running": key in live, "ha": bool(re.search(r"hass|haos|home.?assistant", f"{name} {p}", re.I)),
                        **{new: v.get(old, "") for old, new in _KEYS.items() if new != "name"}})
        return sorted(out, key=lambda m: (not m["ha"], m["name"].lower()))

    def find(self, name: str) -> dict:
        """Машина за назвою або шляхом — лише з переліку, довільний шлях не приймається."""
        rows = [m for m in self.list() if name.strip().lower() in (m["name"].lower(), m["path"].lower())]
        if not rows:
            raise VmError("Такої віртуальної машини у VMware немає.")
        if len(rows) > 1:
            raise VmError("Машин із такою назвою кілька: вкажіть повний шлях.")
        return rows[0]

    def log(self, name: str, lines: int = 80) -> dict:
        m = self.find(name)
        try:
            with open(pathlib.Path(m["path"]).with_name("vmware.log"), "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 200_000))
                text = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            text = []
        return {**m, "log": [l[:300] for l in text[-max(1, min(lines, 300)):]]}

    # ---- зміни ----
    def start(self, name: str) -> str:
        m = self.find(name)
        if m["running"]:
            return f"«{m['name']}» уже працює."
        self._vmrun("start", m["path"], "nogui", timeout=120)
        return f"Віртуальну машину «{m['name']}» запущено. Home Assistant відповідає зазвичай за 1–3 хвилини."

    def restart(self, name: str) -> str:
        m = self.find(name)
        if not m["running"]:
            return self.start(name)
        self._vmrun("reset", m["path"], "soft", timeout=180)
        return f"Віртуальну машину «{m['name']}» перезапущено."

    def console(self, name: str) -> str:
        m, d = self.find(name), self.folder
        exe = next((d / n for n in ("vmware.exe", "vmplayer.exe") if (d / n).is_file()), None)
        if exe is None:
            raise VmError("Вікна VMware в цій установці немає.")
        self._popen([str(exe), m["path"]], close_fds=True)
        return f"Консоль «{m['name']}» відкрито у вікні VMware."

    # ---- нова машина з Home Assistant OS ----
    def plan_create(self, folder: str) -> dict:
        """Що саме буде створено. Нічого не змінює."""
        if self.folder is None:
            raise VmError("VMware Workstation на цьому комп'ютері не знайдено.")
        p = pathlib.Path(folder.strip().strip('"'))
        if not p.is_absolute() or str(p).startswith("\\\\") or len(p.parts) < 2:
            raise VmError("Вкажіть теку на диску цього комп'ютера, наприклад C:\\VMs\\home-assistant.")
        if p.exists() and (not p.is_dir() or any(p.iterdir())):
            raise VmError(f"Тека {p} вже не порожня. Вкажіть нову.")
        root = next((x for x in p.parents if x.exists()), None)
        if root is None:
            raise VmError("Такого диска немає.")
        free = shutil.disk_usage(root).free / 2**30
        if free < NEED_GB:
            raise VmError(f"На диску вільно {free:.0f} ГБ, потрібно щонайменше {NEED_GB}.")
        return {"folder": str(p), "memory_mb": 4096, "cpus": 2}

    def create(self, plan: dict, done=None) -> None:
        with self._lock:
            if self.job and self.job["state"] == "running":
                raise VmError("Створення вже триває.")
            self.job = {"state": "running", "text": "Дізнаюсь версію Home Assistant OS…", "pct": 0}
        threading.Thread(target=self._create, args=(plan, done), daemon=True, name="haos-vm").start()

    def _create(self, plan: dict, done) -> None:
        folder = pathlib.Path(plan["folder"])
        try:
            version, url, size, digest = image()
            folder.mkdir(parents=True, exist_ok=True)
            zip_path = folder / "haos.zip"
            self._download(url, zip_path, size, digest, version)
            self.job.update(text="Розпаковую образ…", pct=90)
            with zipfile.ZipFile(zip_path) as z:
                names = [n for n in z.namelist() if n.lower().endswith(".vmdk")]
                if len(names) != 1:
                    raise VmError("В архіві немає одного образу диска.")
                with z.open(names[0]) as src, open(folder / "home-assistant.vmdk", "wb") as dst:
                    shutil.copyfileobj(src, dst, 2**20)
            zip_path.unlink()
            vmx = folder / "home-assistant.vmx"
            vmx.write_text(vmx_text(plan["memory_mb"], plan["cpus"]), encoding="utf-8")
            self.job.update(text="Запускаю віртуальну машину…", pct=95)
            self._vmrun("start", str(vmx), "nogui", timeout=180)
            self.job.update(state="done", pct=100, text=f"Home Assistant OS {version} запущено. Перше завантаження триває до 20 хвилин; "
                                                      "адреса — http://homeassistant.local:8123")
        except VmError as e:
            self.job.update(state="failed", text=str(e))
        except Exception as e:              # noqa: BLE001 — мережа, диск
            self.job.update(state="failed", text=f"Не вдалося створити машину: {type(e).__name__}. Файли лишились у {folder}.")
        if done:
            done(self.job["state"] == "done", self.job["text"])

    def _download(self, url: str, path: pathlib.Path, size: int, digest: str, version: str) -> None:
        h, got = hashlib.sha256(), 0
        with urllib.request.urlopen(url, timeout=60) as r, open(path, "wb") as f:
            while chunk := r.read(2**20):
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                self.job.update(text=f"Завантажую Home Assistant OS {version}: {got >> 20} з {size >> 20} МБ", pct=int(got / size * 88))
        if h.hexdigest() != digest:
            path.unlink(missing_ok=True)
            raise VmError("Завантажений образ не збігся з контрольною сумою. Спробуйте ще раз.")


def _json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozok", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read(5_000_000))


def image(get=_json) -> tuple[str, str, int, str]:
    """(версія, адреса, розмір, sha256) чинного образу для VMware. Останній випуск на GitHub не годиться: він буває лише для Raspberry Pi."""
    v = str((get(STABLE).get("hassos") or {}).get("ova") or "")
    if not re.fullmatch(r"\d+\.\d+(\.\d+)?", v):
        raise VmError("Не вдалося дізнатися чинну версію Home Assistant OS.")
    a = next((a for a in get(RELEASE.format(v=v)).get("assets", []) if a.get("name") == f"haos_ova-{v}.vmdk.zip"), None)
    digest = str((a or {}).get("digest") or "")
    if a is None or not digest.startswith("sha256:") or not a["browser_download_url"].startswith("https://github.com/home-assistant/"):
        raise VmError(f"Образу Home Assistant OS {v} для VMware не знайдено.")
    return v, a["browser_download_url"], int(a["size"]), digest[7:]


def vmx_text(memory_mb: int, cpus: int) -> str:
    """Машина за інструкцією home-assistant.io: Linux 5.x 64-bit, UEFI, міст у домашню мережу, готовий диск."""
    rows = {".encoding": "UTF-8", "config.version": "8", "virtualHW.version": "16", "displayName": "home-assistant",
            "guestOS": "other5xlinux-64", "firmware": "efi", "uefi.secureBoot.enabled": "FALSE", "memsize": memory_mb, "numvcpus": cpus,
            "pciBridge0.present": "TRUE", "pciBridge4.present": "TRUE", "pciBridge4.virtualDev": "pcieRootPort", "pciBridge4.functions": "8",
            "sata0.present": "TRUE", "sata0:0.present": "TRUE", "sata0:0.fileName": "home-assistant.vmdk",
            "ethernet0.present": "TRUE", "ethernet0.connectionType": "bridged", "ethernet0.virtualDev": "e1000e", "ethernet0.addressType": "generated",
            "usb.present": "TRUE", "usb_xhci.present": "TRUE", "vmci0.present": "TRUE", "tools.syncTime": "TRUE"}
    return "".join(f'{k} = "{v}"\n' for k, v in rows.items())
