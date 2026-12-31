"""Оновлення Home Assistant (AH-158): що встановлено й що доступно — лише читання.

Джерело — сутності `update.*` у HA: ядро, ОС, Supervisor, додатки, інтеграції HACS, прошивки пристроїв.
Примітки до випуску беруться командою WebSocket `update/release_notes`. Встановлення звідси поки немає:
контрольоване оновлення (знімок → вікно тиші → бекап → оновлення → порівняння) — наступний крок.
"""
from __future__ import annotations
import re
import threading
import time

from .home import link

SYSTEM = {"update.home_assistant_core_update": 0, "update.home_assistant_operating_system_update": 1,
          "update.home_assistant_supervisor_update": 2}
F_NOTES, F_BACKUP = 16, 8
RETRY_SEC = 60.0


class UpdatesError(Exception):
    """Відмова з текстом для людини."""


def fetch_states() -> list[dict]:
    return link.states(max_age=0)


def fetch_notes(entity_id: str) -> str:
    res = link.ws({"type": "update/release_notes", "entity_id": entity_id}, timeout=30)[0]
    if res is None:
        raise UpdatesError("Примітки недоступні.")
    res = res or ""
    if isinstance(res, dict):                    # HA 2026.x: {"release_notes": "...", "messages": [...]}; раніше — рядок
        res = res.get("release_notes") or ""
    return res if isinstance(res, str) else ""


STORES = ("hacs/repositories/list", "marketplace/repositories/list")   # сховище доповнень: старе й нове ім'я
REPOS_TTL = 3600.0          # сторонні інтеграції з'являються рідко, а перелік сховища важить мегабайти
RESTART_MISSES = 5          # стільки невдалих читань «проблем» поспіль — і останнє відоме більше не показуємо


def fetch_extra(want_repos: bool = True) -> tuple[list[dict] | None, set[str] | None]:
    """«Проблеми» Home Assistant (repairs) і сховища сторонніх інтеграцій — для перезапуску після оновлень (AH-267).
    Кожна частина окремо: None — цього разу не прочиталось, попереднє лишається чинним."""
    cmds = [{"type": "repairs/list_issues"}] + ([{"type": "manifest/list"}] + [{"type": t} for t in STORES] if want_repos else [])
    res = link.ws(*cmds, timeout=20)
    issues = res[0]
    if isinstance(issues, dict):
        issues = issues.get("issues")
    repos = None
    if want_repos and (isinstance(res[1], list) or any(isinstance(r, list) for r in res[2:])):
        repos = custom_repos(res[1] if isinstance(res[1], list) else [])
        for store in res[2:]:
            repos |= store_repos(store if isinstance(store, list) else [])
    return (issues if isinstance(issues, list) else None), repos


_REPO = re.compile(r"github\.com/([\w.-]+/[\w.-]+)", re.I)


def _repo(url) -> str:
    m = _REPO.search(url if isinstance(url, str) else "")
    return m.group(1).lower().removesuffix(".git") if m else ""


def custom_repos(manifests: list[dict]) -> set[str]:
    """Сховища GitHub встановлених сторонніх інтеграцій: їхній код Home Assistant підхоплює лише після перезапуску.
    Картки й теми зі сховища доповнень сюди не потрапляють — їм перезапуск не потрібен."""
    out = set()
    for m in manifests:
        if isinstance(m, dict) and m.get("is_built_in") is False:
            out |= {_repo(m.get("documentation")), _repo(m.get("issue_tracker"))}
    return out - {""}


def store_repos(rows: list[dict]) -> set[str]:
    """Встановлені зі сховища доповнень інтеграції — точніше за маніфести: видно й ту, що не завантажилась."""
    return {str(r["full_name"]).lower() for r in rows
            if isinstance(r, dict) and r.get("installed") and r.get("category") == "integration" and r.get("full_name")}


def restart_pending(issues: list[dict]) -> list[dict]:
    """Для чого Home Assistant просить перезапуску: назва й відколи. Відхилені власником у HA не рахуються.
    Сховище заводить запис на кожну встановлену версію — та сама інтеграція, оновлена двічі, тут одна."""
    first: dict[str, dict] = {}
    for i in issues:
        if not isinstance(i, dict) or i.get("ignored") or i.get("dismissed_version"):
            continue
        if i.get("translation_key") == "restart_required" or str(i.get("issue_id") or "").startswith("restart_required"):
            name = str((i.get("translation_placeholders") or {}).get("name") or i.get("issue_domain") or i.get("domain") or "")[:80]
            since = i.get("created")
            if name not in first or str(since or "") < str(first[name]["since"] or ""):
                first[name] = {"name": name, "since": since}
    return sorted(first.values(), key=lambda x: (str(x["since"] or ""), x["name"]))


def shape(states: list[dict], repos: set[str] | frozenset = frozenset()) -> list[dict]:
    """Сутності update.* → рядки для сторінки: спершу система, далі те, що має оновлення."""
    out = []
    for s in states:
        eid = s.get("entity_id", "")
        if not eid.startswith("update."):
            continue
        a = s.get("attributes") or {}
        feats = a.get("supported_features") or 0
        name = a.get("title") or (a.get("friendly_name") or eid)
        if not a.get("title"):                       # «Офіс: лампа Firmware» → без службового хвоста
            for tail in (" Firmware", " firmware", " Update", " update"):
                if name.endswith(tail):
                    name = name[: -len(tail)]
        kind = "system" if eid in SYSTEM else "firmware" if a.get("device_class") == "firmware" else "software"
        out.append({"id": eid, "name": name, "kind": kind,
                    "available": s.get("state") == "on", "unavailable": s.get("state") in ("unavailable", "unknown"),
                    "installed": a.get("installed_version"), "latest": a.get("latest_version"),
                    "skipped": a.get("skipped_version"), "auto": bool(a.get("auto_update")),
                    "in_progress": bool(a.get("in_progress")), "percent": a.get("update_percentage"),
                    "url": a.get("release_url") or "", "summary": (a.get("release_summary") or "")[:600],
                    "has_notes": bool(feats & F_NOTES), "backup": bool(feats & F_BACKUP),
                    # після встановлення код підхопиться лише з перезапуском Home Assistant
                    "restart_after": kind == "software" and _repo(a.get("release_url")) in repos})
    out.sort(key=lambda x: (SYSTEM.get(x["id"], 9), not x["available"], {"software": 0, "firmware": 1}.get(x["kind"], 0), x["name"].lower()))
    return out


