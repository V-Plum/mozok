"""Мова для голосових звернень (AH-196): розпізнавання й озвучення через змінних постачальників.

Постачальник — клас із `id`, `title`, `needs_key` і методами `engines` та `hear` (розпізнавання) або `say` (озвучення).
Звук — WAV 16 кГц моно на вході, WAV або MP3 на виході. Ключі лежать у сховищі облікових даних Windows.
Нового постачальника додають у STT або TTS; решта Mozok про них нічого не знає.
"""
from __future__ import annotations
import base64
import io
import json
import urllib.error
import urllib.request
import wave

from . import home

TIMEOUT = 45


class SpeechError(Exception):
    """Текст для людини; ключів не містить."""


def wav_info(raw: bytes) -> tuple[int, int, float]:
    """(частота, канали, секунди). Не WAV — SpeechError."""
    try:
        with wave.open(io.BytesIO(raw)) as w:
            if w.getsampwidth() != 2 or w.getcomptype() != "NONE":
                raise SpeechError("Запис має бути у форматі WAV, 16 біт.")
            rate, block = w.getframerate() or 1, w.getnchannels() * 2
            frames = min(w.getnframes(), max(0, len(raw) - 44) // block)      # потоковий WAV пише в заголовок вигадану довжину
            return rate, w.getnchannels(), frames / float(rate)
    except (wave.Error, EOFError, ValueError):
        raise SpeechError("Запис не читається: потрібен WAV.") from None


def pcm_to_wav(pcm: bytes, rate: int = 24000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return out.getvalue()


def _http(method: str, url: str, headers: dict, body: bytes | None, timeout: float = TIMEOUT, who: str = "Сервіс мови") -> tuple[bytes, str]:
    req = urllib.request.Request(url, method=method, data=body, headers=headers)
    try:
        with home._open(req, timeout=timeout) as f:      # без переспрямувань: ключ не має піти на чужу адресу
            return f.read(), f.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise SpeechError(f"{who}: ключ не прийнято.") from None
        if e.code == 429:
            raise SpeechError(f"{who}: вичерпано ліміт запитів.") from None
        raise SpeechError(f"{who} відповів помилкою {e.code}.") from None
    except (OSError, ValueError):
        raise SpeechError(f"{who} не відповідає.") from None


def _json(raw: bytes, who: str) -> dict:
    try:
        d = json.loads(raw)
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise SpeechError(f"{who} відповів незрозуміло.")
    return d


class Provider:
    id = ""
    title = ""
    needs_key = False
    note = ""                                   # одне речення для налаштувань: що це і чого коштує

    def __init__(self, facade, key: str | None = None):
        self.facade, self.key = facade, key

    def engines(self, lang: str) -> list[dict]:
        """[{id, title, voices?}] — що можна обрати. Порожньо — обирати нічого."""
        return []


# ---- Home Assistant: усе, що в ньому вже налаштовано (Cloud, Google AI, додатки Whisper і Piper) ----
class _Ha(Provider):
    id, title = "ha", "Home Assistant"
    kind = ""

    def _link(self):
        link = self.facade.home
        if not link.configured():
            raise SpeechError("Home Assistant ще не під'єднано.")
        return link

    def engines(self, lang: str) -> list[dict]:
        try:
            rows = self._link().ws({"type": f"{self.kind}/engine/list", "language": lang})[0].get("providers") or []
            names = {s["entity_id"]: s["attributes"].get("friendly_name") for s in self._link().states() if s["entity_id"].startswith(self.kind + ".")}
        except SpeechError:
            raise
        except Exception:                       # noqa: BLE001 — HA недоступний чи старий
            raise SpeechError("Home Assistant не відповідає.") from None
        return [{"id": r["engine_id"], "title": names.get(r["engine_id"]) or r.get("name") or r["engine_id"]} for r in rows
                if r.get("supported_languages") is None or r["supported_languages"]]


def _bearer(link) -> str:
    try:
        tok = link.token()
    except home.HomeError as e:
        raise SpeechError(str(e)) from None
    except OSError:
        raise SpeechError("Home Assistant не відповідає.") from None
    if not tok:
        raise SpeechError("Home Assistant ще не під'єднано.")
    return "Bearer " + tok


class HaStt(_Ha):
    kind = "stt"
    note = "Те, що вже є у вашому Home Assistant: Home Assistant Cloud, Google AI, OpenAI або локальний додаток Whisper."

    def hear(self, wav: bytes, lang: str, engine: str, hints: list[str]) -> str:
        rate, ch, _ = wav_info(wav)
        link = self._link()
        head = {"Authorization": _bearer(link), "Content-Type": "audio/wav",
                "X-Speech-Content": f"format=wav; codec=pcm; sample_rate={rate}; bit_rate=16; channel={ch}; language={lang}"}
        d = _json(_http("POST", f"{link.url()}/api/stt/{urllib.request.quote(engine, safe='._')}", head, wav, who="Home Assistant")[0], "Home Assistant")
        if d.get("result") != "success":
            raise SpeechError("Home Assistant не розпізнав запис.")
        return str(d.get("text") or "").strip()


class HaTts(_Ha):
    kind = "tts"
    note = "Голоси, які вже є у вашому Home Assistant: Home Assistant Cloud, Google AI або локальний додаток Piper."

    def voices(self, engine: str, lang: str) -> list[dict]:
        try:
            rows = self._link().ws({"type": "tts/engine/voices", "engine_id": engine, "language": lang})[0].get("voices") or []
        except Exception:                       # noqa: BLE001
            return []
        return [{"id": v["voice_id"], "title": v.get("name") or v["voice_id"]} for v in rows]

    def say(self, text: str, lang: str, engine: str, voice: str) -> tuple[bytes, str]:
        link = self._link()
        try:
            d = link.request("POST", "/api/tts_get_url", {"engine_id": engine, "message": text, "language": lang, **({"options": {"voice": voice}} if voice else {})})
        except urllib.error.HTTPError as e:
            raise SpeechError(f"Home Assistant не озвучив відповідь (код {e.code}).") from None
        except (OSError, ValueError):
            raise SpeechError("Home Assistant не відповідає.") from None
        path = (d or {}).get("path") if isinstance(d, dict) else None
        if not isinstance(path, str) or not path.startswith("/api/tts_proxy/"):
            raise SpeechError("Home Assistant не озвучив відповідь.")
        raw, kind = _http("GET", link.url() + path, {"Authorization": _bearer(link)}, None, who="Home Assistant")
        return raw, "audio/wav" if path.endswith(".wav") or "wav" in kind else "audio/mpeg"


STT: dict[str, type[Provider]] = {HaStt.id: HaStt}
TTS: dict[str, type[Provider]] = {HaTts.id: HaTts}


# ---- Gemini: модель розпізнавання зі словником назв ----
class GeminiStt(Provider):
    id, title, needs_key = "gemini", "Google Gemini", True
    note = "Ключ Gemini API. Розуміє суміш мов і назви з вашого словника; є безкоштовний рівень. Запис іде в Google."
    URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
    MODELS = (("gemini-transcribe-1", "Gemini Transcribe"),)

    def engines(self, lang: str) -> list[dict]:
        return [{"id": m, "title": t} for m, t in self.MODELS]

    def hear(self, wav: bytes, lang: str, engine: str, hints: list[str]) -> str:
        langs = [lang] + (["en-US"] if not lang.startswith("en") else [])
        body = {"model": engine or self.MODELS[0][0], "store": False,
                "input": [{"type": "audio", "data": base64.b64encode(wav).decode("ascii"), "mime_type": "audio/wav"}],
                "generation_config": {"transcription_config": {"language_codes": langs, **({"custom_vocabulary": hints[:1000]} if hints else {})}}}
        d = _json(_http("POST", self.URL, {"x-goog-api-key": self.key, "Content-Type": "application/json"}, json.dumps(body).encode(), who="Gemini")[0], "Gemini")
        parts = [c.get("text", "") for s in d.get("steps") or [] if isinstance(s, dict) and s.get("type") == "model_output"
                 for c in s.get("content") or [] if isinstance(c, dict) and c.get("type") == "text"]
        return " ".join(parts).strip()


# ---- OpenAI ----
class OpenAiStt(Provider):
    id, title, needs_key = "openai", "OpenAI", True
    note = "Ключ OpenAI API, оплата за хвилину запису. Запис іде в OpenAI."
    URL = "https://api.openai.com/v1/audio/transcriptions"
    MODELS = (("gpt-transcribe", "GPT Transcribe"),)

    def engines(self, lang: str) -> list[dict]:
        return [{"id": m, "title": t} for m, t in self.MODELS]

    def hear(self, wav: bytes, lang: str, engine: str, hints: list[str]) -> str:
        fields = [("model", engine or self.MODELS[0][0]), ("response_format", "json"), ("languages[]", lang[:2])]
        if not lang.startswith("en"):
            fields.append(("languages[]", "en"))
        fields += [("keywords[]", h) for h in hints[:100] if not any(c in h for c in "<>\r\n")]
        mark = "mozok" + base64.b16encode(wav[:6] or b"0").decode() + "x7d1"
        body = b"".join(f'--{mark}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields)
        body += f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="voice.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode() + wav + f"\r\n--{mark}--\r\n".encode()
        d = _json(_http("POST", self.URL, {"Authorization": "Bearer " + self.key, "Content-Type": "multipart/form-data; boundary=" + mark}, body, who="OpenAI")[0], "OpenAI")
        return str(d.get("text") or "").strip()


# ---- Whisper на цьому комп'ютері: без ключів і без інтернету після першого завантаження моделі ----
class WhisperStt(Provider):
    id, title = "whisper", "Whisper на цьому комп'ютері"
    note = "Безкоштовно й без інтернету: запис не залишає сервер. Повільніше (10–20 с на репліку) й менш точно; модель завантажується один раз."
    # Виміряно на сервері без відеокарти: medium — 12–18 с на репліку; turbo повільніша й українську пише латинкою.
    MODELS = (("medium-q5_0", "Точніша (близько 540 МБ)"), ("small", "Швидка, помітно менш точна (близько 470 МБ)"))
    _loaded: dict = {}
    _lock = __import__("threading").Lock()

    @staticmethod
    def available() -> bool:
        import importlib.util
        return importlib.util.find_spec("pywhispercpp") is not None

    def engines(self, lang: str) -> list[dict]:
        if not self.available():
            raise SpeechError("Локальне розпізнавання не встановлено в цій збірці Mozok.")
        return [{"id": m, "title": t} for m, t in self.MODELS]

    def hear(self, wav: bytes, lang: str, engine: str, hints: list[str]) -> str:
        if not self.available():
            raise SpeechError("Локальне розпізнавання не встановлено в цій збірці Mozok.")
        import os
        import tempfile
        from . import paths
        name = engine or self.MODELS[0][0]
        if name not in [m for m, _ in self.MODELS]:
            raise SpeechError("Такої моделі Whisper немає.")
        with self._lock:                        # одна модель у пам'яті, одне розпізнавання за раз
            try:
                model = self._loaded.get(name)
                if model is None:
                    from pywhispercpp.model import Model
                    folder = paths.DATA / "models" / "whisper"
                    folder.mkdir(parents=True, exist_ok=True)
                    self._loaded.clear()
                    model = self._loaded[name] = Model(name, models_dir=str(folder), print_progress=False, print_realtime=False, redirect_whispercpp_logs_to=None)
                fd, path = tempfile.mkstemp(suffix=".wav")
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(wav)
                    segs = model.transcribe(path, language=lang[:2], initial_prompt=", ".join(hints[:60]) if hints else None)
                finally:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
            except SpeechError:
                raise
            except Exception:                   # noqa: BLE001 — немає мережі для першого завантаження, бракує пам'яті
                raise SpeechError("Whisper не впорався: модель не завантажилась або бракує пам'яті.") from None
        return " ".join(s.text.strip() for s in segs).strip()


for _cls in (GeminiStt, OpenAiStt, WhisperStt):
    STT[_cls.id] = _cls
