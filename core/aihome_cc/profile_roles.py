"""Власні ролі агентів у профілі (AH-350): їдуть визначення тих, на які посилаються доручення.

Роль звужує агента, тож чужий файл не має ні розширити наявну, ні підмінити її: збіг id з іншою роллю дає нову роль під новим id,
а не правку тутешньої. Визначення, якого Mozok не розуміє, не створює нічого: доручення з ним не запуститься, доки людина не
вибере роль. Тутешній перелік ролей, змінений не через Mozok, так само лишається, як є: наша печатка зробила б його чинним.
"""
from __future__ import annotations
import hashlib
import json

from . import agent_roles, own_roles
from .profile_collect import _rows
from .seal import NEW, OFF, OK

BODY = ("title", "note", "text", "areas", "cli", "ask")


def _asked(errands: list[dict]) -> list[str]:
    """Id власних ролей, які вибрано в дорученнях."""
    ids = (e.get("role") for e in errands)
    return list(dict.fromkeys(r for r in ids if isinstance(r, str) and own_roles.ID.fullmatch(r)))


def _body(r: dict) -> dict:
    return {k: r[k] for k in BODY}


def carried(errands: list[dict]) -> list[dict]:
    """Для файла. Лише чинні: ролі, яку ядро тут не визнає, немає чого переносити."""
    have = {r["id"]: r for r in own_roles.listed()}
    return [{"id": i, **_body(have[i])} for i in _asked(errands) if i in have]


def checked(raw, errands: list[dict]) -> list[dict]:
    """Із чужого файла: лише ті, що потрібні його дорученням, у тому вигляді, який приймає й форма ролі."""
    from . import role_store as rs
    out, asked = {}, _asked(errands)
    for r in _rows(raw):
        i = r.get("id")
        if i not in asked or i in out:
            continue
        try:
            out[i] = {"id": i, **rs.clean(r)}
        except rs.RoleError:
            continue
    return list(out.values())[:rs.MAX]


def title(errand: dict, roles: list[dict]) -> str:
    """Назва ролі доручення: з файла, а коли її там немає — тутешня."""
    return next((r["title"] for r in roles if r["id"] == errand.get("role")), None) or agent_roles.title(agent_roles.role_of(errand))


def homeless(errands: list[dict], roles: list[dict]) -> list[str]:
    """Доручення, роль яких людині доведеться вибрати самій."""
    ids = {r["id"] for r in roles}
    return [str(e["title"]) for e in errands if "role" in e and str(e["role"]) not in ids and agent_roles.role_of(e) == "?"]


def _here(raw: bytes | None, seal) -> list[dict] | None:
    """Тутешні ролі; None — файл є, але ядро його не визнає."""
    from . import role_store as rs
    if raw is None:                              # файла немає: нема й чужого, яке наша печатка зробила б чинним
        return []
    try:
        rows = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(rows, list):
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


def settle(roles: list[dict], errands: list[dict], raw: bytes | None, seal) -> tuple[list[dict] | None, list[dict]]:
    """(новий перелік ролей або None, коли міняти нічого; доручення з ролями, які тут діятимуть)."""
    from . import role_store as rs
    have = _here(raw, seal) if roles else None
    if have is None:
        return None, errands
    rows, now = list(have), {}
    taken = {t["title"].casefold() for t in (*agent_roles.ROLES.values(), *have)}
    for r in roles:
        twin = next((h for h in have if _body(h) == _body(r)), None)
        if twin:                                 # та сама роль уже є, хай і під іншим id
            now[r["id"]] = twin["id"]
            continue
        rid, used = r["id"], {h["id"] for h in rows}
        while rid in used:                       # id зайнято іншою роллю: наступний — від змісту, щоб повторна спроба дала той самий
            rid = "own-" + hashlib.sha256((rid + json.dumps(_body(r), sort_keys=True)).encode()).hexdigest()[:8]
        if len(rows) >= rs.MAX:
            rid = ""                             # місця немає: доручення лишиться без чинної ролі
        else:
            name = _free(r["title"], taken)
            taken.add(name.casefold())
            rows.append({"id": rid, **_body(r), "title": name})
        now[r["id"]] = rid
    moved = [{**e, "role": now[e["role"]]} if isinstance(e.get("role"), str) and e["role"] in now else e for e in errands]
    return (rows if len(rows) > len(have) else None), moved
