"""Запит на дію Mozok у повідомленні з кнопками: те саме, що на картці у вікні (виділено з tg_approve.py, AH-335).

Параметри дії — єдине в запиті, що написав агент, тож показуємо їх усі. Схоже, що десь у запиті пароль чи ключ, — сюди йде
лише назва, а кнопки «Дозволити» немає: вирішити, не прочитавши, не можна.
"""
from __future__ import annotations
import re
import time

from . import chat_text, i18n
from .tg_secrets import holds_secret, knows
from .tg_text import line, units, visible

MAX_TEXT = 3500                  # межа Telegram — 4096 знаків UTF-16; решта — запас на підсумок
LONG = "Запит задовгий, щоб показати його тут повністю. Прочитайте й дозвольте його у вікні Mozok."
SECRET = "Схоже, у запиті є пароль чи ключ: сюди його не надіслано. Прочитайте й вирішіть запит у вікні Mozok."


class MozokAsks:
    def __init__(self, facade, tr, lang, lines):
        """lines — як розкласти значення на рядки (спільне із запитами розмов: довга порожнеча — позначкою)."""
        self.facade, self._tr, self._lang, self._lines = facade, tr, lang, lines
        self._safe: dict[str, tuple[bool, list]] = {}      # запит → чи немає в ньому секретів: дані запиту не міняються

    def _check(self, rec: dict) -> tuple[bool, list]:
        rid = rec["id"]
        if rid not in self._safe:
            try:
                known = chat_text.known_secrets(self.facade)
                words = "\n".join(str(rec.get(k) or "") for k in ("target", "summary"))
                ok = not (any(r.get("hidden") for r in rec.get("shown_params") or []) or knows(words, known) or holds_secret(rec.get("args"), known))
            except Exception:             # noqa: BLE001 — не перевірили: вважаємо, що секрет є
                known, ok = [], False
            while len(self._safe) > 60:
                self._safe.pop(next(iter(self._safe)))
            self._safe[rid] = (ok, known)
        return self._safe[rid]

    def _params(self, rows: list[dict]) -> str:
        out = []
        for r in rows:
            body = self._lines(str(r["value"])) if r["value"] else [self._tr("(порожньо)")]
            out += [f"│ {line(r['name'])}: {body[0]}"] if len(body) == 1 else [f"│ {line(r['name'])}:", *("│ │ " + x for x in body)]
        return "\n\n" + self._tr("Параметри") + ":\n" + "\n".join(out)

    def render(self, rec: dict) -> tuple[str, bool]:
        """Текст запиту й чи можна дозволити його звідси."""
        tr = self._tr
        who = line(i18n.tr_actor(rec["actor"], self._lang())).removeprefix("mcp:")
        text = tr("Агент просить дозволу") + f": {who}\n\n{line(tr(rec['title']))}"
        ok, known = self._check(rec)
        if not ok:
            return visible(chat_text.mask(text, known)).strip() + "\n\n" + tr(SECRET), False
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
