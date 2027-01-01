"""Згадки через @ у розмовах (AH-226): підказка під час набору, щоб агент отримав точний ідентифікатор.

Що шукаємо: сутності Home Assistant (автоматизації — окремим видом) і файли робочої теки розмови.
Лише читання. Назви файлів, схожих на секрети, і вміст службових тек у підказку не потрапляють; вміст файлів
не читається взагалі — тільки назви. Чужий текст (назви пристроїв) іде одним коротким рядком.

Набір не має чекати ні дому, ні диска: обидва переліки оновлюються у фоні по одному потоку на перелік, а запит
бере те, що вже є в пам'яті. Дім, що завис, підказку лишає без сутностей, але потоків API не займає.
"""
from __future__ import annotations
import os
import re
import threading
import time

from . import ha_tools

MAX_Q = 60                 # довжина запиту
LIMIT = 12                 # рядків у підказці
FILE_SLOTS = 4             # стільки рядків лишаємо файлам, якщо сутностей багато
ENT_TTL = 60               # с — перелік сутностей
FILE_TTL = 120             # с — перелік файлів теки
MAX_FILES = 30_000         # більше в одній теці не індексуємо
MAX_PATH = 200             # довші шляхи в підказку не йдуть
WALK_SEC = 10.0            # довше теку не обходимо (у фоні); обхід — ушир, тож ближчі файли потрапляють першими
FIRST_WAIT = 1.5           # с — стільки перший запит чекає на свіжий перелік; далі — лише з пам'яті
# Теки, яких не обходимо ніде: службові й ті, де лежать ключі. Будь-яка тека з крапкою на початку — теж.
SKIP_ANY = {"node_modules", "__pycache__", "venv", "ssh", "ha_agent", "codex_agent", "session-logs", "appdata", "$recycle.bin",
            "system volume information", "atlassian", "control-center"}
# Загальні назви — лише у верхньому рівні теки розмови: глибше це звичайні теки коду (src/lib/state, src/router…).
SKIP_TOP = {"target", "dist", "build", "keys", "router", "secrets", "state", "backups"}
_EXT = re.compile(r"(\.pem|\.p12|\.p8|\.pfx|\.key|\.pass|\.kdbx|\.jsonl|\.ovpn|\.ppk|\.jks|\.keystore|\.asc|\.gpg|\.sqlite|\.db)$", re.I)
_NAME = re.compile(r"(^\.env|^\.netrc|^\.npmrc|^\.pgpass|^\.sonoff|id_(rsa|ed25519|ecdsa|dsa)|known_hosts|authorized_keys|^wg\d|wireguard|vpn"
                   r"|service[-_]account|htpasswd)", re.I)
_WORD = re.compile(r"(credential|secret|token|passw|api[-_]?key|apikey|cookie|_api\.|private)", re.I)
_CODE = re.compile(r"\.(py|ts|js|mjs|svelte|css|rs|go|cs|java|kt|gd|html|vue|jsx|tsx|c|h|cpp)$", re.I)   # у коді слова на кшталт token — звичайні
_BAD_CHARS = re.compile(r"[`\x00-\x1f]")

_lock = threading.Lock()
_clock = time.time                       # у тестах підміняється
_ents: tuple[float, list] | None = None
_ents_building = False
_files: dict[str, tuple[float, list]] = {}
_building: set[str] = set()


def _one_line(v, n: int = 80) -> str:
    return " ".join(str(v or "").split())[:n]


def secret_name(name: str) -> bool:
    """Назва, якої в підказці бути не має. Краще сховати зайве, ніж показати ключ."""
    if _EXT.search(name) or _NAME.search(name):
        return True
    return bool(_WORD.search(name)) and not _CODE.search(name)


def _load_entities() -> list[dict] | None:
    """Сутності дому з назвами й зонами; дім не відповів — None (старий перелік лишається)."""
    try:
        rows = ha_tools._states()
    except Exception:      # noqa: BLE001 — підказка не має падати через дім
        return None
    try:
        reg = ha_tools._registry()
    except Exception:      # noqa: BLE001 — без зон, але зі станами
        reg = {}
    out = []
    for s in rows if isinstance(rows, list) else []:
        try:
            eid = s["entity_id"]
            if not isinstance(eid, str) or not re.fullmatch(r"[a-z_0-9]+\.[a-z0-9_]+", eid):
                continue
            out.append({"kind": "automation" if eid.startswith("automation.") else "entity", "id": eid,
                        "name": _one_line(ha_tools._name(s)), "where": _one_line((reg.get(eid) or {}).get("area"), 40)})
        except (TypeError, KeyError, AttributeError):
            continue
    return out


def _entities() -> list[dict]:
    """Перелік із пам'яті; застарілий оновлює один фоновий потік. Перший запит трохи чекає, решта — ні."""
    global _ents_building
    with _lock:
        have = _ents
        if (have and _clock() - have[0] < ENT_TTL) or _ents_building:
            return have[1] if have else []
        _ents_building = True

    def build():
        global _ents, _ents_building
        try:
            rows = _load_entities()
            with _lock:                                # невдача теж запам'ятовується на хвилину: дім, що завис, не смикаємо щосекунди
                _ents = (_clock(), rows if rows is not None else (_ents[1] if _ents else []))
        finally:
            with _lock:
                _ents_building = False
    t = threading.Thread(target=build, daemon=True, name="mentions-entities")
    t.start()
    if have is None:
        t.join(FIRST_WAIT)
        with _lock:
            have = _ents
    return have[1] if have else []


