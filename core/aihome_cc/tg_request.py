"""Запит на дію Mozok у повідомленні з кнопками: те саме, що на картці у вікні (виділено з tg_approve.py, AH-335).

Параметри дії — єдине в запиті, що написав агент, тож показуємо їх усі. Схоже, що десь у запиті пароль чи ключ, — сюди йде
лише назва, а кнопки «Дозволити» немає: вирішити, не прочитавши, не можна.
"""
from __future__ import annotations
import json
import re
import time

from . import chat_text, i18n
from .tg_secrets import TooBig, holds_secret, knows
from .tg_text import line, units, visible

MAX_TEXT = 3500                  # межа Telegram — 4096 знаків UTF-16; решта — запас на підсумок
LONG = "Запит задовгий, щоб показати його тут повністю. Прочитайте й дозвольте його у вікні Mozok."
SECRET = "Схоже, у запиті є пароль чи ключ: сюди його не надіслано. Прочитайте й вирішіть запит у вікні Mozok."


class MozokAsks:
    def __init__(self, facade, tr, lang, lines):
        """lines — як розкласти значення на рядки (спільне із запитами розмов: довга порожнеча — позначкою)."""
        self.facade, self._tr, self._lang, self._lines = facade, tr, lang, lines
        self._seen: dict[tuple, str] = {}      # запит → чому його тут не показати: дані запиту не міняються, лише додаються наслідки

    def _why_not(self, rec: dict) -> str:
        """Чому запит не можна показати тут: SECRET, LONG або порожньо. Невдалої перевірки не запам'ятовуємо: наступного разу вона може вдатись."""
        key = (rec["id"], json.dumps(rec.get("effects"), ensure_ascii=False, default=str))
        if key not in self._seen:
            try:
                known = chat_text.known_secrets(self.facade)
                words = [str(x) for x in (rec.get("target"), rec.get("summary"), *(e.get("note") for e in rec.get("effects") or [])) if x]
                why = SECRET if any(r.get("hidden") for r in rec.get("shown_params") or []) or any(knows(x, known) for x in words) or holds_secret(rec.get("args"), known, *words) else ""
                if rec.get("args") is None:      # вирішений запит, параметри якого вже стерто (AH-340): не перевірити
                    return SECRET
            except TooBig:
                why = LONG
            except Exception:             # noqa: BLE001 — не перевірили: вважаємо, що секрет є
                return SECRET
            while len(self._seen) > 60:
                self._seen.pop(next(iter(self._seen)))
            self._seen[key] = why
        return self._seen[key]

    def result(self, rec: dict) -> str:
        """Чим скінчилась дія — словами для Telegram; порожньо, якщо сам запит сюди не йшов або в підсумку щось схоже на секрет."""
        text = str(rec.get("result") or "")
        try:
            known = chat_text.known_secrets(self.facade)
            return "" if not text or self._why_not(rec) == SECRET or knows(text, known) or holds_secret({"text": text}, known) else text
        except Exception:                 # noqa: BLE001 — не перевірили: не показуємо
            return ""

    def _params(self, rows: list[dict]) -> str:
        out = []
        for r in rows:
            body = self._lines(str(r["value"]))
            out += [f"│ {line(r['name'])}: {body[0]}"] if len(body) == 1 else [f"│ {line(r['name'])}:", *("│ │ " + x for x in body)]
        return "\n\n" + self._tr("Параметри") + ":\n" + "\n".join(out)

    def render(self, rec: dict) -> tuple[str, bool]:
        """Текст запиту й чи можна дозволити його звідси."""
        tr = self._tr
        who = line(i18n.tr_actor(rec["actor"], self._lang())).removeprefix("mcp:")
        text = tr("Агент просить дозволу") + f": {who}\n\n{line(tr(rec['title']))}"
        if why := self._why_not(rec):
            try:
                known = chat_text.known_secrets(self.facade)
            except Exception:             # noqa: BLE001
                known = ()
            return visible(chat_text.mask(text, known)).strip() + "\n\n" + tr(why), False
        text += f": {line(tr(rec['target']))}"
        if rec.get("summary"):                # тут бувають слова агента: кожен рядок із рискою, порожні підряд — один
            text += "\n\n" + "\n".join("│ " + x for x in re.sub(r"\n\s*\n+", "\n\n", "\n".join(str(tr(rec["summary"])).splitlines()).strip()).split("\n"))
        if rec.get("shown_params"):
            text += self._params(rec["shown_params"])
        notes = [line(tr(e["note"])) for e in rec.get("effects") or [] if e.get("note")]
        if notes:
            text += "\n\n" + tr("Якщо дозволити") + f" ({tr('стан на')} {time.strftime('%H:%M', time.localtime(rec['created']))}):" + "".join(f"\n• {n}" for n in notes)
        text = visible(text).strip()
        if units(text) <= MAX_TEXT:
            return text, True
        return text[:MAX_TEXT // 2 - 200].rstrip() + "…\n\n" + tr(LONG), False
