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

from . import paths, speech
from .agents import JARVIS_ID, AgentError
from .speech import SpeechError

MAX_AUDIO = 4 * 2**20                # 4 МБ ≈ 2 хв запису 16 кГц моно
MAX_SEC = 90
KEEP_SEC, KEEP = 600, 20
_SERVICE = "Mozok"
_STATE = paths.STATE / "agents"      # тут хук сесії лишає останню відповідь (agent_status.py)
CHAT_TITLE = "Голос"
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
    def __init__(self, device: str, actor: str, speak: bool):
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
        self._busy = threading.Lock()            # одне звернення за раз: агент відповідає по черзі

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
                raise VoiceError("Ключ уводять у вікні Mozok на сервері.")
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
                    raise VoiceError("Не вдалося зберегти ключ у сховищі облікових даних Windows.") from None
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
        self.facade.config.set("voice", {k: c[k] for k in DEFAULT})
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
    def submit(self, device: str, actor: str, audio: bytes | None = None, text: str | None = None, say: str | None = None, speak: bool = True) -> Turn:
        """Почати звернення; відповідь забирають через `turn`. say — лише озвучити текст (перевірка голосу)."""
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
        if not self._busy.acquire(blocking=False):
            raise VoiceError("Ще триває попереднє звернення.")
        t = Turn(device, actor, speak and c["tts"]["provider"] != "none")
        with self._cv:
            now = self._now()
            for k in [k for k, v in self._turns.items() if now - v.at > KEEP_SEC] + list(self._turns)[:-KEEP]:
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
                    if not text:
                        raise VoiceError("Не розчув. Спробуйте ще раз.")
                self._set(t, heard=text, state="thinking")
                target = c["target"] if c["target"] == "chat" or self.facade.agents.helper_name() else "chat"
                reply = (self._ask_helper if target == "helper" else self._ask_chat)(t, text, c["timeout"])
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
            self._busy.release()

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

    def _ask_helper(self, t: Turn, text: str, timeout: float) -> str:
        """Помічник живе в терміналі: набираємо звернення, а відповідь бере хук сесії, коли хід завершено."""
        ag = self.facade.agents
        if not ag.jarvis_alive():
            raise VoiceError(f"{ag.helper_name()} зараз не запущений.")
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
                    if not str(d["reply"]).strip():
                        raise VoiceError(f"{ag.helper_name()} завершив хід без відповіді.")
                    return str(d["reply"])
            raise VoiceError(f"{ag.helper_name()} не відповів за {int(timeout)} с. Відповідь шукайте в його сесії.")
        finally:
            mark.unlink(missing_ok=True)

    def _ask_chat(self, t: Turn, text: str, timeout: float) -> str:
        reg = self.facade.chats
        cid = (self.facade.config.get("voice", {}) or {}).get("chat")
        chat = reg.chats.get(cid) if cid else None
        if chat is None:
            chat = reg.create(CHAT_TITLE)
            self.facade.config.set("voice.chat", chat.meta["id"])
        with chat.lock:
            if chat.busy:
                raise VoiceError("Агент ще зайнятий попереднім запитом.")
            start = chat.seq
        chat.send(f"{text}\n\n{NOTE.format(device=t.device)}", "voice:" + t.device)
        end, rev, reply = time.monotonic() + timeout, -1, ""
        while time.monotonic() < end:
            v = chat.wait(start, rev, 1.0)
            rev = v["rev"]
            for e in v["events"]:
                if e["kind"] == "text" and not e.get("parent"):
                    reply = e["text"]
                elif e["kind"] == "error":
                    raise VoiceError(str(e.get("text") or "Агент не відповів."))
                elif e["kind"] == "result":
                    if not reply.strip():
                        raise VoiceError("Агент завершив хід без відповіді.")
                    return reply
            if v["pending"]:
                raise VoiceError("Агент просить дозволу: відповідь чекає у вікні Mozok, у розмові «Голос».")
        raise VoiceError(f"Агент не відповів за {int(timeout)} с. Відповідь буде в розмові «Голос».")

    def turn(self, tid: str, state: str | None = None, wait: float = 0) -> dict:
        """Стан звернення; з wait — чекати, доки він зміниться з `state`."""
        end = time.monotonic() + wait
        with self._cv:
            t = self._turns.get(tid)
            if t is None:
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
