"""Каталог готових плагінів (AH-189): їдуть разом із Mozok у теці plugin_catalog, «Додати» копіює теку до плагінів дому.

Лише описові: без коду, без дій і без завдань — тож каталог нічого не може зробити в домі, тільки стежити. Доданий плагін
вимкнено, доки людина не ввімкне його сама. Мережі каталог не торкається."""
from __future__ import annotations

import pathlib
import shutil

import yaml

HERE = pathlib.Path(__file__).parent / "plugin_catalog"


def _manifests() -> dict[str, dict]:
    out = {}
    for d in sorted(HERE.iterdir()) if HERE.is_dir() else []:
        f = d / "plugin.yaml"
        if f.is_file():
            out[d.name] = yaml.safe_load(f.read_text(encoding="utf-8"))
    return out


def offers(root: pathlib.Path) -> list[dict]:
    """Чого з каталогу ще немає серед плагінів дому."""
    return [{"id": pid, "name": str(m["name"]), "version": str(m.get("version") or ""), "summary": str(m.get("summary") or ""), "en": m.get("en") or {}}
            for pid, m in _manifests().items() if not (root / pid).exists()]


def add(pid: str, root: pathlib.Path) -> str:
    """Скопіювати плагін у теку дому. Повертає назву; ValueError — чому ні."""
    m = _manifests().get(pid)
    if m is None:
        raise ValueError("Такого плагіна в каталозі немає.")
    dst, tmp = root / pid, root / f".{pid}.adding"      # тека з крапкою для Mozok не плагін: недописаного він не побачить
    if dst.exists():
        raise ValueError("Плагін із такою назвою теки вже є.")
    try:
        root.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(HERE / pid, tmp)
        tmp.rename(dst)
    except OSError as e:
        shutil.rmtree(tmp, ignore_errors=True)
        raise ValueError(f"Не записано на диск: {e}") from None
    return str(m["name"])
