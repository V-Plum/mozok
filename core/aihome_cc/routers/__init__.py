"""Роутери (AH-181): договір — base.Router, готові — UniFi, Asus, TP-Link (Archer, Deco, Omada); інші додають сюди або плагіном (docs/ROUTERS.md)."""
from __future__ import annotations

from .asus import Asus
from .base import CAPS, Http, Router, RouterAuth, RouterBusy, RouterCert, RouterError  # noqa: F401
from .omada import Omada
from .tplink import Archer, Deco
from .unifi import UniFi

TYPES: dict[str, type[Router]] = {c.id: c for c in (UniFi, Asus, Archer, Deco, Omada)}


def register(cls: type[Router]) -> None:
    """Додати вид роутера. Перевіряє договір одразу, а не під час першого запиту."""
    problems = check(cls)
    if problems:
        raise RouterError("; ".join(problems))
    if cls.id in TYPES and TYPES[cls.id] is not cls:
        raise RouterError(f"вид роутера «{cls.id}» уже є")
    TYPES[cls.id] = cls


def check(cls) -> list[str]:
    """Чи клас відповідає договору. Порожньо — так."""
    out = []
    if not (isinstance(cls, type) and issubclass(cls, Router)):
        return ["клас роутера має походити від Router"]
    if not cls.id or not cls.title:
        out.append("потрібні id і title")
    if set(cls.fields) - {"user", "password"} or "password" not in cls.fields:
        out.append("fields: password і, за потреби, user")
    if not isinstance(cls.labels, dict) or set(cls.labels) - set(cls.fields):
        out.append("labels: назви лише для полів із fields")
    if set(cls.caps) - set(CAPS):
        out.append("невідомі можливості: " + ", ".join(sorted(set(cls.caps) - set(CAPS))))
    for m in ("probe", "snapshot"):
        if getattr(cls, m) is getattr(Router, m):
            out.append(f"немає методу {m}")
    for c in cls.caps:
        m = CAPS.get(c)
        if m and getattr(cls, m) is getattr(Router, m):
            out.append(f"заявлено «{c}», але немає методу {m}")
    return out
