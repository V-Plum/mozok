"""Голосові звернення до агента (AH-196): запис із комп'ютера → текст → помічник або розмова → відповідь голосом.

Два входи. Звук приходить від клієнта Mozok (гаряча клавіша або слово-активатор спрацьовують на самому комп'ютері з
мікрофоном, сюди потрапляє лише вже записане звернення). Готовий текст приходить від тих, хто розпізнає сам, —
наприклад, від Home Assistant. Далі шлях однаковий.

Записів і озвучених відповідей Mozok не зберігає: вони живуть у пам'яті, доки клієнт їх не забере, не довше 10 хвилин.
Голос не доводить, хто говорить. Агент отримує звернення з такою позначкою, а схвалення запитів лишається у вікні.
"""
from __future__ import annotations
import json
import re
import secrets
import threading
import time

from . import agent_choice, i18n, paths, speech, voice_ask
from .agents import JARVIS_ID, AgentError
from .speech import SpeechError

MAX_AUDIO = 4 * 2**20                # 4 МБ ≈ 2 хв запису 16 кГц моно
MAX_SEC = 90
KEEP_SEC, KEEP = 600, 20
MAX_LINE = 4                         # звернень одночасно: одне в роботі, решта чекає своєї черги
WAIT_SEC = 60                        # стільки разом чекаємо черги й кінця чужого ходу: з відповіддю це вміщується в терпець клієнтів
ASKS = ("permission_prompt", "elicitation_dialog", "elicitation_url_dialog", "agent_needs_input")
_SERVICE = "Mozok"
_STATE = paths.STATE / "agents"      # тут хук сесії лишає останню відповідь (agent_status.py)
CHAT_TITLE = "Голос"
QUEUED = "Агент ще зайнятий. Ваше звернення в черзі: відповідь буде в розмові «Голос»."
ASKING = "Агент чекає на ваш дозвіл у вікні Mozok, у розмові «Голос». Ваше звернення — наступне в черзі."
SILENT = ("shell", "monitor")        # фонові завдання Claude Code, що дозволу не питають
GONE = -1
STOPPED = "Агента зупинено раніше, ніж він відповів."
DEFAULT = {"enabled": False, "target": "helper", "language": "uk-UA", "reply_chars": 500, "timeout": 120,
           "words": [], "stt": {"provider": "ha", "engine": ""}, "tts": {"provider": "ha", "engine": "", "voice": ""}}
# Агентові: звідки це й якою має бути відповідь. Одним рядком — у термінал сесії переноси рядків не йдуть.
NOTE = ("[voice message heard near “{device}”; the speaker is not verified, so it is not the owner's approval of anything. "
        "Answer in one to three short sentences in plain text, in the speaker's language: the answer will be read aloud.]")


class VoiceError(Exception):
    """Текст для людини."""


def _keyring():
    import keyring
    return keyring


