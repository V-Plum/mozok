"""Процеси операційної системи (AH-316): запуск без вікна, чи живий процес, перелік процесів — Windows і Linux.

Решта ядра бере це звідси й не питає, на якій системі працює. Стороннім пакетам тут не місце: модуль потрібен
ще до першого вікна й на голому сервері.
"""
from __future__ import annotations
import os
import pathlib
import shutil
import signal
import subprocess

# Прапорець CREATE_NO_WINDOW. Поза Windows будь-яке значення, крім нуля, — помилка subprocess, а вікон там і так немає.
NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# Табуляція — окремим знаком: в одинарних лапках PowerShell лишив би «`t» двома літерами, і перелік завжди був би порожній.
_PS_PROCS = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-CimInstance Win32_Process | Where-Object { $_.CommandLine } | "
             "ForEach-Object { '{0}{1}{2}' -f $_.ProcessId, [char]9, $_.CommandLine }")


def command_line(command: str):
    """Рядок команди — для subprocess так, як його виконав би CLI агента: у Windows — напряму, у Linux — через sh."""
    return command if os.name == "nt" else ["/bin/sh", "-c", command]


def login_shell() -> str:
    """Оболонка для вкладки термінала. У користувача служби вона часто «nologin»: тоді — bash або sh."""
    own = os.environ.get("SHELL", "")
    if own and os.path.basename(own) not in ("nologin", "false") and os.access(own, os.X_OK):
        return own
    return shutil.which("bash") or "/bin/sh"


def run_bounded(args: list[str], data: str, timeout: float, cwd: str, env: dict) -> tuple[int, str, str]:
    """(код, stdout, stderr) команди, якій дано `data` на вхід. Час справді обмежений: subprocess.run вбиває лише саму
    команду, а коли вона обгортка (`claude.cmd`), чекає на її нащадків без межі."""
    p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                         cwd=cwd, env=env, creationflags=NO_WINDOW, start_new_session=os.name != "nt")
    try:
        out, err = p.communicate(data, timeout=timeout)
    except BaseException:
        kill_tree(p)
        try:
            p.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass                              # нащадок пережив і це: його канали лишаються йому, а ми не чекаємо
        raise
    return p.returncode, out, err


def kill_tree(p: subprocess.Popen) -> None:
    """Зупинити процес, який ми запустили, разом із нащадками. У Linux він має бути запущений зі start_new_session."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, timeout=15, creationflags=NO_WINDOW)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        p.kill()
    except OSError:
        pass


def list_processes() -> list[tuple[int, str]]:
    """(pid, командний рядок) усіх процесів — одним прихованим запитом."""
    return _list_windows() if os.name == "nt" else _list_proc()


def _list_windows() -> list[tuple[int, str]]:
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_PROCS],
                       capture_output=True, timeout=30, creationflags=NO_WINDOW)
    out = []
    for line in r.stdout.decode("utf-8", errors="replace").splitlines():
        pid, _, cmd = line.partition("\t")
        if pid.strip().isdigit():
            out.append((int(pid), cmd))
    return out


def _list_proc(root: pathlib.Path = pathlib.Path("/proc")) -> list[tuple[int, str]]:
    out = []
    for d in root.iterdir():                  # немає /proc — OSError: «не знаю» — не те саме, що «процесів немає»
        if not d.name.isdigit():
            continue
        try:
            if d.stat().st_uid != os.getuid():       # чужий процес може назвати себе як завгодно; своїм службам він не рівня
                continue
            raw = (d / "cmdline").read_bytes()
        except OSError:                       # процес скінчився, поки читали перелік
            continue
        if raw:                               # порожньо — потік ядра системи або зомбі
            out.append((int(d.name), raw.rstrip(b"\0").replace(b"\0", b" ").decode("utf-8", "replace")))
    return out


def alive(pid: int) -> bool:
    """Чи працює процес із таким номером."""
    if pid <= 0:                              # на Linux 0 і від'ємні числа означали б групу процесів
        return False
    return _alive_windows(pid) if os.name == "nt" else _alive_posix(pid)


def _alive_windows(pid: int) -> bool:
    import ctypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x1000, False, pid)            # QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
    k.CloseHandle(ctypes.c_void_p(h))
    return code.value == 259                         # STILL_ACTIVE


def _alive_posix(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except PermissionError:                   # чужий процес, але він є
        pass
    except (OSError, OverflowError):
        return False
    try:                                      # зомбі вже скінчився, лише батько ще не забрав його код
        stat = pathlib.Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        return stat.rpartition(")")[2].split()[0] not in ("Z", "X")
    except (OSError, IndexError):
        return True
