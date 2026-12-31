"""Пам'ять агента (AH-231): що Claude Code запам'ятав про дім і вподобання власника — переглянути, виправити, видалити.

Claude Code веде пам'ять окремо для кожної робочої теки: `<налаштування>/projects/<тека>/memory/`, по файлу на факт, і
перелік `MEMORY.md`, який агент читає на початку кожної розмови. Показуємо лише теки, з якими працює Mozok (типова, теки
розмов і доручень), а не всі проєкти користувача.

  • Файл, який агент змінив, поки власник його правив, не перезаписується: запис приймається лише до тієї версії, яку
    людина бачила.
  • Видалене й попередні версії виправленого лежать у `state/memory_trash/` ще 30 днів: видалене повертається кнопкою,
    попередню версію можна відкрити у формі й зберегти.
  • Тека пам'яті в Claude Code одна на git-репозиторій: підтеки й робочі дерева ведуть у пам'ять головного.
  • Сюди пише лише людина: інструмента для агентів немає, у них свій — самі файли.
"""
from __future__ import annotations
import hashlib
import json
import os
import pathlib
import re
import secrets
import threading
import time

from . import paths

INDEX = "MEMORY.md"
LOADED_LINES, LOADED_BYTES = 200, 25_000        # стільки переліку Claude Code читає на початку розмови
MAX_FILE = 200_000
TRASH_DAYS = 30
_FILE = re.compile(r"^(?![. ])[^\\/:*?\"<>|\x00-\x1f]{1,120}\.md$")
_LINK = re.compile(r"^(\s*[-*]\s*\[)([^\]\n]*)(\]\()((?:[^()\n]|\([^()\n]*\))+)(\))([^\n]*)$")
_MORE = re.compile(r"^\s{2,}(?![-*]\s)\S")       # рядок, що продовжує попередній пункт переліку
TYPES = ("user", "feedback", "project", "reference")


class MemoryError_(Exception):
    """Помилка з текстом для людини."""


class Changed(MemoryError_):
    """Файл змінився від часу, коли його відкрили."""


def slug(cwd: str) -> str:
    """Назва теки проєкту, як її складає Claude Code: усе, крім латинських літер і цифр, — дефіс."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def project_root(cwd: str) -> str:
    """Корінь, за яким Claude Code обирає теку пам'яті: головна копія git-репозиторію або сама тека."""
    here = pathlib.Path(os.path.normpath(cwd))
    for d in (here, *here.parents):
        g = d / ".git"
        try:
            if g.is_dir():
                return str(d)
            if g.is_file():                       # робоче дерево: «gitdir: …/.git/worktrees/назва», поруч commondir
                m = re.match(r"gitdir:\s*(.+)", g.read_text(encoding="utf-8", errors="replace"))
                own = pathlib.Path(os.path.normpath(d / m.group(1).strip())) if m else None
                if own is not None and (own / "commondir").is_file():
                    main = pathlib.Path(os.path.normpath(own / (own / "commondir").read_text(encoding="utf-8").strip()))
                    return str(main.parent if main.name == ".git" else d)
                return str(d)
        except OSError:
            break
    return str(here)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:24]


def _split(text: str) -> tuple[list[str], str]:
    """(рядки шапки без «---», решта). Немає шапки — порожній список."""
    lines = text.split("\n")
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                return lines[1:i], "\n".join(lines[i + 1:]).lstrip("\n")
    return [], text


def _value(raw: str) -> str:
    raw = raw.strip()
    if raw[:1] == '"' and raw[-1:] == '"' and len(raw) > 1:
        try:
            return str(json.loads(raw))
        except ValueError:
            return raw[1:-1]
    return raw[1:-1].replace("''", "'") if raw[:1] == "'" and raw[-1:] == "'" and len(raw) > 1 else raw


def _span(lines: list[str], i: int) -> int:
    """Кінець значення, що почалося в рядку i: продовження — рядки з більшим відступом і порожні між ними."""
    pad = len(lines[i]) - len(lines[i].lstrip())
    end = i + 1
    for j in range(i + 1, len(lines)):
        if lines[j].strip():
            if len(lines[j]) - len(lines[j].lstrip()) <= pad:
                break
            end = j + 1
    return end


