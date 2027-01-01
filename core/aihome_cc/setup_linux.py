"""Чи придатний сервер Linux для агентів (AH-317): процесор, пам'ять, пісочниця. Рядки передстартової перевірки майстра.

Перевірка нічого не змінює: команди, що виправляють, потребують root, тож людина запускає їх на сервері сама.
Пісочницю пробуємо користувачем агентів і в їхній службі: в іншого вона могла б і працювати.
"""
from __future__ import annotations
import os
import platform

from . import machine

GB = 1 << 30
ENOUGH = int(3.5 * GB)               # Claude Code просить від 4 ГБ; частину пам'яті система лишає собі
BWRAP = "/usr/bin/bwrap"
TRY = [BWRAP, "--dev-bind", "/", "/", "--unshare-net", "/usr/bin/true"]      # власний простір імен — те, на чому спиняє AppArmor
X86 = ("x86_64", "amd64")

NO_AVX = ("Процесор не показує інструкцій AVX: Claude Code на ньому може не запуститись. Якщо це віртуальна машина, "
          "виберіть у її налаштуваннях тип процесора «host».")
NO_BWRAP = "Немає bubblewrap: у ньому Codex запускає команди, не даючи їм зайвого. На сервері: sudo apt install bubblewrap"
SHUT_BWRAP = ("bubblewrap встановлено, але система не дає йому працювати, тож Codex не зможе запускати команди в пісочниці. В Ubuntu 24.04 його "
              "спиняє AppArmor, потрібен профіль. На сервері: sudo apt install apparmor-profiles && sudo cp "
              "/usr/share/apparmor/extra-profiles/bwrap-userns-restrict /etc/apparmor.d/ && sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict")
DOWN = "Служба агентів не відповідає, тож пісочницю не перевірити. Подробиці — journalctl -u mozok-agent."


def has_avx(cpuinfo: str, arch: str) -> bool | None:
    """None — не дізнатись або питання не про цей процесор (ARM)."""
    flags = next((v.split() for k, _, v in (x.partition(":") for x in cpuinfo.splitlines()) if k.strip() == "flags"), None)
    return None if arch.lower() not in X86 or not flags else "avx" in flags


def computer(read=machine._read, arch: str = "") -> dict:
    """Процесор і пам'ять. Чого не дізнались, про те мовчимо."""
    bad, total = [], None
    try:
        if has_avx(read("/proc/cpuinfo"), arch or platform.machine()) is False:
            bad.append(NO_AVX)
    except OSError:
        pass
    try:
        total = machine.mem_of(read("/proc/meminfo"))[1]
        if total < ENOUGH:
            bad.append(f"Пам'яті {_gb(total)} ГБ: Claude Code просить щонайменше 4 ГБ. З меншою великі розмови можуть обриватись.")
    except (OSError, ValueError, KeyError, IndexError, ZeroDivisionError):
        pass
    if bad:
        return {"state": "warn", "detail": bad[0], **({"note": bad[1]} if len(bad) > 1 else {})}
    return {"state": "ok", "detail": f"Підходить для агентів, пам'яті {_gb(total)} ГБ"} if total else {"state": "info", "detail": "Не вдалося перевірити"}


def sandbox(run, have=lambda: os.path.isfile(BWRAP)) -> dict:
    """run(argv, вхід, секунди) → (код, вивід, помилки) — запуск на боці агентів."""
    if not have():
        return {"state": "warn", "detail": NO_BWRAP}
    try:
        code, _, err = run(TRY, "", 15)
    except Exception:                    # noqa: BLE001 — служба мовчить або не встигла: про саму пісочницю це нічого не каже
        return {"state": "info", "detail": DOWN}
    if code == 0:
        return {"state": "ok", "detail": "Працює: команди Codex ізольовано"}
    why = "".join(c for c in (err.strip().splitlines() or [""])[0][:200] if c.isprintable())      # слова самого bwrap: причина може бути й інша
    return {"state": "warn", "detail": SHUT_BWRAP, **({"note": why} if why else {})}


def _gb(n: int) -> str:
    return f"{n / GB:.1f}".replace(".", ",")
