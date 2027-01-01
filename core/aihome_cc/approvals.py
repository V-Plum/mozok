"""Запити агентів на схвалення: перелік на диску, строк, рішення людини й доля дії, яку застав перезапуск ядра (AH-260)."""
from __future__ import annotations
import json
import os
import pathlib
import secrets
import threading
import time

from . import paths
from . import eyes as eyes_mod
from . import approval_params
from .actions import ORIGIN, when as _when
from .gateway_error import GatewayError

_STORE = paths.STATE / "approvals.json"
TTL_SEC = 15 * 60
KEEP_DECIDED = 30
KEEP_ARGS_SEC = 15 * 60        # параметри вирішеного запиту: доти Telegram дописує підсумок під його текстом
MAX_PENDING = 12
BEGIN_FAILED = "Позначку «почато» не вдалося записати, тому дію не розпочато. Спробуйте ще раз."
INTERRUPTED_BEFORE = "Ядро перезапустилось до виконання: дію не розпочато. Запит можна повторити."
INTERRUPTED_RUNNING = ("Ядро перезапустилось під час виконання: невідомо, чи дія завершилась. Перевірте стан самі; "
                       "повторно Mozok її не запускає.")


def _same(a, b) -> bool:
    """Ті самі дані дослівно: для Python true, 1 і 1.0 рівні, а дія розрізняє їх."""
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