def _head(lines: list[str]) -> dict:
    out = {}
    for i, ln in enumerate(lines):
        m = re.match(r"^\s*(name|description|type):(.*)$", ln)
        if not m or m.group(1) in out:
            continue
        rest = [x.strip() for x in lines[i + 1:_span(lines, i)]]
        first = m.group(2).strip()
        if re.fullmatch(r"[|>][+\-\d]*", first):
            out[m.group(1)] = ("\n" if first[0] == "|" else " ").join(x for x in rest if x or first[0] == "|").strip()
        else:
            out[m.group(1)] = _value(" ".join([first, *(x for x in rest if x)]))
    return out


class AgentMemory:
    def __init__(self, cwds, root: pathlib.Path | None = None, trash: pathlib.Path | None = None, now=time.time):
        self._cwds, self._now, self._n = cwds, now, 0
        home = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path.home() / ".claude")
        self.root, self.settings = root or home / "projects", home / "settings.json"
        self.trash = trash or paths.STATE / "memory_trash"
        self._lock = threading.Lock()

    # ---- де шукати ----
    def _known(self) -> dict[str, str]:
        """{тека проєкту: робоча тека}: корінь репозиторію, а слідом сама тека — так пам'ять клали старіші версії."""
        out, seen = {}, set()
        for cwd in self._cwds():
            if not cwd:
                continue
            for d in (project_root(str(cwd)), os.path.normpath(str(cwd))):
                if slug(d).lower() not in seen:
                    seen.add(slug(d).lower())
                    out[slug(d)] = d
        return out

    def places(self) -> list[dict]:
        out, gone = [], {r["place"] for r in self._trash() if r.get("why") == "delete"}
        for k, (pid, cwd) in enumerate(self._known().items()):
            n = sum(1 for _ in self._files(self.root / pid / "memory"))
            if n or not k or pid in gone:         # типова тека є завжди; решта — коли там щось є або є що повернути
                out.append({"id": pid, "cwd": cwd, "count": n})
        return out

    def _moved(self) -> bool:
        """Пам'ять перенесено налаштуванням autoMemoryDirectory: де саме вона лежить, Mozok не вгадує."""
        try:
            return bool(json.loads(self.settings.read_text(encoding="utf-8")).get("autoMemoryDirectory"))
        except (OSError, ValueError, AttributeError):
            return False

    @staticmethod
    def _files(d: pathlib.Path):
        try:
            for p in sorted(d.iterdir()):
                if _FILE.match(p.name) and p.name.lower() != INDEX.lower() and p.is_file() and not p.is_symlink():
                    yield p
        except OSError:
            return

    def _dir(self, place: str) -> pathlib.Path:
        if place not in self._known():
            raise MemoryError_("Такої теки пам'яті немає.")
        return self.root / place / "memory"

    def _path(self, place: str, name: str) -> pathlib.Path:
        p = self._dir(place) / str(name)
        if not _FILE.match(str(name)) or name.lower() == INDEX.lower() or p.is_symlink():
            raise MemoryError_("Такого запису в пам'яті немає.")
        return p

    @staticmethod
    def _read(p: pathlib.Path) -> bytes:
        try:
            if p.stat().st_size > MAX_FILE:
                raise MemoryError_("Файл завеликий, щоб правити його тут.")
            return p.read_bytes()
        except OSError:
            raise MemoryError_("Такого запису в пам'яті вже немає.") from None

    # ---- перелік MEMORY.md ----
    @staticmethod
    def _row(ln: str):
        """Рядок переліку рівно про один файл: (назва, файл, решта). Рядок із кількома посиланнями не чіпаємо."""
        m = _LINK.match(ln)
        return None if not m or "](" in m.group(6) else (m.group(2).strip(), re.sub(r"^\./", "", m.group(4).strip()), m.group(6))

    def _index(self, d: pathlib.Path) -> dict[str, dict]:
        out = {}
        try:
            text = (d / INDEX).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return out
        last = None
        for ln in text.replace("\r\n", "\n").split("\n"):
            m = self._row(ln)
            if m:
                last = None if m[1] in out else out.setdefault(m[1], {"title": m[0], "hook": re.sub(r"^\s*[—–:-]\s*", "", m[2]).strip()})
            elif last is not None and _MORE.match(ln):
                last["hook"] = (last["hook"] + " " + ln.strip()).strip()
            else:
                last = None
        return out

    def _line(self, d: pathlib.Path, name: str) -> str | None:
        """Рядок переліку про файл дослівно, разом із продовженням."""
        try:
            rows = (d / INDEX).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").split("\n")
        except OSError:
            return None
        for i, ln in enumerate(rows):
            m = self._row(ln)
            if m and m[1] == name:
                end = i + 1
                while end < len(rows) and _MORE.match(rows[end]):
                    end += 1
                return "\n".join(rows[i:end])
        return None

    def _token(self, p: pathlib.Path, raw: bytes) -> str:
        """Версія запису: файл разом із його рядком у переліку. Агент змінив будь-що з цього — людина має це побачити."""
        return _sha(raw + b"\0" + (self._line(p.parent, p.name) or "").encode("utf-8"))

    def _reindex(self, d: pathlib.Path, name: str, title: str | None = None, hook: str | None = None, line: str | None = None) -> str | None:
        """Рядок переліку для файла: новий текст, прибрати (title і hook — None) або повернути дослівно (line). Повертає, що було."""
        f = d / INDEX
        try:
            raw = f.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            if line is None and title is None:
                return None
            raw = ""
            if f.exists():
                raise MemoryError_("Перелік MEMORY.md не читається: виправте його вручну.") from None
        nl = "\r\n" if "\r\n" in raw else "\n"
        rows, was, out = raw.replace("\r\n", "\n").split("\n"), None, []
        new = line if line is not None else None if title is None else f"- [{title}]({name})" + (f" — {hook}" if hook else "")
        tail = False                              # рядок, що продовжує запис переліку, іде разом із ним
        for ln in rows:
            m = self._row(ln)
            if m and m[1] == name:
                tail = True
                was = was or ln
                if new is not None:
                    out.append(new)
                    new = None
                continue
            if tail and _MORE.match(ln):
                was += "\n" + ln
                continue
            tail = False
            out.append(ln)
        if new is not None:
            while out and not out[-1].strip():
                out.pop()
            out += [new, ""]
        text = nl.join(out)
        if text != raw:
            self._write(f, text.encode("utf-8"))
        return was

    @staticmethod
    def _write(p: pathlib.Path, data: bytes) -> None:
        tmp = p.with_name(p.name + ".mozok-tmp")
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(data)
            os.replace(tmp, p)
        except OSError as e:
            tmp.unlink(missing_ok=True)
            raise MemoryError_(f"Не вдалося записати: {e.strerror or e}") from None

    # ---- читання ----
    def describe(self, place: str | None = None) -> dict:
        self._purge()
        places = self.places()
        place = place if any(p["id"] == place for p in places) else (max(places, key=lambda p: p["count"])["id"] if places and not places[0]["count"] else places[0]["id"] if places else None)
        items, skipped, index = [], 0, {"lines": 0, "bytes": 0}
        if place:
            d = self.root / place / "memory"
            idx = self._index(d)
            try:
                raw = (d / INDEX).read_bytes()
                index = {"lines": raw.count(b"\n"), "bytes": len(raw)}
            except OSError:
                pass
            try:
                skipped = sum(1 for p in d.rglob("*.md") if p.parent != d)
            except OSError:
                pass
            for p in self._files(d):
                try:
                    st = p.stat()
                    text = p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n") if st.st_size <= MAX_FILE else ""
                except OSError:
                    continue
                lines, body = _split(text)
                h, row = _head(lines), idx.get(p.name)
                items.append({"file": p.name, "title": (row or {}).get("title") or h.get("name") or p.stem, "description": h.get("description") or (row or {}).get("hook") or "",
                              "type": h.get("type") if h.get("type") in TYPES else "", "changed": st.st_mtime, "size": st.st_size, "listed": row is not None, "text": body[:20000]})
            items.sort(key=lambda x: x["changed"], reverse=True)
        return {"places": places, "place": place, "items": items, "removed": self._removed(place), "skipped": skipped, "moved": self._moved(),
                "long": index["lines"] > LOADED_LINES or index["bytes"] > LOADED_BYTES}

    def read(self, place: str, name: str) -> dict:
        p = self._path(place, name)
        raw = self._read(p)
        lines, body = _split(raw.decode("utf-8", errors="replace").replace("\r\n", "\n"))
        h, row = _head(lines), self._index(p.parent).get(p.name) or {}
        return {"file": p.name, "title": row.get("title") or h.get("name") or p.stem, "hook": row.get("hook") or "", "description": h.get("description") or "",
                "described": any(re.match(r"^description:", x) for x in lines), "type": h.get("type") or "", "body": body, "sha": self._token(p, raw), "path": str(p), "previous": self._previous(place, name), "listed": bool(row)}

    # ---- зміни ----
    def save(self, place: str, name: str, sha: str, body: str, description: str | None = None, title: str | None = None, hook: str | None = None) -> dict:
        one = lambda s, n: re.sub(r"\s+", " ", str(s or "")).strip()[:n]
        with self._lock:
            p = self._path(place, name)
            raw = self._read(p)
            if self._token(p, raw) != sha:
                raise Changed("Агент змінив цей запис, поки ви його правили. Перегляньте нову версію й повторіть зміну.")
            try:
                old = raw.decode("utf-8")
            except UnicodeDecodeError:            # правка зіпсувала б решту тексту назавжди
                raise MemoryError_("Файл записано не в UTF-8: тут його можна лише видалити.") from None
            nl = "\r\n" if "\r\n" in old else "\n"
            lines, _ = _split(old.replace("\r\n", "\n"))
            body = str(body).replace("\r\n", "\n").strip("\n")
            if not body.strip():
                raise MemoryError_("Запис не може бути порожнім. Якщо він зайвий — видаліть його.")
            if description is not None and lines:
                for i, ln in enumerate(lines):
                    if ln.startswith("description:"):
                        if one(description, 2000) != one(_head(lines).get("description"), 2000):      # опис у кілька рядків замінюється цілком
                            lines[i:_span(lines, i)] = ["description: " + json.dumps(one(description, 2000), ensure_ascii=False)]
                        break
            text = ("---\n" + "\n".join(lines) + "\n---\n\n" if lines else "") + body + "\n"
            data = text.replace("\n", nl).encode("utf-8")
            if len(data) > MAX_FILE:
                raise MemoryError_("Файл завеликий, щоб правити його тут.")
            new, line = None, self._line(p.parent, name)
            if title is not None or hook is not None:
                row = self._index(p.parent).get(name)
                t = one(title, 200).replace("[", "(").replace("]", ")") or (row or {}).get("title") or p.stem
                h = one(hook, 1000) if hook is not None else (row or {}).get("hook") or ""
                if row != {"title": t, "hook": h}:
                    new = (t, h)
            if new or data != raw:                # спершу копія того, що було, далі перелік, і лише тоді сам файл
                self._keep(place, name, raw, line, "edit")
            if new:
                self._reindex(p.parent, name, *new)
            if data != raw:
                try:
                    self._write(p, data)
                except MemoryError_:
                    if new:
                        self._undo_row(p.parent, name, line)
                    raise
            return self.read(place, name)

    def _undo_row(self, d, name, line) -> None:
        try:
            self._reindex(d, name, line=line)
        except MemoryError_:
            pass

    def delete(self, place: str, name: str, sha: str) -> dict:
        with self._lock:
            p = self._path(place, name)
            raw = self._read(p)
            if self._token(p, raw) != sha:
                raise Changed("Агент змінив цей запис, поки ви його переглядали. Перегляньте нову версію, перш ніж видаляти.")
            row = self._reindex(p.parent, name)                    # перелік, копія, і лише тоді сам файл
            try:
                kid = self._keep(place, name, raw, row, "delete")
                p.unlink()
            except (OSError, MemoryError_) as e:
                if row:
                    self._undo_row(p.parent, name, row)
                raise MemoryError_(f"Не вдалося видалити: {getattr(e, 'strerror', None) or e}") from None
            return {"id": kid}

    # ---- кошик ----
    def _keep(self, place, name, raw: bytes, row, why: str) -> str:
        self._n = (self._n + 1) & 0xFFFF           # копії тієї самої секунди теж ідуть за порядком
        kid = f"{int(self._now())}-{self._n:04x}{secrets.token_hex(2)}"
        rec = {"id": kid, "at": self._now(), "place": place, "file": name, "line": row, "why": why, "text": raw.decode("utf-8", errors="surrogateescape")}
        self._write(self.trash / f"{kid}.json", json.dumps(rec).encode("utf-8"))       # surrogateescape переживає JSON як \\udcXX
        self._purge()
        return kid

    def _purge(self) -> None:
        for f in self.trash.glob("*.json") if self.trash.is_dir() else []:
            try:
                if int(f.name.split("-")[0]) < self._now() - TRASH_DAYS * 86400:
                    f.unlink()
            except (OSError, ValueError):
                pass

    def _trash(self) -> list[dict]:
        out = []
        for f in sorted(self.trash.glob("*.json"), reverse=True) if self.trash.is_dir() else []:
            try:
                r = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(r, dict):
                out.append(r)
        return out

    def _previous(self, place, name) -> dict | None:
        """Остання версія до правки в Mozok: {at, body, title, hook, description}; title і hook — None, якщо в переліку її не було."""
        r = next((r for r in self._trash() if r.get("why") == "edit" and (r.get("place"), r.get("file")) == (place, name)), None)
        if not r:
            return None
        lines, body = _split(r["text"].replace("\r\n", "\n"))
        first, _, rest = (r.get("line") or "").partition("\n")
        m = self._row(first)
        hook = re.sub(r"\s+", " ", re.sub(r"^\s*[—–:-]\s*", "", m[2]) + " " + rest).strip() if m else None
        return {"at": r["at"], "body": body, "title": m[0] if m else None, "hook": hook, "description": _head(lines).get("description") or ""}

    def _removed(self, place) -> list[dict]:
        out, seen = [], set()
        for r in self._trash():
            if r.get("file") in seen:             # видаляли двічі — повертається останнє
                continue
            if r.get("why") == "delete" and r.get("place") == place and not (self.root / place / "memory" / str(r.get("file"))).exists():
                seen.add(r["file"])
                m = _LINK.match((r.get("line") or "").split("\n")[0])
                out.append({"id": r["id"], "file": r["file"], "title": m.group(2) if m else r["file"], "at": r["at"]})
        return out[:20]

    def restore(self, kid: str) -> dict:
        with self._lock:
            if not re.fullmatch(r"\d+-[0-9a-f]{8}", str(kid)):
                raise MemoryError_("Цього запису в кошику вже немає.")
            f = self.trash / f"{kid}.json"
            try:
                r = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise MemoryError_("Цього запису в кошику вже немає.") from None
            p = self._path(r["place"], r["file"])
            if p.exists():
                raise MemoryError_("Запис із такою назвою вже є: агент створив його знову.")
            if r.get("line"):                     # перелік — першим: не читається він — не змінилось нічого, і можна повторити
                self._reindex(p.parent, p.name, line=r["line"])
            try:
                self._write(p, r["text"].encode("utf-8", errors="surrogateescape"))
            except MemoryError_:
                if r.get("line"):
                    self._undo_row(p.parent, p.name, None)
                raise
            f.unlink(missing_ok=True)
            return {"place": r["place"], "file": r["file"]}
