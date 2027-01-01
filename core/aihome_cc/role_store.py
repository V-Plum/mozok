"""Сховище власних ролей (AH-302): `state/agent_roles.json` під печаткою.

Роль звужує агента, тож підмінений файл міг би її розширити. Тому діє лише звірене: файл змінено не через Mozok, сховище паролів
мовчить чи файл не читається — жодної власної ролі немає, і розмови та доручення з ними не запускаються (agent_roles: «невідома»).

Зміна діє з наступного запуску: вільні розмови з цією роллю зупиняємо, а доки хоч одна працює, роль не змінюється.
"""
from __future__ import annotations
import json
import os
import pathlib
import secrets
import shutil
import threading
import time

from . import agent_roles, own_roles, paths, safe_json
from .agents import AgentError
from .file_seal import DOWN, EVERY, FileSeal
from .seal import OFF, OK

FILE = paths.STATE / "agent_roles.json"
SEAL = "agent_roles"
MAX = 30
# Знаки, що переставляють чи ховають текст: людина схвалювала б не те, що отримає агент. Прибираємо мовчки: їх заносить і звичайне
# копіювання з браузера. З'єднувачі (200C, 200D) і FE0F лишаються: без них ламаються емодзі й частина письма.
HIDDEN = dict.fromkeys((*range(0x7F, 0x85), *range(0x86, 0xA0), 0xAD, 0x34F, 0x61C, *range(0x180B, 0x1810), 0x200B, 0x200E, 0x200F, *range(0x202A, 0x202F),
                        *range(0x2060, 0x2070), 0x2800, 0x3164, 0xFEFF, *range(0xFFF9, 0xFFFC), *range(0xE0000, 0xE0200)))
BREAKS = (0x85, 0x2028, 0x2029)
CHANGED = "Власні ролі агентів змінено не через Mozok: жодна з них не діє, розмови й доручення з ними не запускаються."
BUSY = "Файл із власними ролями зараз не читається: доки це так, вони не діють. Mozok спробує ще раз сам."
SILENT = "Сховище паролів зараз не відповідає, тож власні ролі агентів ще не звірено: доки це так, вони не діють."


class RoleError(AgentError):
    """Відмова з текстом для людини."""


def _text(raw, key: str, limit: int, what: str, lines: bool = False) -> str:
    v = raw.get(key)
    if v is None:
        return ""
    if not isinstance(v, str) or len(v) > limit:
        raise RoleError(f"{what}: не більше {limit} знаків.")
    if any(ord(c) < 32 and not (lines and c in "\n\t\r") or 0xD800 <= ord(c) < 0xE000 for c in v):
        raise RoleError(f"{what}: недозволені знаки.")
    v = v.translate({**HIDDEN, **dict.fromkeys(BREAKS, "\n" if lines else " ")})
    return v.replace("\r\n", "\n").replace("\r", "\n").strip()


def sound(raw) -> bool:
    """Чи це перелік ролей, який ядро розуміє цілком."""
    return isinstance(raw, list) and all(own_roles.shape(r) and own_roles.ID.fullmatch(str(r.get("id"))) and isinstance(r.get("note"), str) and isinstance(r.get("text"), str) for r in raw)


def clean(raw: dict) -> dict:
    """Роль із форми; чужих полів не зберігаємо."""
    title = _text(raw, "title", own_roles.MAX_TITLE, "Назва")
    if not title:
        raise RoleError("Дайте ролі назву.")
    areas, cli = raw.get("areas"), raw.get("cli")
    if not isinstance(areas, dict) or not isinstance(cli, list):
        raise RoleError("Опис ролі неповний.")
    r = {"title": title, "note": _text(raw, "note", own_roles.MAX_NOTE, "Пояснення"), "text": _text(raw, "text", own_roles.MAX_TEXT, "Вказівки агентові", True),
         "areas": {k: v for k, v in areas.items() if v}, "cli": [c for c in own_roles.CLI if c in cli or c == "files" and "edit" in cli], "ask": raw.get("ask") is not False}
    if not own_roles.shape(r) or any(not isinstance(c, str) or c not in own_roles.CLI for c in cli):
        raise RoleError("Опис ролі неповний.")
    if not r["areas"] and not r["cli"]:
        raise RoleError("Роль без жодної можливості нічого не зробить: виберіть хоч одну.")
    return r