class Updates:
    def __init__(self, log, states=fetch_states, notes=fetch_notes, now=time.time, extra=fetch_extra):
        self.log, self._states, self._notes, self._now, self._extra = log, states, notes, now, extra
        self._restart: list[dict] = []           # для чого HA чекає перезапуску — останнє відоме
        self._repos: set[str] = set()
        self._repos_at: float | None = None
        self._misses = 0                         # скільки разів поспіль «проблеми» не прочитались
        self._tried: float | None = None         # коли востаннє пробували оновити перелік (вдало чи ні)
        self._stale = False                      # щойно щось оновили чи перезапустили: відоме вже не годиться
        self._lock = threading.Lock()
        self._cache: tuple[float, list[dict]] | None = None
        self._error = ""

    def describe(self, refresh: bool = False) -> dict:
        now = self._now()
        with self._lock:
            if refresh or self._stale or self._cache is None or now - self._cache[0] > 60:
                self._tried, self._stale = now, False
                try:
                    states = self._states()
                    issues = repos = None
                    try:                         # без цього перелік оновлень однаково корисний
                        issues, repos = self._extra(self._repos_at is None or now - self._repos_at > REPOS_TTL)
                    except Exception as e:       # noqa: BLE001
                        self.log.warning("оновлення: проблеми й сховища інтеграцій HA не прочитались: %r", e)
                    if repos is not None:
                        self._repos, self._repos_at = repos, now
                    if issues is not None:
                        self._restart, self._misses = restart_pending(issues), 0
                    else:
                        self._misses += 1
                        if self._misses >= RESTART_MISSES:     # давно не знаємо — не тримати «чекає на перезапуск» вічно
                            self._restart = []
                    self._cache, self._error = (now, shape(states, self._repos)), ""
                except Exception as e:           # noqa: BLE001 — HA може перезапускатись; показати останнє відоме
                    self._error = "Home Assistant не відповідає."
                    self.log.warning("оновлення: стани HA не прочитались: %r", e)
            items = self._cache[1] if self._cache else []
            return {"items": items, "available": sum(1 for x in items if x["available"]),
                    "at": self._cache[0] if self._cache else None, "error": self._error,
                    "restart": {"needed": bool(self._restart), "for": list(self._restart)}}

    def _warm(self, max_age: float) -> None:
        """Оновити перелік у фоні, якщо він застарів. Не частіше, ніж раз на хвилину, хоч би як часто питали й хоч би
        чим скінчилась попередня спроба: огляд будується щодві секунди, а Home Assistant може саме перезапускатись."""
        now, cache = self._now(), self._cache
        if cache is not None and now - cache[0] <= max_age and not self._stale:
            return
        if self._tried is not None and now - self._tried < RETRY_SEC:
            return
        self._tried = now
        threading.Thread(target=self.describe, daemon=True, name="updates-warm").start()

    def restart_wanted(self, max_age: float = 90.0) -> list[dict]:
        """Для чого Home Assistant чекає перезапуску — останнє відоме, без очікування (для «Огляду»).
        Застаріле не ховаємо (пункт не має блимати), а оновлюємо у фоні."""
        self._warm(max_age)
        return list(self._restart)

    def waiting(self, max_age: float = 600.0, warm: bool = True) -> int | None:
        """Скільки оновлень чекає — останнє відоме, без очікування (для бейджа розділу, AH-273). None — ще не знаємо.
        Застаріле не ховаємо (бейдж не має блимати), а оновлюємо у фоні — якщо warm (Home Assistant досяжний)."""
        if warm:
            self._warm(max_age)
        cache = self._cache
        return None if cache is None else sum(1 for x in cache[1] if x["available"])

    def forget(self) -> None:
        """Після оновлення чи перезапуску перелік уже не той: наступний запит прочитає його заново."""
        self._stale, self._tried = True, None

    def peek(self, max_age: float = 600.0) -> dict | None:
        """Останній відомий перелік без звернення до Home Assistant і без очікування (для знімка стану, AH-229).
        None — переліку немає, він застарий або його саме оновлюють; тоді оновлення запускається у фоні."""
        got = None
        if self._lock.acquire(blocking=False):
            try:
                if self._cache is not None and self._now() - self._cache[0] <= max_age:
                    got = {"items": list(self._cache[1]), "at": self._cache[0], "error": self._error}
            finally:
                self._lock.release()
            if got is None:
                self._warm(max_age)
        return got

    def notes(self, entity_id: str) -> str:
        item = next((x for x in self.describe()["items"] if x["id"] == entity_id), None)
        if item is None:
            raise KeyError(entity_id)
        if not item["has_notes"]:
            return item["summary"]
        try:
            return self._notes(entity_id)[:60_000]
        except UpdatesError:
            raise
        except Exception as e:                   # noqa: BLE001
            self.log.warning("оновлення: примітки %s не прочитались: %r", entity_id, e)
            raise UpdatesError("Не вдалося отримати примітки: Home Assistant не відповів.") from None