def fit(rel: str) -> bool:
    """Чи годиться в підказку шлях, який назвав хтось інший (служба агентів, AH-329): за тими самими правилами, що й обхід."""
    *dirs, name = rel.split("/")
    return (0 < len(rel) <= MAX_PATH and rel.isprintable() and not _BAD_CHARS.search(rel) and bool(name) and not secret_name(name)
            and not any(not d or d.startswith(".") or d.lower() in SKIP_ANY or (not k and d.lower() in SKIP_TOP) or secret_name(d) for k, d in enumerate(dirs)))


def walk(cwd: str) -> list[str]:
    return _walk(cwd) if os.path.isdir(cwd) else []


def _walk(cwd: str) -> list[str]:
    """Файли теки, обхід ушир: спершу ближчі до кореня. Посилання й з'єднання тек не розкриваються."""
    out, end, queue = [], time.monotonic() + WALK_SEC, [("", cwd)]
    while queue and len(out) < MAX_FILES and time.monotonic() < end:
        rel, path = queue.pop(0)
        try:
            with os.scandir(path) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            continue
        for e in entries:
            name = e.name
            if _BAD_CHARS.search(name):
                continue
            try:
                is_dir = e.is_dir(follow_symlinks=False) and not e.is_symlink() and not (hasattr(e, "is_junction") and e.is_junction())
                is_file = e.is_file(follow_symlinks=False)
            except OSError:
                continue
            low = name.lower()
            if is_dir:
                if low.startswith(".") or low in SKIP_ANY or (not rel and low in SKIP_TOP) or secret_name(name):
                    continue
                queue.append((rel + name + "/", e.path))
            elif is_file and not secret_name(name) and len(rel) + len(name) <= MAX_PATH:
                out.append(rel + name)
                if len(out) >= MAX_FILES:
                    break
    return out


def _file_list(cwd: str, names=walk) -> list[str]:
    """Перелік файлів теки з пам'яті; застарілий оновлюється у фоні, щоб набір не чекав обходу диска."""
    key = os.path.normcase(os.path.abspath(cwd))
    with _lock:
        have = _files.get(key)
        if (have is not None and _clock() - have[0] < FILE_TTL) or key in _building:
            return have[1] if have else []
        _building.add(key)

    def build():
        rows = have[1] if have else []
        try:
            rows = names(cwd)
        except Exception:      # noqa: BLE001 — невдалий обхід теж запам'ятовується: не починати його на кожну літеру
            pass
        finally:
            with _lock:
                _files[key] = (_clock(), rows)
                while len(_files) > 8:                 # тек небагато: розмови здебільшого в одній-двох
                    _files.pop(min(_files, key=lambda k: _files[k][0]))
                _building.discard(key)
    t = threading.Thread(target=build, daemon=True, name="mentions-files")
    t.start()
    if have is None:
        t.join(FIRST_WAIT)                             # перший раз трохи зачекати — мала тека встигне
        with _lock:
            have = _files.get(key)
    return have[1] if have else []


def _rank(q: str, full: str, short: str, name: str = "", where: str = "") -> int | None:
    """Менше — краще; None — не збігається. Усі слова запиту мають бути в тексті.
    `short` — найвпізнаваніша частина: назва файла без шляху, id сутності без домену."""
    hay = " ".join((full, name, where)).casefold()
    if not all(w in hay for w in q.split()):
        return None
    full, short, name = full.casefold(), short.casefold(), name.casefold()
    if q in (full, short, name):
        return 0
    if short.startswith(q) or (name and name.startswith(q)):
        return 1
    if full.startswith(q):
        return 2
    return 4 if q not in full and q not in name else 3      # збіг лише за зоною — останнім


def search(q: str, cwd: str = "", limit: int = LIMIT, names=walk) -> dict:
    """Підказки для тексту після @. names — хто перелічує файли теки: ядро саме чи служба агентів. Порожній запит — нічого: перелік усього дому нікому не потрібен."""
    q = _one_line(q, MAX_Q).casefold()
    if not q:
        return {"items": []}
    try:
        limit = max(1, min(int(limit), 30))
    except (TypeError, ValueError):
        limit = LIMIT
    ents, files = [], []
    for e in _entities():
        r = _rank(q, e["id"], e["id"].split(".", 1)[1], e["name"], e["where"])
        if r is not None:
            ents.append((r, 0 if e["kind"] == "automation" else 1, len(e["id"]), e["id"], e))
    if cwd:
        for f in _file_list(cwd, names):
            base = f.rsplit("/", 1)[-1]
            r = _rank(q, f, base)
            if r is not None:
                files.append((r, 2, len(f), f, {"kind": "file", "id": f, "name": base, "where": f.rsplit("/", 1)[0] if "/" in f else ""}))
    ents.sort(key=lambda x: x[:4])
    files.sort(key=lambda x: x[:4])
    keep_files = files[:min(len(files), max(FILE_SLOTS, limit - len(ents)))]       # файли не губляться за довгим переліком сутностей
    rows = sorted(ents[:limit - min(len(keep_files), FILE_SLOTS)] + keep_files, key=lambda x: x[:4])[:limit]
    return {"items": [x[4] for x in rows]}
