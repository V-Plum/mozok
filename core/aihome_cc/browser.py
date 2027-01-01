"""Відкрити сторінку у браузері людини (AH-299).

Оболонка тримає ядро у зв'язці процесів, яка закривається разом із Mozok. Браузер, запущений просто з ядра, потрапив би
в ту саму зв'язку, і вихід із Mozok закрив би його з усіма вкладками. Тому у Windows адресу відкриває Провідник: про це
його просять через COM, і нова програма стає його нащадком, а не нашим.
"""
from __future__ import annotations
import logging
import os
import webbrowser

_SHELL_WINDOWS = "{9BA05972-F6A8-11CF-A442-00A0C90A8F39}"
_DESKTOP, _NEED_DISPATCH = 8, 1


def _by_explorer(url: str) -> None:
    import pythoncom
    from win32com.client import VARIANT, Dispatch
    pythoncom.CoInitialize()
    try:
        hwnd = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
        desktop = Dispatch(_SHELL_WINDOWS).FindWindowSW(0, None, _DESKTOP, hwnd, _NEED_DISPATCH)
        Dispatch(desktop).Document.Application.ShellExecute(url)
        desktop = None
    finally:
        pythoncom.CoUninitialize()


def open_page(url: str) -> bool:
    """Лише адреси сторінок: рядок іде в оболонку Windows, і шлях до програми вона запустила б."""
    if not url.startswith(("http://", "https://")):
        raise ValueError("не адреса сторінки")
    if os.name != "nt":
        return bool(webbrowser.open(url))
    try:
        _by_explorer(url)
    except Exception as e:                # noqa: BLE001 — Провідник не працює: краще так, ніж ніяк, хоча такий браузер закриється разом із Mozok
        logging.getLogger("aihome_cc").warning("браузер: Провідник не відкрив сторінку (%r), відкриваю напряму", e)
        os.startfile(url)
    return True