class RoleStore:
    def __init__(self, facade, log, path: pathlib.Path = FILE, seal=None):
        self.facade, self.log, self.path = facade, log, path
        self._lock = threading.RLock()
        self.seal = FileSeal(seal, SEAL)
        self.problem = ""
        self._rows: list[dict] = []          # прочитане з файла; діє лише опубліковане
        self._readable = False
        own_roles.publish([])
        self._load()
        if self.problem in (SILENT, BUSY):   # розмова з роллю сама сховище не розбудить: звіряємо, щойно воно відповість
            threading.Thread(target=self._wait_for_seal, name="roles-seal", daemon=True).start()

    def _load(self) -> None:
        raw = None
        for left in (2, 1, 0):               # файл, зайнятий на мить (антивірус, копія), — ще не підміна
            try:
                raw = safe_json.loads(self.path.read_text(encoding="utf-8"))
                break
            except FileNotFoundError:
                raw = []
                break
            except ValueError as e:
                self.log.warning("ролі агентів: файл зіпсовано (%s)", type(e).__name__)
                break
            except OSError as e:
                if not left:
                    self.log.warning("ролі агентів: файл не читається (%s)", type(e).__name__)
                    self.problem = BUSY
                    return
                time.sleep(0.2)
        good = sound(raw)
        self._rows = raw if good else []
        self._readable = good
        self._settle(self.seal.check(self._payload(raw if isinstance(raw, list) else [{"?": "зіпсований файл"}])), self.path.exists())

    def _wait_for_seal(self) -> None:
        while self.seal.waiting or self.problem == BUSY:
            time.sleep(EVERY)
            self.verify()

    def _settle(self, st: str, there: bool = True) -> None:
        """Файл, якого Mozok ніколи не запечатував, але в якому вже є ролі, — теж чужий: версій без печатки не було."""
        if self._readable and (self.seal.seal is None or st == OK or not self._rows and st not in (OFF, "bad")):
            self.problem = ""
            own_roles.publish(self._rows)
        elif st == OFF:
            self.problem = SILENT if there else ""
        else:
            self._rows, self.problem = [], CHANGED
            self._say("roles.unsigned", False, CHANGED)

    def _say(self, action: str, ok: bool, text: str) -> None:
        try:
            self.facade.journal.add("ядро", action, ok, text)
        except Exception as e:               # noqa: BLE001 — рядок журналу не вартий старту ядра
            self.log.warning("ролі агентів: рядок журналу не записано (%r)", e)

    def verify(self, force: bool = False) -> None:
        """Сховище мовчало на старті: щойно відповість, звірити прочитане."""
        with self._lock:
            if self.problem == BUSY:
                self._load()
                return
            st = self.seal.again(force)
            if st is not None:
                self._settle(st)

    @staticmethod
    def _payload(rows) -> bytes:
        return json.dumps(rows, sort_keys=True).encode("ascii")

    # ---- для вікна ----
    def describe(self) -> dict:
        self.verify()
        with self._lock:
            # own — слова людини: переклад їх не чіпає (i18n._RAW)
            return {"own_roles": [dict(r, used=self._used(r["id"])) for r in own_roles.listed()], "detail": self.problem, "changed": self.problem == CHANGED, "max": MAX,
                    "builtin": [r for r in agent_roles.describe() if not r.get("own") and not r.get("hidden")],
                    **own_roles.role_words(),
                    "limits": {"title": own_roles.MAX_TITLE, "note": own_roles.MAX_NOTE, "text": own_roles.MAX_TEXT}}

    def _chats(self, role: str) -> list:
        reg = getattr(self.facade, "chats", None)
        return [c for c in list(reg.chats.values()) if c.meta.get("role") == role] if reg is not None else []

    def _used(self, role: str) -> dict:
        er = getattr(self.facade, "errands", None)
        return {"chats": len(self._chats(role)), "errands": er.with_role(role) if er is not None else 0}

    def save(self, raw: dict) -> dict:
        row, rid = clean(raw), raw.get("id")
        with self._lock:
            self._ready()
            rows = list(self._rows)
            at = next((i for i, r in enumerate(rows) if r["id"] == rid), None)
            if rid is not None and at is None:
                raise RoleError("Такої ролі вже немає. Оновіть сторінку.")
            if any(r["title"].casefold() == row["title"].casefold() and r["id"] != rid for r in rows) or self._taken(row["title"]):
                raise RoleError("Роль із такою назвою вже є.")
            if at is None:
                if len(rows) >= MAX:
                    raise RoleError(f"Власних ролей уже {MAX}; вилучіть зайву.")
                row["id"] = "own-" + secrets.token_hex(4)
                rows.append(row)
            else:
                row["id"] = rid
                if row == rows[at]:
                    return row
                self._idle(rid)
                if any(row[k] != rows[at][k] for k in ("areas", "cli", "ask")):      # «завжди» давали ролі з іншими можливостями
                    self._revoke(rid)
                rows[at] = row
            self._write(rows)
            self._restart(row["id"])
        return row

    def remove(self, rid: str) -> str:
        with self._lock:
            self._ready()
            row = next((r for r in self._rows if r["id"] == rid), None)
            if row is None:
                raise RoleError("Такої ролі вже немає. Оновіть сторінку.")
            used = self._used(rid)
            if used["chats"] or used["errands"]:
                raise RoleError(f"Роль «{row['title']}» ще використовують: розмов — {used['chats']}, доручень — {used['errands']}. Закрийте розмови й виберіть дорученням іншу роль.")
            self._write([r for r in self._rows if r["id"] != rid])
            return row["title"]

    def accept(self) -> None:
        """Людина прочитала, що файл змінено не через Mozok: починаємо з порожнього переліку."""
        with self._lock:
            self.verify(True)
            if self.problem == CHANGED:
                try:                         # відкинуте лишається поруч: людина може звідти переписати
                    shutil.copyfile(self.path, self.path.with_suffix(".bad"))
                except OSError as e:
                    self.log.warning("ролі агентів: копії відкинутого файла немає (%s)", type(e).__name__)
                self._write([])

    def _ready(self) -> None:
        self.verify(True)
        if self.problem:
            raise RoleError(self.problem)

    @staticmethod
    def _taken(title: str) -> bool:
        return title.casefold() in {r["title"].casefold() for r in agent_roles.ROLES.values()}

    def _idle(self, rid: str) -> None:
        busy = [c.meta["title"] for c in self._chats(rid) if c.busy]
        if busy:
            raise RoleError(f"Зараз працює розмова з цією роллю: «{busy[0]}». Дочекайтесь кінця ходу або зупиніть його.")

    def _revoke(self, rid: str) -> None:
        """Сталі дозволи розмов і доручень із цією роллю. До запису ролі: не вдалося — роль лишається, якою була."""
        try:
            for part in (getattr(self.facade, "errands", None), getattr(self.facade, "chats", None)):      # спершу ті, чий запис на диск може не вдатися
                if part is not None:
                    part.role_changed(rid)
        except (AgentError, OSError) as e:
            raise RoleError("Сталі дозволи розмов і доручень із цією роллю не знято, тож роль не змінено. Спробуйте ще раз.") from e

    def _restart(self, rid: str) -> None:
        for c in self._chats(rid):           # CLI отримав роль на старті: з новою він запуститься на наступне повідомлення
            if c.alive():
                if not c.busy:
                    c.stop()
                    c.emit("note", text="Роль розмови змінено: агент продовжить із новою з наступного повідомлення.")
                else:                        # хід почався щойно, зі старою роллю: далі вона діяти не має
                    c.stop("Роль розмови щойно змінено, тож хід зупинено. Надішліть повідомлення ще раз.")

    def _write(self, rows: list[dict]) -> None:
        """Відбиток, потім файл. Не вдалося — діє те, що діяло."""
        payload = self._payload(rows)
        was = self._payload(self._rows)
        try:
            mac = self.seal.stamp(payload)
        except OSError as e:
            raise RoleError(DOWN) from e
        if self.seal.seal is not None and not mac:
            raise RoleError(DOWN)
        tmp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tmp.open("w", encoding="utf-8") as f:
                f.write(json.dumps(rows, ensure_ascii=False, indent=1))
                f.flush()
                os.fsync(f.fileno())
            tmp.replace(self.path)
        except OSError as e:
            if not self.problem:             # підміненому файлу старої печатки не повертаємо
                try:
                    self.seal.stamp(was)
                except OSError:
                    pass
            raise RoleError("Роль не записалась на диск. Спробуйте ще раз.") from e
        self._rows, self.problem = rows, ""
        self._readable = True
        own_roles.publish(rows)