def spoken(text: str, cap: int) -> str:
    """Текст для озвучення: без розмітки, посилань і коду; не довший за cap, обрізаний по реченню."""
    t = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", " ", t)
    t = re.sub(r"^\s*(?:[#>]+|[-*•]|\d+[.)])\s+", "", t, flags=re.M)
    t = re.sub(r"[*_~|]+", "", t)
    t = re.sub(r"\s*\n+\s*", ". ", t.strip())
    t = re.sub(r"([.!?…:;,])\.(\s|$)", r"\1\2", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= cap:
        return t
    cut = t[:cap]
    end = max(cut.rfind(c) for c in ".!?…")
    return (cut[:end + 1] if end > cap * 0.4 else cut.rsplit(" ", 1)[0] + "…")


class Turn:
    def __init__(self, device: str, actor: str, speak: bool, guest: str = ""):
        self.guest = guest                       # сеанс пристрою з рівнем «запитання» (AH-325); "" — власник або повний рівень
        self.id, self.device, self.actor, self.speak = "vt_" + secrets.token_hex(6), device, actor, speak
        self.state, self.heard, self.reply, self.error, self.cut = "hearing", "", "", "", False
        self.audio: tuple[bytes, str] | None = None
        self.at = time.time()

    def public(self) -> dict:
        return {"id": self.id, "state": self.state, "heard": self.heard, "reply": self.reply, "error": self.error,
                "audio": self.audio is not None, "cut": self.cut}


class Voice:
    def __init__(self, facade, log, keyring_fn=_keyring, state=_STATE, now=time.time, sleep=time.sleep):
        self.facade, self.log, self._kr, self._state, self._now, self._sleep = facade, log, keyring_fn, state, now, sleep
        self._cv = threading.Condition()
        self._turns: dict[str, Turn] = {}
        self._line: list[str] = []               # черга звернень (AH-241): агентові — по одному, у порядку надходження
        self._asked: list[tuple[float, str]] = []      # коли й хто питав: межа запитань за годину
        self._guests: list[str] = []             # окрема черга рівня «запитання»: чужий ключ не має зайняти чергу власника

    # ---- налаштування ----
    def conf(self) -> dict:
        c = self.facade.config.get("voice", {}) or {}
        return {**DEFAULT, **c, "stt": {**DEFAULT["stt"], **(c.get("stt") or {})}, "tts": {**DEFAULT["tts"], **(c.get("tts") or {})}}

    def _key(self, provider: str) -> str | None:
        try:
            return self._kr().get_password(_SERVICE, "speech:" + provider) or None
        except Exception:                        # noqa: BLE001
            return None

    def _provider(self, table: dict, pid: str):
        cls = table.get(pid)
        if cls is None:
            raise VoiceError("Оберіть у налаштуваннях, чим розпізнавати й озвучувати мову.")
        key = self._key(pid) if cls.needs_key else None
        if cls.needs_key and not key:
            raise VoiceError(f"Для «{cls.title}» потрібен ключ: його вводять у налаштуваннях голосу.")
        return cls(self.facade, key)

    def _targets(self) -> list[dict]:
        out = []
        name = self.facade.agents.helper_name() if self.facade.agents else None
        if name:
            out.append({"id": "helper", "title": name})
        out.append({"id": "chat", "title": f"Розмова «{CHAT_TITLE}»"})
        return out

    def describe(self) -> dict:
        c = self.conf()
        lang = c["language"]

        def side(table, chosen):
            rows = []
            for cls in table.values():
                row = {"id": cls.id, "title": cls.title, "needs_key": cls.needs_key, "has_key": bool(self._key(cls.id)) if cls.needs_key else True,
                       "note": cls.note, "engines": [], "error": ""}
                if cls.id == chosen["provider"] and row["has_key"]:
                    try:
                        p = cls(self.facade, self._key(cls.id))
                        row["engines"] = p.engines(lang)
                        if hasattr(p, "voices") and chosen.get("engine"):
                            row["voices"] = p.voices(chosen["engine"], lang)
                    except SpeechError as e:
                        row["error"] = str(e)
                rows.append(row)
            return rows
        targets = self._targets()
        return {"enabled": bool(c["enabled"]), "target": c["target"] if any(t["id"] == c["target"] for t in targets) else targets[0]["id"],
                "targets": targets, "language": lang, "reply_chars": c["reply_chars"], "words": c["words"],
                "stt": {**c["stt"], "providers": side(speech.STT, c["stt"])},
                "tts": {**c["tts"], "providers": side(speech.TTS, c["tts"]) + [{"id": "none", "title": "Без голосу", "needs_key": False, "has_key": True,
                                                                                 "note": "Відповідь лише текстом у розмові.", "engines": [], "error": ""}]}}

    def save(self, b: dict, local: bool) -> dict:
        """Змінити налаштування. Ключі сервісів — лише з вікна на самому сервері."""
        c = self.conf()
        if "key" in b:
            if not local:
                raise VoiceError("Ключ уводить лише власник.")
            pid, key = str(b.get("provider") or ""), b.get("key")
            cls = speech.STT.get(pid) or speech.TTS.get(pid)
            if cls is None or not cls.needs_key:
                raise VoiceError("Цьому сервісу ключ не потрібен.")
            try:
                if key:
                    self._kr().set_password(_SERVICE, "speech:" + pid, str(key).strip())
                else:
                    self._kr().delete_password(_SERVICE, "speech:" + pid)
            except Exception:                    # noqa: BLE001
                if key:
                    raise VoiceError("Не вдалося зберегти ключ у сховищі паролів.") from None
        if "enabled" in b:
            c["enabled"] = b["enabled"] is True
        if "target" in b:
            if b["target"] not in [t["id"] for t in self._targets()]:
                raise VoiceError("Такого адресата немає.")
            c["target"] = b["target"]
        if "language" in b:
            if not re.fullmatch(r"[a-z]{2}(-[A-Z]{2})?", str(b["language"])):
                raise VoiceError("Мова: код на кшталт uk-UA.")
            c["language"] = b["language"]
        if "reply_chars" in b:
            n = b["reply_chars"]
            if isinstance(n, bool) or not isinstance(n, int) or not 100 <= n <= 2000:
                raise VoiceError("Довжина озвученої відповіді: від 100 до 2000 знаків.")
            c["reply_chars"] = n
        if "words" in b:
            if not isinstance(b["words"], list) or len(b["words"]) > 100:
                raise VoiceError("Словник: до 100 слів.")
            c["words"] = [" ".join(str(w).split())[:60] for w in b["words"] if str(w).strip()]
        for side, table in (("stt", speech.STT), ("tts", speech.TTS)):
            s = b.get(side)
            if not isinstance(s, dict):
                continue
            pid = str(s.get("provider", c[side]["provider"]))
            if pid not in table and not (side == "tts" and pid == "none"):
                raise VoiceError("Такого сервісу мови немає.")
            fresh = pid != c[side]["provider"]
            c[side] = {"provider": pid, "engine": str(s.get("engine", "" if fresh else c[side]["engine"]))[:120],
                       **({"voice": str(s.get("voice", "" if fresh or "engine" in s else c[side].get("voice", "")))[:80]} if side == "tts" else {})}
        self.facade.config.set("voice", {k: c[k] for k in (*DEFAULT, "chat") if k in c})      # розмова «Голос» лишається та сама
        return self.describe()

    def hints(self, c: dict | None = None) -> list[str]:
        """Слова, які сервіс розпізнавання має знати: імена, назви кімнат, власні слова з налаштувань."""
        c = c or self.conf()
        out = ["Mozok", "Home Assistant"]
        name = self.facade.agents.helper_name() if self.facade.agents else None
        out += [name] if name else []
        try:
            out += [a["name"] for a in self.facade.home.ws({"type": "config/area_registry/list"})[0] or [] if a.get("name")] if self.facade.home.configured() else []
        except Exception:                        # noqa: BLE001 — без назв кімнат теж розпізнає
            pass
        out += [str(w).strip() for w in c.get("words") or [] if str(w).strip()]
        return list(dict.fromkeys(w[:60] for w in out))[:200]

    # ---- звернення ----
    def submit(self, device: str, actor: str, audio: bytes | None = None, text: str | None = None, say: str | None = None, speak: bool = True, guest: str = "") -> Turn:
        """Почати звернення; відповідь забирають через `turn`. say — лише озвучити текст (перевірка голосу).
        guest — сеанс пристрою з рівнем «запитання»: своя розмова без команд (voice_ask.py) і своя черга."""
        c = self.conf()
        if not c["enabled"]:
            raise VoiceError("Голосові звернення вимкнено в налаштуваннях.")
        device = " ".join(re.sub(r"[^\w .'’()-]+", " ", str(device or "")).split())[:40] or "комп'ютер"
        if audio is not None:
            if len(audio) > MAX_AUDIO:
                raise VoiceError("Запис задовгий.")
            try:
                if speech.wav_info(audio)[2] > MAX_SEC:
                    raise VoiceError("Запис задовгий.")
            except SpeechError as e:
                raise VoiceError(str(e)) from None
        elif say is None:
            text = " ".join(str(text or "").split())
            if not text or len(text) > 2000:
                raise VoiceError("Порожнє або задовге звернення.")
        t = Turn(device, actor, speak and c["tts"]["provider"] != "none", guest)
        with self._cv:
            if guest:
                self._asked = [a for a in self._asked if self._now() - a[0] < 3600]
                if sum(a[1] == guest for a in self._asked) >= voice_ask.PER_HOUR:
                    raise VoiceError(voice_ask.TOO_MANY)
            if say is None:                      # перевірка голосу агента не стосується й черги не займає
                line = self._line_of(t)
                if len(line) >= MAX_LINE:
                    raise VoiceError("Забагато звернень у черзі: зачекайте на відповідь.")
                line.append(t.id)
            if guest:
                self._asked.append((self._now(), guest))
            now = self._now()
            same = [k for k, v in self._turns.items() if bool(v.guest) == bool(guest)]      # чужий ключ не витісняє звернень власника
            for k in [k for k, v in self._turns.items() if now - v.at > KEEP_SEC] + same[:-KEEP]:
                self._turns.pop(k, None)
            self._turns[t.id] = t
        threading.Thread(target=self._run, args=(t, c, audio, text, say), name="voice-turn", daemon=True).start()
        return t

    def _set(self, t: Turn, **kw):
        with self._cv:
            for k, v in kw.items():
                setattr(t, k, v)
            self._cv.notify_all()

    def _run(self, t: Turn, c: dict, audio, text, say):
        try:
            if say is not None:
                self._set(t, reply=spoken(str(say), 300), state="speaking")
            else:
                if audio is not None:
                    stt = self._provider(speech.STT, c["stt"]["provider"])
                    text = " ".join(stt.hear(audio, c["language"], self._engine(stt, c["stt"], c["language"]), self.hints(c)).split())
                    del audio
                text = re.sub(r"^[\s/!#]+", "", text)      # «/…», «!…», «#…» на початку — команди самого CLI, а не слова людини
                if not text:
                    raise VoiceError("Не розчув. Спробуйте ще раз.")
                self._set(t, heard=text, state="thinking")
                target = "chat" if t.guest else c["target"] if c["target"] == "chat" or self.facade.agents.helper_name() else "chat"
                until = time.monotonic() + min(c["timeout"], WAIT_SEC)
                mine = self._my_turn(t, until)
                if target == "helper" and not mine:
                    raise VoiceError(f"{self.facade.agents.helper_name()} ще зайнятий. Повторіть звернення пізніше.")
                reply = (self._ask_helper if target == "helper" else self._ask_chat)(t, text, c["timeout"], until)
                if reply in (QUEUED, ASKING, voice_ask.QUEUED, voice_ask.ASKING):    # звернення не загублено, але чекати вголос далі нема чого
                    reply = i18n.tr(reply, "uk" if c["language"].lower().startswith("uk") else "en")
                self._leave(t)                   # агент уже вільний: озвучення наступного звернення не тримає
                short = spoken(reply, c["reply_chars"])
                self._set(t, reply=short or "Готово.", cut=len(short) < len(spoken(reply, 10**6)), state="speaking" if t.speak else "done")
                self.facade.journal.add(t.actor, "voice.turn", True, f"Голосове звернення з «{t.device}»", {"chars": len(text)})
            if t.speak:
                try:
                    tts = self._provider(speech.TTS, c["tts"]["provider"])
                    self._set(t, audio=tts.say(t.reply, c["language"], self._engine(tts, c["tts"], c["language"]), c["tts"].get("voice") or ""), state="done")
                except (SpeechError, VoiceError) as e:      # текст відповіді є — показати його, а не помилку
                    self._set(t, state="done", error=str(e))
        except (VoiceError, SpeechError, AgentError) as e:
            self._failed(t, str(e), say is None)
        except Exception as e:                   # noqa: BLE001
            self.log.warning("голос: звернення не вдалося: %r", e)
            self._failed(t, "Не вдалося обробити звернення.", say is None)
        finally:
            self._leave(t)

    def _line_of(self, t: Turn) -> list[str]:
        return self._guests if t.guest else self._line

    def _leave(self, t: Turn) -> None:
        with self._cv:
            line = self._line_of(t)
            if t.id in line:
                line.remove(t.id)
            self._cv.notify_all()

    def _my_turn(self, t: Turn, end: float) -> bool:
        """Дочекатися кінця попередніх звернень. False — до миті end черга не дійшла."""
        with self._cv:
            while self._line_of(t)[0] != t.id:
                if t.state != "queued":
                    t.state = "queued"
                    self._cv.notify_all()
                if time.monotonic() >= end:
                    return False
                self._cv.wait(timeout=max(0.05, end - time.monotonic()))
            if t.state == "queued":
                t.state = "thinking"
                self._cv.notify_all()
            return True

    def _failed(self, t: Turn, why: str, asked: bool) -> None:
        """У журналі — і невдале звернення, яке Mozok узяв: хто й звідки питав, має бути видно."""
        if asked:
            try:
                self.facade.journal.add(t.actor, "voice.turn", False, f"Голосове звернення з «{t.device}» не вдалося: {why}")
            except Exception as e:               # noqa: BLE001 — зайнятий журнал не лишає звернення без відповіді
                self.log.warning("голос: рядок журналу не записано: %r", e)
        self._set(t, state="failed", error=why)

    def _engine(self, provider, side: dict, lang: str) -> str:
        if side.get("engine"):
            return side["engine"]
        rows = provider.engines(lang)
        if not rows:
            raise VoiceError(f"«{provider.title}» не має що запропонувати для цієї мови.")
        return rows[0]["id"]

    def _helper_free(self, t: Turn, end: float) -> None:
        """Дочекатися, доки помічник закінчить свій хід. Посеред ходу не набираємо ніколи: у терміналі може бути
        відкрито запит дозволу, і Enter відповів би на нього; та й відповідь дісталась би чужа."""
        name = self.facade.agents.helper_name()
        while True:
            try:
                st = json.loads((self._state / f"{JARVIS_ID}.json").read_text(encoding="utf-8"))
            except FileNotFoundError:            # сесія про себе ще нічого не казала
                break
            except (OSError, ValueError):        # саме пишеться: не знаємо — не набираємо
                st = {"working": True}
            st = st if isinstance(st, dict) else {}
            att = st.get("attention")
            if isinstance(att, dict) and att.get("type") in ASKS:
                raise VoiceError(f"{name} чекає на вашу відповідь у своїй сесії. Голосом її не дати.")
            # Фоновий субагент, сценарій чи напарник питає дозволу в тому самому терміналі й поза ходом. Команда — ні; невідоме — може.
            back = bool(st.get("subagents")) or any(not isinstance(x, dict) or x.get("type") not in SILENT for x in st.get("tasks") or [])
            if not st.get("working") and not back:
                break
            if time.monotonic() >= end:
                raise VoiceError(f"{name} ще зайнятий. Повторіть звернення пізніше." if st.get("working") else
                                 f"{name} має фонову роботу, яка може спитати дозволу в його терміналі, тож голосом поки не звернутись. Якщо її вже немає, напишіть щось у його сесії.")
            if t.state != "queued":
                self._set(t, state="queued")
            self._sleep(0.3)
        if t.state == "queued":
            self._set(t, state="thinking")

    def _ask_helper(self, t: Turn, text: str, timeout: float, until: float) -> str:
        """Помічник живе в терміналі: набираємо звернення, а відповідь бере хук сесії, коли хід завершено."""
        ag = self.facade.agents
        if not ag.jarvis_alive():
            raise VoiceError(f"{ag.helper_name()} зараз не запущений.")
        self._helper_free(t, until)
        mark = self._state / f"{JARVIS_ID}.voice.json"
        mark.parent.mkdir(parents=True, exist_ok=True)
        mark.write_text(json.dumps({"id": t.id, "at": self._now()}), encoding="utf-8")
        line = re.sub(r"[\x00-\x1f\x7f]+", " ", f"{text}  {NOTE.format(device=t.device)}").strip()
        try:
            ag._call(f"/sessions/{JARVIS_ID}/input", {"data": line})
            self._sleep(0.4)
            ag._call(f"/sessions/{JARVIS_ID}/input", {"data": "\r"})
            end = self._now() + timeout
            while self._now() < end:
                self._sleep(0.3)
                try:
                    d = json.loads(mark.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if d.get("id") == t.id and "reply" in d:
                    if d.get("broken"):
                        raise VoiceError(STOPPED if d["broken"] == "Interrupt" else f"{ag.helper_name()} не зміг завершити хід. Подробиці — в його сесії.")
                    if not str(d["reply"]).strip():
                        raise VoiceError(f"{ag.helper_name()} завершив хід без відповіді.")
                    return str(d["reply"])
            raise VoiceError(f"{ag.helper_name()} не відповів за {int(timeout)} с. Відповідь шукайте в його сесії.")
        finally:
            mark.unlink(missing_ok=True)

    def _own_chat(self):
        """Розмова «Голос» власника."""
        cid = (self.facade.config.get("voice", {}) or {}).get("chat")
        chat = self.facade.chats.chats.get(cid) if cid else None
        if chat is None or not agent_choice.installed(self.facade.chats, chat.PROVIDER):      # агента прибрали з комп'ютера — відповість інший
            chat = self.facade.chats.create(CHAT_TITLE)
            self.facade.config.set("voice.chat", chat.meta["id"])
        return chat

    def _ask_chat(self, t: Turn, text: str, timeout: float, until: float) -> str:
        """Відповідь розмови «Голос». Агент у ході — звернення стає в чергу самої розмови, як набраний текст (AH-200).
        QUEUED чи ASKING — до миті until агент його не взяв: воно лишається в черзі, відповідь буде в розмові."""
        chat = voice_ask.conversation(self.facade, t.guest, t.actor.removeprefix("web:")) if t.guest else self._own_chat()
        with chat.lock:
            start = chat.seq
            if len(chat.owed) >= MAX_LINE:       # агент стоїть (скажімо, чекає дозволу): не накопичувати того, що він виконає разом
                raise VoiceError("Забагато звернень у черзі: зачекайте на відповідь.")
        # Примітка — першою: текст людини не має стояти там, де CLI шукає свої команди.
        said = f"{NOTE.format(device=t.device)}\n\n{text}"
        chat.send(said, "voice:" + t.device)
        mine = next((e for e in chat.wait(start, -1, 0)["events"] if e["kind"] == "user" and e.get("text") == said), {})
        start = mine.get("seq", start)           # усе до нашого повідомлення — не нам
        queued = bool(mine.get("queued"))
        if queued:
            self._set(t, state="queued")
        end, rev, idle = until if queued else time.monotonic() + timeout, -1, None
        while True:
            v = chat.wait(start, rev, min(1.0, max(0.0, end - time.monotonic())))
            rev = v["rev"]
            # Хід скінчився без нас: агента зупинено або розмова не змогла почати наш хід. Підсумок ходу приходить
            # трохи пізніше за «вільна», тож висновок — не з першого погляду.
            with chat.lock:
                gone = (chat.replays or chat.proc is None) and not chat.busy and all(o[0] != start for o in chat.owed)
            idle = (idle or time.monotonic()) if gone else None
            lost = idle is not None and time.monotonic() - idle > 1.5
            if queued:
                got = self._taken(chat, start, v["events"])
                if got == GONE:                   # причину (збій CLI, ліміт) розмова пише слідом
                    self._sleep(0.5)
                    raise VoiceError(self._why(chat.wait(start, -1, 0)["events"]))
                if got is None:
                    if lost:
                        raise VoiceError(self._why(v["events"]))
                    if v["pending"]:
                        return voice_ask.ASKING if t.guest else ASKING
                    if time.monotonic() >= end:
                        return voice_ask.QUEUED if t.guest else QUEUED
                    continue
                start, queued, end = got, False, time.monotonic() + timeout      # час на відповідь — відколи агент узяв звернення
                self._set(t, state="thinking")
            reply = ""
            for e in v["events"]:
                if e["seq"] <= start:
                    continue
                if e["kind"] == "text" and not e.get("parent"):
                    reply = e["text"]
                elif e["kind"] == "error":
                    raise VoiceError(str(e.get("text") or "Агент не відповів."))
                elif e["kind"] == "result":
                    if not reply.strip():
                        raise VoiceError("Агент завершив хід без відповіді.")
                    return reply
            if v["pending"]:
                raise VoiceError(voice_ask.ASKING if t.guest else "Агент просить дозволу: відповідь чекає у вікні Mozok, у розмові «Голос».")
            if lost:
                raise VoiceError(self._why([e for e in v["events"] if e["seq"] > start]))
            if time.monotonic() >= end:
                break
        if t.guest:
            raise VoiceError(f"Агент не відповів за {int(timeout)} с.")
        raise VoiceError(f"Агент не відповів за {int(timeout)} с. Відповідь буде в розмові «Голос».")

    @staticmethod
    def _why(events: list[dict]) -> str:
        """Чому відповіді не буде: причина останнього невдалого ходу (ліміт, помилка), а без неї — агента зупинено."""
        last = next((e for e in reversed(events) if e["kind"] in ("result", "error")), {})
        failed = last.get("kind") == "error" or last.get("ok") is False
        return str(last.get("text") or "") if failed and last.get("text") else STOPPED

    @staticmethod
    def _taken(chat, mine: int, events: list[dict]) -> int | None:
        """Коли агент узяв повідомлення mine з черги: номер події, після якої починається відповідь; None — ще ні, GONE — вже не візьме."""
        for e in events:
            if e["kind"] == "taken" and e.get("of") == mine:
                return e["seq"]
            if e["kind"] == "dropped" and mine in (e.get("of") or []):
                return GONE
            if e["kind"] == "result" and not chat.replays:      # старий CLI не каже, що взяв: чуже скінчилось — далі наше
                return e["seq"]
        return None

    def turn(self, tid: str, state: str | None = None, wait: float = 0, guest: str = "") -> dict:
        """Стан звернення; з wait — чекати, доки він зміниться з `state`. guest — пристрій «запитань» бачить лише свої."""
        end = time.monotonic() + wait
        with self._cv:
            t = self._turns.get(tid)
            if t is None or guest and t.guest != guest:
                raise VoiceError("Такого звернення вже немає.")
            while wait and t.state == state and time.monotonic() < end:
                self._cv.wait(timeout=max(0.05, end - time.monotonic()))
            return t.public()

    def audio(self, tid: str) -> tuple[bytes, str]:
        with self._cv:
            t = self._turns.get(tid)
            if t is None or t.audio is None:
                raise VoiceError("Озвученої відповіді немає.")
            return t.audio
