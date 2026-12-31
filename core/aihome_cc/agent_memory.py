"""Пам'ять агента (AH-231): що Claude Code запам'ятав про дім і вподобання власника — переглянути, виправити, видалити.

Claude Code веде пам'ять окремо для кожної робочої теки: `<налаштування>/projects/<тека>/memory/`, по файлу на факт, і
перелік `MEMORY.md`, який агент читає на початку кожної розмови. Показуємо лише теки, з якими працює Mozok (типова, теки
розмов і доручень), а не всі проєкти користувача.

  • Файл, який агент змінив, поки власник його правив, не перезаписується: запис приймається лише до тієї версії, яку
    людина бачила.
  • Видалене й попередні версії виправленого лежать у `state/memory_trash/` ще 30 днів; звідти діє «Повернути».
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
MAX_FILE = 200_000
TRASH_DAYS = 30
_FILE = re.compile(r"^[\w][\w.\- ]{0,120}\.md$")
_LINK = re.compile(r"^(\s*[-*]\s*\[)([^\]\n]*)(\]\()([^)\n]+)(\))([^\n]*)$")
TYPES = ("user", "feedback", "project", "reference")


class MemoryError_(Exception):
    """Помилка з текстом для людини."""


class Changed(MemoryError_):
    """Файл змінився від часу, коли його відкрили."""


def slug(cwd: str) -> str:
    """Назва теки проєкту, як її складає Claude Code: усе, крім латинських літер і цифр, — дефіс."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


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


def _head(lines: list[str]) -> dict:
    out = {}
    for ln in lines:
        m = re.match(r"^\s*(name|description|type):(.*)$", ln)
        if m and m.group(1) not in out:
            out[m.group(1)] = _value(m.group(2))
    return out


