"""Власні ролі агентів у профілі (AH-350): їдуть визначення тих, на які посилаються доручення.

Роль звужує агента, тож чужий файл не має ні розширити наявну, ні підмінити її. Нова роль завжди дістає новий id, від свого змісту:
id із файла може вже означати тут іншу роль або належати розмові, чию роль вилучено. Доручення, для якого прийнятного визначення
немає, лишається з порожньою роллю, тобто не запуститься, доки людина не вибере її: чужий id міг би влучити в тутешню, ширшу.
Тутешній перелік ролей, змінений не через Mozok, лишається, як є: наша печатка зробила б його чинним.
"""
from __future__ import annotations
import hashlib
import json
from typing import NamedTuple

from . import agent_roles, own_roles, safe_json
from .profile_collect import _rows
from .profile_file import ProfileError
from .seal import NEW, OFF, OK

CHANGED = "Перелік власних ролей на цьому комп'ютері змінено не через Mozok, тож ролі з файла не додаються. Спершу перегляньте його: «Агенти» → «Ролі»."
FULL = "Власних ролей на цьому комп'ютері вже стільки, скільки можна, тож ролі з файла вмістились не всі."
BODY = ("title", "note", "text", "areas", "cli", "ask")


def _asked(errands: list[dict]) -> list[str]:
    """Id власних ролей, які вибрано в дорученнях."""
    ids = (e.get("role") for e in errands)
    return list(dict.fromkeys(r for r in ids if isinstance(r, str) and own_roles.ID.fullmatch(r)))


def _body(r: dict) -> dict:
    return {k: r[k] for k in BODY}


def carried(errands: list[dict], store=None) -> list[dict]:
    """Для файла. Ролі ще не звірено — відмова: профіль без них виглядав би повним."""
    asked = _asked(errands)
    if asked and store is not None:
        store.verify(True)
        if store.problem:
            raise ProfileError(store.problem)
    have = {r["id"]: r for r in own_roles.listed()}
    return [{"id": i, **_body(have[i])} for i in asked if i in have]


def _moved(errands: list[dict], now: dict[str, str]) -> list[dict]:
    """Доручення з новими id ролей. Вбудована роль лишається; будь-яка інша, якої в now немає, стає порожньою: «вибрати заново»."""
    def to(role):
        return role if not isinstance(role, str) or role in agent_roles.ROLES else now.get(role, "")
    return [{**e, "role": to(e["role"])} if "role" in e else e for e in errands]


def checked(raw, errands: list[dict]) -> tuple[list[dict], list[dict]]:
    """Із чужого файла: (ролі, потрібні його дорученням, у вигляді, який приймає й форма ролі; доручення, звірені з ними)."""
    from . import role_store as rs
    out, asked = {}, _asked(errands)
    for r in _rows(raw):
        i = r.get("id")
        if i not in asked or i in out or len(out) >= rs.MAX:
            continue
        try:
            out[i] = {"id": i, **rs.clean(r)}
        except rs.RoleError:
            continue
    return list(out.values()), _moved(errands, {i: i for i in out})


def title(errand: dict, roles: list[dict]) -> str:
    return next((r["title"] for r in roles if r["id"] == errand["role"]), None) or agent_roles.title("?" if lost(errand, roles) else errand["role"])


def lost(errand: dict, roles: list[dict]) -> bool:
    """Чи доведеться людині вибрати дорученню роль самій."""
    role = errand.get("role")
    return "role" in errand and not (isinstance(role, str) and (role in agent_roles.ROLES or any(r["id"] == role for r in roles)))


def homeless(errands: list[dict], roles: list[dict]) -> list[str]:
    return [str(e["title"]) for e in errands if lost(e, roles)]


def _here(raw: bytes | None, seal) -> list[dict] | None:
    """Тутешні ролі; None — файл є, але ядро його не визнає."""
    from . import role_store as rs
    if raw is None:                              # файла немає: нема й чужого, яке наша печатка зробила б чинним
        return []
    try:
        rows = safe_json.loads(raw)
    except ValueError:
        return None
    if not rs.sound(rows):
        return None
    said = seal.check(rs.SEAL, rs.RoleStore._payload(rows))
    if said == OFF:
        raise OSError("vault")
    return rows if said == OK or said == NEW and not rows else None


def _free(name: str, taken: set[str]) -> str:
    n, out = 1, name
    while out.casefold() in taken:
        n += 1
        out = name[:own_roles.MAX_TITLE - len(str(n)) - 3] + f" ({n})"
    return out


class Settled(NamedTuple):
    rows: list[dict] | None      # новий перелік ролей; None — файла не чіпати
    used: list[dict]             # ролі з файла, якими вони тут будуть
    errands: list[dict]
    why: str                     # чому якоїсь із них не буде


def settle(roles: list[dict], errands: list[dict], raw: bytes | None, seal) -> Settled:
    """Як ролі й доручення з файла ляжуть на цей комп'ютер. Те саме бачить людина до згоди й робить перенесення."""
    from . import role_store as rs
    have = _here(raw, seal) if roles else []
    if have is None:
        return Settled(None, [], _moved(errands, {}), CHANGED)
    rows, used, now, why = list(have), [], {}, ""
    taken = {t["title"].casefold() for t in (*agent_roles.ROLES.values(), *have)}
    for r in roles:
        mine = next((h for h in have if _body(h) == _body(r)), None)      # та сама роль уже є, хай і під іншим id
        if mine is None:
            if len(rows) >= rs.MAX:
                why = FULL
                continue
            rid, ids = r["id"], {h["id"] for h in rows}
            while rid == r["id"] or rid in ids:  # від змісту, а не випадковий: повторна спроба дасть той самий
                rid = "own-" + hashlib.sha256((rid + json.dumps(_body(r), sort_keys=True)).encode()).hexdigest()[:8]
            mine = {"id": rid, **_body(r), "title": _free(r["title"], taken)}
            taken.add(mine["title"].casefold())
            rows.append(mine)
        now[r["id"]] = mine["id"]
        if all(u["id"] != mine["id"] for u in used):
            used.append({"id": mine["id"], **_body(mine)})
    return Settled(rows if len(rows) > len(have) else None, used, _moved(errands, now), why)
