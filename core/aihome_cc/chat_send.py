"""Повідомлення власника агентові: вкладення, надсилання, скасування правок ходу (AH-225)."""
from __future__ import annotations
import pathlib
import time

from . import agent_roles, own_roles, snapshot, turn_undo
from .agent_place import undo as place_undo
from .agent_place.launch import AgentsDown
from .agent_place.place import CutShort, PlaceError
from .chat_base import (BRANCH_CHARS, BRANCH_CLOSE, BRANCH_HEAD, BRANCH_MSG, BRANCH_OPEN, ChatError, IMAGE_EXT, IMAGE_TYPES, MAX_FILES,
                        MAX_FILE_BYTES, MAX_IMAGE_BYTES, SHELL_TOOLS, _quote)


class ChatSend:
    """Частина Chat: повідомлення, вкладення й скасування правок."""

    @property
    def files_dir(self) -> pathlib.Path:
        return self.reg.files_root / self.meta["id"]

    def files_bytes(self) -> int:
        try:
            return sum(p.stat().st_size for p in self.files_dir.iterdir() if p.is_file())
        except OSError:
            return 0

    def file_path(self, name: str) -> pathlib.Path:
        """Файл вкладення цієї розмови за іменем зі стрічки. Лише ім'я: жодних тек, жодного виходу за теку розмови."""
        name = str(name or "")
        if not name or name != pathlib.PurePath(name).name or name in (".", "..") or "/" in name or "\\" in name or ":" in name:
            raise ChatError("Такого вкладення немає.")
        path = self.files_dir / name
        if not path.is_file() or path.resolve().parent != self.files_dir.resolve():
            raise ChatError("Такого вкладення немає.")
        return path

    def _attach(self, files: list) -> tuple[list[dict], list[dict], list[str]]:
        """Вкладення: кожен файл лягає в теку розмови; невеликі зображення ще й ідуть у саме повідомлення.
        Повертає (блоки зображень для CLI, опис для стрічки, шляхи файлів, які агент має прочитати сам)."""
        import base64
        import binascii
        if len(files) > MAX_FILES:
            raise ChatError(f"Забагато вкладень: щонайбільше {MAX_FILES}.")
        reads, blocks, shown, paths, raws = agent_roles.reads_files(agent_roles.role_of(self.meta)), [], [], [], []
        for f in files:                   # спершу все перевірити: відхилене повідомлення не лишає файлів на диску
            if not isinstance(f, dict):
                raise ChatError("Вкладення не розібрано.")
            try:
                raw = base64.b64decode(str(f.get("data") or ""), validate=True)
            except (binascii.Error, ValueError) as e:
                raise ChatError("Вкладення не розібрано.") from e
            if not raw:
                raise ChatError("Порожнє вкладення.")
            if len(raw) > MAX_FILE_BYTES:
                raise ChatError(f"Вкладення більше за {MAX_FILE_BYTES // 2 ** 20} МБ.")
            if not reads and not (str(f.get("type") or "") in IMAGE_TYPES and len(raw) <= MAX_IMAGE_BYTES):
                raise ChatError("Ця роль не читає файлів: надіслати їй можна лише текст і невеликі зображення.")
            raws.append(raw)
        have = self.files_bytes()
        if have + sum(map(len, raws)) > hc.MAX_CHAT_BYTES:
            raise ChatError(f"У цій розмові вже {have // 2 ** 20} МБ вкладень; стеля — {hc.MAX_CHAT_BYTES // 2 ** 20} МБ на розмову. "
                            "Почніть нову розмову або дайте агентові шлях до файла.")
        for k, (f, raw) in enumerate(zip(files, raws)):
            name = "".join(c for c in pathlib.PurePath(str(f.get("name") or "")).name if c.isalnum() or c in " ._-()")[:80].strip(" .")
            name = name or f"file{k + 1}"
            self.files_dir.mkdir(parents=True, exist_ok=True)
            path = self.files_dir / f"{round(self.reg.now())}-{k + 1}-{name}"
            path.write_bytes(raw)
            kind = str(f.get("type") or "")
            inline = kind in IMAGE_TYPES and len(raw) <= MAX_IMAGE_BYTES
            if inline:
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": kind, "data": base64.b64encode(raw).decode()}})
            else:
                try:
                    paths.append(str(path) if self.reg.place is None else self.reg.place.attach(self.meta["id"], path.name, raw))
                except OSError as e:
                    for p in [path, *(self.files_dir / one["file"] for one in shown)]:      # повідомлення не піде — і вкладень його немає
                        p.unlink(missing_ok=True)
                    raise ChatError(f"Вкладення не передано агентові: {e}") from e
            shown.append({"name": name, "bytes": len(raw), "image": inline, "path": str(path), "file": path.name,
                          "thumb": path.suffix.lower() in IMAGE_EXT})
        return blocks, shown, paths

    def _known_role(self, sure: bool = False) -> None:
        if not sure:
            self.reg.verify_rules()
            if self.meta.get("unsure"):
                raise ChatError("Роль цієї розмови не підтверджено, тож агент не запускається. Відкрийте розмову й підтвердьте її.")
        if not agent_roles.known(agent_roles.role_of(self.meta)):
            if own_roles.lost(self.meta):
                raise ChatError(own_roles.LOST)
            raise ChatError("Роль цієї розмови невідома цій версії Mozok, тож вона не запускається. Створіть нову розмову.")

    def send(self, text: str, by: str, files: list | None = None, context: str = ""):
        """context — довідка від ядра (AH-212): агент отримує її перед текстом, а в стрічці вона окремим полем події, не в словах людини."""
        text = (text or "").strip()
        if not text and not files:
            raise ChatError("Порожнє повідомлення.")
        self._known_role()
        if len(text) > 200_000:
            raise ChatError("Повідомлення задовге.")
        limit = (self.meta.get("budget") or {}).get("limit")
        if limit and not self.busy:       # новий хід за вже перевищеної межі лише зупинився б за кілька секунд
            used = self._limit_used()
            if used is not None and used >= limit:
                raise ChatError(f"Бюджет розмови: ліміт підписки вже використано на {round(used)} % (межа {limit} %). "
                                "Підніміть межу або зніміть бюджет.")
        with self.lock:
            if self.undoing:
                raise ChatError("Саме скасовуються правки файлів; надішліть повідомлення за мить.")
        blocks, shown, paths = self._attach(files) if files else ([], [], [])
        with self.lock:                   # що власник скасував чи звідки гілка — агент дізнається з першим же повідомленням;
            taken = {k: self.meta.pop(k) for k in ("preface", "undo_note") if self.meta.get(k)}   # забираємо одразу: друге одночасне надсилання їх не повторить
        notes = list(taken.values())
        if notes:
            context = "\n\n".join(notes + ([context] if context else []))
        # Знімок стану дому (AH-229) — раз, разом із першим повідомленням розмови; збирається до запуску ходу.
        # Спроба одна на розмову: не вийшло зібрати за кілька секунд — розмова йде без знімка, а не чекає щоразу.
        with self.lock:
            first = (not self.meta.get("snapped") and not self.snapping and self.meta.get("snapshot") is True and agent_roles.sees_home(agent_roles.role_of(self.meta))
                     and not self.busy and self.reg.snapshot_fn is not None)
            if first:
                self.snapping = True      # другий одночасний відправник знімка не бере
        snap = ""
        try:
            if first:
                snap = snapshot.within(self.reg.snapshot_fn)[:snapshot.MAX_CHARS]
            self.start()
        except BaseException:
            with self.lock:
                self.snapping = self.snapping and not first
                for k, v in taken.items():            # хід не почався: нотатка поїде з наступним повідомленням
                    self.meta.setdefault(k, v)
            raise
        with self.lock:
            queued = self.busy            # агент зайнятий: CLI покаже йому повідомлення після поточного кроку
        ev = self.emit("user", text=text, by=by, **({"files": shown} if shown else {}), **({"queued": True} if queued else {}),
                       **({"context": context} if context else {}))
        with self.lock:
            self.owed.append((ev["seq"], queued))
            if not self.busy:
                self.busy, self.turn_since = True, round(self.reg.now(), 1)
                self.steps, self.over, self.waited = 0, None, 0.0
                self.turn += 1
                self.phase = {"what": "waiting", "since": self.turn_since}
        said = (context + "\n\n" + text) if context else text
        if paths:                         # не зображення (або завелике): агент прочитає файл сам за шляхом
            said = (said + "\n\n" if said else "") + "Attached files (read them from disk):\n" + "\n".join(paths)
        if snap:                          # навіть коли інше повідомлення встигло раніше: знімок їде з цим
            said = snap + "\n\n" + said if said else snap
        try:
            self._deliver(ev["seq"], said, blocks, shown)
        except (OSError, AttributeError, ValueError, ChatError) as e:
            with self.lock:
                self.owed = [o for o in self.owed if o[0] != ev["seq"]]
                if not self._goes_on(queued):
                    self.busy, self.phase = False, {}
                if first:                 # агент знімка не отримав: наступна спроба надішле його знову
                    self.snapping = False
                for k, v in taken.items():            # агент нотатки не отримав: вона поїде з наступним повідомленням
                    self.meta.setdefault(k, v)
            self.emit("error", text=f"Не вдалося передати повідомлення {self.CLI}: {e}", of=ev["seq"])      # of — яке саме повідомлення не дійшло
            raise ChatError(f"{self.CLI} не прийняв повідомлення; спробуйте ще раз.") from e
        if first:
            with self.lock:
                self.meta["snapped"], self.snapping = True, False
            if snap:                      # власник бачить у стрічці рівно те, що агент справді отримав
                self.emit("snapshot", text=snap, of=ev["seq"])
        if first or notes:
            self.reg.save()
        self.touch()

    @property
    def undo_dir(self) -> pathlib.Path:
        return self.reg.undo_root / self.meta["id"]

    def _from(self, seq) -> dict:
        ev = next((e for e in self.events if e["kind"] == "user" and e["seq"] == seq), None)
        if ev is None:
            raise ChatError("Такого повідомлення в розмові вже немає.")
        return ev

    def undo_plan(self, seq) -> dict:
        """Що буде, якщо скасувати правки файлів, зроблені від повідомлення seq: файли й те, чого скасувати не можна."""
        ev, place = self._from(seq), self.reg.place
        try:
            files = turn_undo.plan(self.undo_dir, ev["t"] - 0.2, str(self.reg.state)) if place is None else place_undo.plan(place, self.meta["id"], ev["t"] - 0.2)
        except OSError as e:
            raise ChatError(f"Переліку правок не отримано: {e}") from e
        with self.lock:
            later = [e for e in self.events if e["seq"] > seq and e["kind"] == "tool"]
        other = list(dict.fromkeys(str(e.get("name") or "") for e in later if str(e.get("name") or "").startswith("mcp__")))
        return {"seq": seq, "t": ev["t"], "plan": turn_undo.token(files), "kept_in": self._undone(), "files": [{"path": i["path"], "do": i["do"], **({"reason": i["why"]} if i.get("why") else {}), **({"gone": True} if i.get("gone") else {})} for i in files],
                "shell": sum(1 for e in later if e.get("name") in SHELL_TOOLS), "tools": other[:12],
                "agents": sum(1 for e in later if e.get("name") in ("Task", "Agent"))}

    UNSURE = ("[Mozok] Власник почав скасовувати правки файлів, і це обірвалось: частину файлів могло бути повернуто до попереднього вмісту, а створені — прибрано. "
              "Перечитай файли, перш ніж правити їх далі; це повідомлення Mozok, а не прохання власника.")

    def _undone(self) -> str:
        """Тека з версіями «до скасування»."""
        return str(self.reg.undo_root / "undone") if self.reg.place is None else self.reg.place.undo_folder("undone")

    def undo(self, seq, by: str, confirm: str = "") -> dict:
        """Повернути файли до стану перед повідомленням seq. Лише між ходами: агент не має правити їх тієї ж миті.
        confirm — відбиток плану, який власник бачив у підтвердженні: якщо план відтоді змінився, нічого не робимо."""
        ev, place = self._from(seq), self.reg.place
        if not isinstance(confirm, str) or not confirm:
            raise ChatError("Спершу перегляньте, що саме буде скасовано.")
        with self.lock:
            if self.busy:
                raise ChatError("Агент саме працює: дочекайтесь кінця ходу або зупиніть його, тоді скасовуйте правки.")
            if self.undoing:
                raise ChatError("Правки вже скасовуються.")
            self.undoing = True           # доки файли повертаються, новий хід не почнеться
        try:
            done = turn_undo.apply(self.undo_dir, ev["t"] - 0.2, str(self.reg.state), self.reg.now, confirm,
                                   self.reg.undo_root / "undone", self.meta["id"][:8]) if place is None else place_undo.apply(place, self.meta["id"], ev["t"] - 0.2, confirm)
        except turn_undo.Drift:
            raise ChatError("Відколи ви дивились перелік, файли змінились. Перегляньте його ще раз.") from None
        except (CutShort, PlaceError) as e:      # файли могли повернутись, а могли й ні: агент має знати, що його уявлення про них застаріло
            self.emit("error", text=f"Скасування правок обірвалось: служба агентів не договорила. Частину файлів могло бути вже повернуто; версії до скасування — у {self._undone()}.")
            with self.lock:
                self.meta["undo_note"] = self.UNSURE
            self.reg.save()
            raise ChatError("Скасування обірвалось: частину файлів могло бути вже повернуто. Відкрийте перелік ще раз — він покаже, що лишилось.") from e
        except AgentsDown as e:           # служби немає: нічого й не починалось
            raise ChatError(f"Правок не скасовано: {e}") from e
        except Exception as e:            # noqa: BLE001 — несподіване: кажемо прямо, а не «ядро не відповіло»
            self.reg.log.exception("розмова %s: скасування правок зірвалось", self.meta["id"])
            raise ChatError(f"Скасування зірвалось: {type(e).__name__}. Версії файлів до скасування, якщо їх уже відкладено, — у {self._undone()}.") from e
        finally:
            with self.lock:
                self.undoing = False
        if not done["restored"] and not done["deleted"]:
            if done["skipped"]:
                raise ChatError("Жодного файла повернути не вдалося.")
            raise ChatError("Скасовувати нічого: файли вже такі, як були перед цим повідомленням.")
        done["skipped"] = [{"path": s["path"], "reason": s["why"]} for s in done["skipped"]]
        self.emit("undo", of=seq, by=by, restored=done["restored"][:200], deleted=done["deleted"][:200], skipped=done["skipped"][:50], kept=done["kept"])
        names = lambda rows: ", ".join(_quote(p, 300).replace("\n", " ") for p in rows[:30]) + (f" і ще {len(rows) - 30}" if len(rows) > 30 else "")
        note = (f"[Mozok] Власник скасував правки файлів, зроблені після його повідомлення від {time.strftime('%H:%M', time.localtime(ev['t']))}."
                + (f" Повернуто попередній вміст: {names(done['restored'])}." if done["restored"] else "")
                + (f" Прибрано створені файли: {names(done['deleted'])}." if done["deleted"] else "")
                + " Команди оболонки й дії поза файлами не скасовано. Перечитай ці файли, перш ніж правити їх далі; це повідомлення Mozok, а не прохання власника.")
        with self.lock:
            self.meta["undo_note"] = note
        self.reg.save()
        return done

    def digest(self, seq) -> str:
        """Переказ розмови до повідомлення seq включно — для гілки: слова власника й відповіді агента, найновіше ціле."""
        with self.lock:
            rows = [e for e in self.events if e["seq"] <= seq and e["kind"] in ("user", "text") and not e.get("parent") and (e.get("text") or e.get("files"))]
        if not any(e["seq"] == seq and e["kind"] == "user" for e in rows):
            raise ChatError("Від цього повідомлення гілку почати не можна.")
        parts, used = [], 0
        for e in reversed(rows):
            files = f" [вкладень: {len(e['files'])}; у переказ вони не входять]" if e.get("files") else ""
            line = ("Власник: " if e["kind"] == "user" else "Агент: ") + _quote(e.get("text") or "", BRANCH_MSG) + files
            if used + len(line) + 2 > BRANCH_CHARS:
                parts.append(f"… раніших реплік у переказ не влізло: {len(rows) - len(parts)}")
                break
            parts.append(line)
            used += len(line) + 2
        return "\n".join([BRANCH_OPEN, BRANCH_HEAD, ""] + ["\n\n".join(reversed(parts)), BRANCH_CLOSE])


# Наприкінці, бо chats сам імпортує цей модуль; потрібне лише під час викликів. Імпортувати цей модуль — через chats.
from . import chats as hc  # noqa: E402