class AgentMemory:
    def __init__(self, cwds, root: pathlib.Path | None = None, trash: pathlib.Path | None = None, now=time.time):
        self._cwds, self._now = cwds, now
        self.root = root or pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or pathlib.Path.home() / ".claude") / "projects"
        self.trash = trash or paths.STATE / "memory_trash"
        self._lock = threading.Lock()

    # ---- де шукати ----
    def places(self) -> list[dict]:
        out, seen = [], set()
        for cwd in self._cwds():
            key = slug(cwd).lower()
            if not cwd or key in seen:
                continue
            seen.add(key)
            d = self.root / slug(cwd) / "memory"
            n = sum(1 for _ in self._files(d))
            if n or not out:                      # типова тека є завжди; решта — лише коли там щось є
                out.append({"id": slug(cwd), "cwd": str(cwd), "count": n})
        return out

    @staticmethod
    def _files(d: pathlib.Path):
        try:
            for p in sorted(d.iterdir()):
                if _FILE.match(p.name) and p.name.lower() != INDEX.lower() and p.is_file() and not p.is_symlink():
                    yield p
        except OSError:
            return

    def _dir(self, place: str) -> pathlib.Path:
        if not any(p["id"] == place for p in self.places()):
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
    def _index(self, d: pathlib.Path) -> dict[str, dict]:
        out = {}
        try:
            text = (d / INDEX).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return out
        for ln in text.replace("\r\n", "\n").split("\n"):
            m = _LINK.match(ln)
            if m:
                out.setdefault(m.group(4).strip(), {"title": m.group(2).strip(), "hook": re.sub(r"^\s*[—–:-]\s*", "", m.group(6)).strip()})
        return out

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
        for ln in rows:
            m = _LINK.match(ln)
            if m and m.group(4).strip() == name:
                was = was or ln
                if new is not None:
                    out.append(new)
                    new = None
                continue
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
        places = self.places()
        place = place if any(p["id"] == place for p in places) else (max(places, key=lambda p: p["count"])["id"] if places and not places[0]["count"] else places[0]["id"] if places else None)
        items = []
        if place:
            d = self.root / place / "memory"
            idx = self._index(d)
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
        return {"places": places, "place": place, "items": items, "removed": self._removed(place)}

    def read(self, place: str, name: str) -> dict:
        p = self._path(place, name)
        raw = self._read(p)
        lines, body = _split(raw.decode("utf-8", errors="replace").replace("\r\n", "\n"))
        h, row = _head(lines), self._index(p.parent).get(p.name) or {}
        return {"file": p.name, "title": row.get("title") or h.get("name") or p.stem, "hook": row.get("hook") or "", "description": h.get("description") or "",
                "described": any(re.match(r"^description:", x) for x in lines), "type": h.get("type") or "", "body": body, "sha": _sha(raw), "path": str(p)}

    # ---- зміни ----
    def save(self, place: str, name: str, sha: str, body: str, description: str | None = None, title: str | None = None, hook: str | None = None) -> dict:
        one = lambda s, n: re.sub(r"\s+", " ", str(s or "")).strip()[:n]
        with self._lock:
            p = self._path(place, name)
            raw = self._read(p)
            if _sha(raw) != sha:
                raise Changed("Агент змінив цей запис, поки ви його правили. Перегляньте нову версію й повторіть зміну.")
            old = raw.decode("utf-8", errors="replace")
            nl = "\r\n" if "\r\n" in old else "\n"
            lines, _ = _split(old.replace("\r\n", "\n"))
            body = str(body).replace("\r\n", "\n").strip("\n")
            if not body.strip():
                raise MemoryError_("Запис не може бути порожнім. Якщо він зайвий — видаліть його.")
            if description is not None and lines:
                for i, ln in enumerate(lines):
                    if ln.startswith("description:"):
                        cut = i + 1                   # опис у кілька рядків (продовження з відступом) замінюється цілком
                        while cut < len(lines) and re.match(r"^\s+\S", lines[cut]):
                            cut += 1
                        if one(description, 2000) != _value(ln[12:]) or cut > i + 1:
                            lines[i:cut] = ["description: " + json.dumps(one(description, 2000), ensure_ascii=False)]
                        break
            text = ("---\n" + "\n".join(lines) + "\n---\n\n" if lines else "") + body + "\n"
            data = text.replace("\n", nl).encode("utf-8")
            if len(data) > MAX_FILE:
                raise MemoryError_("Файл завеликий, щоб правити його тут.")
            if data != raw:
                self._keep(place, name, raw, None, "edit")
                self._write(p, data)
            if title is not None or hook is not None:
                row = self._index(p.parent).get(name)
                t = one(title, 200).replace("[", "(").replace("]", ")") or (row or {}).get("title") or p.stem
                h = one(hook, 1000) if hook is not None else (row or {}).get("hook") or ""
                if row != {"title": t, "hook": h}:
                    self._reindex(p.parent, name, t, h)
            return self.read(place, name)

    def delete(self, place: str, name: str, sha: str) -> dict:
        with self._lock:
            p = self._path(place, name)
            raw = self._read(p)
            if _sha(raw) != sha:
                raise Changed("Агент змінив цей запис, поки ви його переглядали. Перегляньте нову версію, перш ніж видаляти.")
            row = next((ln for ln in self._lines(p.parent) if (m := _LINK.match(ln)) and m.group(4).strip() == name), None)
            kid = self._keep(place, name, raw, row, "delete")      # спершу копія, потім видалення
            try:
                p.unlink()
            except OSError as e:
                raise MemoryError_(f"Не вдалося видалити: {e.strerror or e}") from None
            self._reindex(p.parent, name)
            return {"id": kid}

    @staticmethod
    def _lines(d: pathlib.Path) -> list[str]:
        try:
            return (d / INDEX).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").split("\n")
        except OSError:
            return []

    # ---- кошик ----
    def _keep(self, place, name, raw: bytes, row, why: str) -> str:
        kid = f"{int(self._now())}-{secrets.token_hex(4)}"
        rec = {"id": kid, "at": self._now(), "place": place, "file": name, "line": row, "why": why, "text": raw.decode("utf-8", errors="surrogateescape")}
        self._write(self.trash / f"{kid}.json", json.dumps(rec).encode("utf-8"))       # surrogateescape переживає JSON як \\udcXX
        for f in self.trash.glob("*.json"):
            try:
                if int(f.name.split("-")[0]) < self._now() - TRASH_DAYS * 86400:
                    f.unlink()
            except (OSError, ValueError):
                pass
        return kid

    def _removed(self, place) -> list[dict]:
        out = []
        for f in sorted(self.trash.glob("*.json"), reverse=True) if self.trash.is_dir() else []:
            try:
                r = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if r.get("why") == "delete" and r.get("place") == place and not (self.root / place / "memory" / str(r.get("file"))).exists():
                m = _LINK.match(r.get("line") or "")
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
            self._write(p, r["text"].encode("utf-8", errors="surrogateescape"))
            if r.get("line"):
                self._reindex(p.parent, p.name, line=r["line"])
            f.unlink(missing_ok=True)
            return {"place": r["place"], "file": r["file"]}