class Approvals:
    """Запити на схвалення. Стан: pending → approved → done | failed; pending → denied | expired.
    unknown — ядро зупинилось, коли дію вже було розпочато (AH-260): виконалась вона чи ні, невідомо."""

    def __init__(self, path: pathlib.Path = _STORE, ttl: float = TTL_SEC, now=time.time):
        self.path, self.ttl, self._now = path, ttl, now
        self._lock = threading.RLock()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            self._items: list[dict] = [r for r in raw if isinstance(r, dict) and r.get("id")]
        except (OSError, ValueError):
            self._items = []
        changed = False
        self.interrupted: list[dict] = []   # що застав перезапуск ядра — для журналу
        for r in self._items:
            if r.get("state") == "pending" and approval_params.unseen(r):      # запит зі старої версії: параметрів на картці не видно
                r.update(state="expired", decided_at=self._now())
                changed = True
        for r in self._items:               # ядро впало між «дозволено» й кінцем виконання — удруге не запускаємо ніколи
            if r.get("state") == "approved":
                if r.get("started"):        # дію вже було розпочато: казати «не вдалося» було б неправдою
                    at = _when(r["started"])
                    r.update(state="unknown", ok=None, result=INTERRUPTED_RUNNING.replace(
                        "під час виконання:", f"під час виконання (розпочато о {at}):") if at else INTERRUPTED_RUNNING)
                else:
                    r.update(state="failed", ok=False, result=INTERRUPTED_BEFORE)
                self.interrupted.append(dict(r))
                r["closed"] = self._now()
                changed = True
        if changed:
            try:
                self._save()
            except OSError:                 # не записалось — наступний старт побачить те саме й повторить
                pass

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            f.write(json.dumps(self._items, ensure_ascii=False, indent=1))
            f.flush()
            os.fsync(f.fileno())            # «дозволено» й «почато» мають пережити вимкнення живлення (AH-260)
        tmp.replace(self.path)

    def executing(self) -> list[dict]:
        """Дозволені запити, дія яких саме виконується."""
        with self._lock:
            return [dict(r) for r in self._items if r["state"] == "approved"]

    def _sweep(self) -> None:
        now, changed = self._now(), False
        for r in self._items:
            if r["state"] == "pending" and now > r["expires"]:
                r.update(state="expired", decided_at=now)
                changed = True
            elif r["state"] not in ("pending", "approved") and not 0 <= now - (r.get("closed") or r.get("decided_at") or 0) <= KEEP_ARGS_SEC:
                changed = approval_params.forget(r) or changed      # AH-340
        decided = [r for r in self._items if r["state"] != "pending"]
        if len(decided) > KEEP_DECIDED:
            drop = {r["id"] for r in decided[:-KEEP_DECIDED]}
            self._items = [r for r in self._items if r["id"] not in drop]
            changed = True
        if changed:
            self._save()

    def request(self, actor: str, tool: str, args: dict, title: str, target: str, summary: str,
                risk: str, rule: dict | None = None, params: list[dict] | None = None) -> tuple[dict, bool]:
        """Повертає (запис, чи він новий)."""
        # Розмова, що просила, — у самому записі: власник може вирішити ще до кінця виклику, а ядро — перезапуститись. Зображення
        # дістане лише вона, а решта дій однакові для всіх: дві розмови просять той самий перезапуск — запит один (першої).
        chat, own = (ORIGIN.get() or {}).get("chat") or "", tool in eyes_mod.MCP_TOOLS
        with self._lock:
            self._sweep()
            for r in self._items:           # той самий запит повторно — той самий запис, без дублів
                if r["state"] == "pending" and (r["actor"], r["tool"]) == (actor, tool) and _same(r["args"], args) and (not own or (r.get("chat") or "") == chat) and (r.get("rule") is None) == (rule is None):      # запит майстра не позичає чужої кнопки «завжди»
                    if chat and not r.get("chat"): r["chat"] = chat; self._save()
                    elif chat and chat not in (r["chat"], *r.get("also", ())): r.setdefault("also", []).append(chat); self._save()      # просить і ця розмова: помічник покаже запит у своєму чаті
                    return dict(r), False
            if sum(r["state"] == "pending" for r in self._items) >= MAX_PENDING:
                raise GatewayError("Забагато запитів чекає на схвалення. Дочекайтеся рішення власника.")
            now = self._now()
            rec = {"id": "ap_" + secrets.token_hex(6), "created": now, "expires": now + self.ttl, "actor": actor, "chat": chat,
                   "tool": tool, "args": args, "title": title, "target": target, "summary": summary, "risk": risk, **({"shown_params": params} if params else {}),      # параметри дії, як їх бачить людина
                   "rule": rule,       # сталий дозвіл, який можна дати на цю дію; None — лише разовий
                   "state": "pending", "decided_by": None, "decided_at": None, "ok": None, "result": None}
            self._items.append(rec)
            self._save()
            return dict(rec), True

    def note(self, rid: str, **more) -> dict | None:
        """Доповнити запит, що чекає: effects — «що сталося б» (порожньо — теж відповідь), opinion — друга думка (AH-236)."""
        with self._lock:
            for r in self._items:
                if r["id"] == rid and r["state"] == "pending":
                    r.update(more)
                    try:
                        self._save()
                    except OSError:              # запит уже збережено; без пояснення він так само дійсний
                        pass
                    return dict(r)
        return None

    def get(self, rid: str) -> dict:
        with self._lock:
            self._sweep()
            for r in self._items:
                if r["id"] == rid:
                    return dict(r)
        raise KeyError(rid)

    def pending(self) -> list[dict]:
        with self._lock:
            self._sweep()
            return [dict(r) for r in self._items if r["state"] == "pending"]

    def recent(self, limit: int = 20) -> list[dict]:
        with self._lock:
            self._sweep()
            return [dict(r) for r in self._items if r["state"] != "pending"][-limit:][::-1]

    def decide(self, rid: str, approve: bool, by: str) -> dict:
        """Рішення власника. Одноразове: вирішений чи згорілий запит удруге не вирішується."""
        with self._lock:
            self._sweep()
            for r in self._items:
                if r["id"] == rid:
                    if r["state"] != "pending":
                        raise GatewayError("Запит уже вирішено або він згорів.")
                    r.update(state="approved" if approve else "denied", decided_by=by, decided_at=self._now())
                    try:
                        self._save()
                    except OSError as e:     # на диску рішення немає — і в пам'яті не має бути: інакше запит завис би назавжди
                        r.update(state="pending", decided_by=None, decided_at=None)
                        raise GatewayError(DECIDE_FAILED) from e
                    return dict(r)
        raise KeyError(rid)

    def begin(self, rid: str) -> None:
        """Позначити на диску, що дію розпочато, — до самої дії. Не записалось — дія не починається."""
        with self._lock:
            for r in self._items:
                if r["id"] == rid:
                    r["started"] = self._now()
                    try:
                        self._save()
                    except OSError as e:
                        r.pop("started", None)      # на диску цього немає — і в пам'яті не має бути
                        raise GatewayError(BEGIN_FAILED) from e
                    return
        raise KeyError(rid)

    def finish(self, rid: str, ok: bool, result: str) -> dict:
        with self._lock:
            for r in self._items:
                if r["id"] == rid:
                    r.update(state="done" if ok else "failed", ok=ok, result=result, closed=self._now())
                    try:
                        self._save()
                    except OSError:          # дію вже виконано: підсумок має дійти, а на диск він ляже з наступним записом
                        pass
                    return dict(r)
        raise KeyError(rid)


DECIDE_FAILED = "Рішення не записалось на диск, запит ще чекає. Спробуйте ще раз."
