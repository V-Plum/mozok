"""Вартовий безпеки дому (AH-204): нові пристрої в мережі, вхід у Home Assistant, довгі токени, сертифікати,
відкритість Mozok назовні.

Лише читає й показує. Нічого не блокує, не видаляє й не міняє ні в роутері, ні в Home Assistant: що робити зі
знахідкою, вирішує людина. Чого перевірити не вдалося (роутер не показує переадресацію портів, токенові бракує
прав), про те сказано прямо — тиша не видається за «усе гаразд».
"""
from __future__ import annotations
import ipaddress
import json
import pathlib
import socket
import ssl
import threading
import time
import urllib.parse

from . import paths
from .engines.base import Engine

GROUP = "network"
TICK = 300
SLOW_EVERY = 3600                 # Home Assistant і сертифікати міняються рідко
SETTLE_DAYS = 14                  # нового пристрою ніхто не позначив — далі він просто знайомий (із записом у журналі)
TOKEN_IDLE_DAYS = 90
CERT_WARN_DAYS, CERT_NOTE_DAYS = 14, 30
MOZOK_PORTS = (8787, 8788, 8791)
MAX_NEW = 200
_STATE = paths.STATE / "security.json"


def random_mac(m: str) -> bool:
    return len(m) > 1 and m[1] in "26ae"


def cert_days(host: str, port: int, timeout: float = 8, now=time.time) -> tuple[float | None, str]:
    """Скільки днів лишилось сертифікатові, якому система довіряє. (None, причина) — дізнатись не вдалось;
    (-1, "") — він уже не діє. Власні сертифікати (роутер, запам'ятаний за відбитком) сюди не належать."""
    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw, ctx.wrap_socket(raw, server_hostname=host) as s:
            cert = s.getpeercert() or {}
        return (ssl.cert_time_to_seconds(cert["notAfter"]) - now()) / 86400, ""
    except ssl.SSLCertVerificationError as e:
        if getattr(e, "verify_code", None) == 10:           # X509_V_ERR_CERT_HAS_EXPIRED
            return -1, ""
        return None, "власний сертифікат"
    except (OSError, ValueError, KeyError, ssl.SSLError):
        return None, "немає відповіді"


def own_addresses() -> list[str]:
    """Усі IPv4-адреси цього комп'ютера (і приватні, і ні)."""
    out: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.168.255.255", 9))                # пакет не надсилається, лише вибір маршруту
            out.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        out += [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return list(dict.fromkeys(a for a in out if not a.startswith("127.")))


def _public(addr: str) -> bool:
    try:
        return ipaddress.ip_address(addr).is_global
    except ValueError:
        return False


def _resolve(host: str) -> list[str]:
    try:
        return list({i[4][0] for i in socket.getaddrinfo(host, None, socket.AF_INET)})
    except OSError:
        return []


def _days(sec: float) -> int:
    return int(sec // 86400)


def _stamp(v) -> float | None:
    """Час із відповіді Home Assistant (ISO 8601) → секунди."""
    if not isinstance(v, str) or not v:
        return None
    try:
        from datetime import datetime
        return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _clip(v, limit: int = 60) -> str:
    """Назва з роутера чи Home Assistant — чужий текст: один рядок, без керівних символів, обмеженої довжини."""
    s = "".join(c for c in str(v or "") if c.isprintable()).strip()
    return s[:limit] + ("…" if len(s) > limit else "")


class SecurityError(Exception):
    """Текст для людини."""


class Security(Engine):
    name = "security"

    def __init__(self, facade, log, state: pathlib.Path = _STATE, now=time.time, addresses=own_addresses, cert=cert_days, resolve=_resolve):
        super().__init__(facade, log, TICK)
        self._file, self._now, self._addresses, self._cert, self._resolve = state, now, addresses, cert, resolve
        self._lock = threading.RLock()
        self.confirmed: dict[str, str] = {}
        self.findings: list[dict] = []
        self.gaps: list[str] = []
        self._slow: tuple[float, list[dict], list[str]] | None = None
        self._at: float | None = None
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError
        except (OSError, ValueError):
            raw = {}
        self._known: dict[str, float] = {str(k): float(v) for k, v in (raw.get("known") or {}).items() if isinstance(v, (int, float))}
        self._new: dict[str, dict] = {str(k): v for k, v in (raw.get("new") or {}).items() if isinstance(v, dict)}
        self._base: dict[str, float] = {str(k): float(v) for k, v in (raw.get("base") or {}).items() if isinstance(v, (int, float))}

    def _save(self) -> None:
        tmp = self._file.with_name(self._file.name + ".tmp")
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"known": self._known, "new": self._new, "base": self._base}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._file)
        except OSError as e:
            self.log.warning("безпека: стан не записався: %r", e)

    # ---- мережа: нові пристрої й переадресація портів ----
    def _routers(self) -> list[tuple[dict, dict]]:
        net = getattr(self.facade, "network", None)
        if net is None or not net.configured():
            return []
        try:
            return net._all(TICK)
        except Exception as e:           # noqa: BLE001 — роутер не відповів: перевірку пропущено, а не «все гаразд»
            self.log.info("безпека: мережу не прочитано: %r", e)
            return []

    def _devices(self, rows: list[tuple[dict, dict]], now: float) -> bool:
        """Звіряє клієнтів роутерів зі знайомими. Перший знімок роутера — відлік: усе, що в ньому є, знайоме."""
        changed = False
        for rec, data in rows:
            rid = rec["id"]
            seen = [c for c in data.get("clients") or [] if c.get("id")]
            if rid not in self._base:
                for c in seen:
                    self._known.setdefault(c["id"], now)
                for k in data.get("known") or []:
                    if k.get("id"):
                        self._known.setdefault(k["id"], now)
                self._base[rid] = now
                changed = True
                continue
            for c in seen:
                m = c["id"]
                if m in self._known:
                    continue
                row = self._new.get(m)
                fresh = {"name": _clip(c.get("name") or m), "ip": _clip(c.get("ip") or "", 40), "vendor": _clip(c.get("vendor") or "", 40),
                         "wired": bool(c.get("wired")), "network": _clip(c.get("network") or c.get("ssid") or "", 40), "router": rid}
                if row is None:
                    if len(self._new) >= MAX_NEW:             # повінь адрес (гостьова мережа, атака) не роздуває файл
                        continue
                    self._new[m] = {**fresh, "at": now, "last": now}
                    changed = True
                    self.facade.journal.add("ядро", "security.new_device", True, f"Безпека: у мережі новий пристрій «{fresh['name']}»")
                elif now - row.get("last", 0) >= TICK:
                    row.update(fresh, last=now)
                    changed = True
        for m, row in list(self._new.items()):
            if now - row.get("at", now) >= SETTLE_DAYS * 86400:
                self._known[m] = row.get("at", now)
                del self._new[m]
                changed = True
                self.facade.journal.add("ядро", "security.settled", True,
                                        f"Безпека: пристрій «{row.get('name') or m}» у мережі вже {SETTLE_DAYS} днів, його ніхто не позначив — далі він вважається знайомим")
        return changed

    def _exposure(self, rows: list[tuple[dict, dict]], add, gaps: list[str]) -> None:
        mine = self._addresses()
        web = getattr(self.facade, "web", None)
        try:
            lan_open = bool(web and web.enabled())
        except Exception:                # noqa: BLE001
            lan_open = False
        outside = [a for a in mine if _public(a)]
        if outside and lan_open:
            add("sec:public", "warn", "Цей комп'ютер має адресу, видиму з інтернету, а доступ до Mozok із мережі ввімкнено",
                f"адреса {outside[0]}: вікно Mozok може бути досяжним ззовні. Mozok розрахований лише на домашню мережу")
        home = getattr(self.facade, "home", None)
        ha_ips, ha_port = [], None
        try:
            u = urllib.parse.urlsplit(home.url()) if home is not None and home.url() else None
        except Exception:                # noqa: BLE001
            u = None
        if u and u.hostname:
            ha_ips, ha_port = self._resolve(u.hostname), u.port or (443 if u.scheme == "https" else 80)
        for rec, data in rows:
            name = rec.get("name") or rec["id"]
            fw = data.get("forwards")
            if fw is None:
                gaps.append(f"Роутер «{name}» не показує переадресацію портів: чи відкрито щось в інтернет, Mozok не знає.")
                continue
            live = [f for f in fw if f.get("enabled", True)]
            for f in live:
                to_ip, to_port, label = str(f.get("to_ip") or ""), f.get("to_port"), _clip(f.get("name") or "без назви")
                if to_ip in mine and _covers(to_port, MOZOK_PORTS):
                    add(f"sec:forward:{rec['id']}:{f.get('port')}", "warn", f"Порт Mozok відкрито в інтернет: переадресація «{label}» на роутері «{name}»",
                        f"зовнішній порт {f.get('port')} веде на цей комп'ютер, порт {to_port}. Mozok розрахований лише на домашню мережу — приберіть переадресацію")
                elif to_ip in ha_ips and _covers(to_port, (ha_port,)):
                    add(f"sec:forward:{rec['id']}:{f.get('port')}", "note", f"Home Assistant відкрито в інтернет: переадресація «{label}» на роутері «{name}»",
                        "якщо це навмисно — переконайтесь, що в кожного користувача ввімкнено двофакторний вхід")
            add(f"sec:forwards:{rec['id']}", "ok", f"Переадресація портів на роутері «{name}»: {len(live)}" if live else f"На роутері «{name}» жоден порт не відкрито в інтернет",
                " · ".join(f"{_clip(f.get('name') or '?', 30)} → {f.get('to_ip')}:{f.get('to_port')}" for f in live[:4]) + (f" · +{len(live) - 4}" if len(live) > 4 else ""))

    # ---- Home Assistant: вхід, токени, сертифікат ----
    def _home(self, now: float) -> tuple[list[dict], list[str]]:
        out: list[dict] = []
        gaps: list[str] = []

        def add(id, state, title, detail=""):
            out.append({"id": id, "state": state, "title": title, "detail": detail})
        home = getattr(self.facade, "home", None)
        if home is None or not home.configured():
            return out, gaps
        url = urllib.parse.urlsplit(home.url())
        if url.scheme == "https" and url.hostname:
            days, why = self._cert(url.hostname, url.port or 443)
            if days is None:
                if why != "власний сертифікат":
                    gaps.append("Сертифікат Home Assistant перевірити не вдалося: немає відповіді.")
            elif days < 0:
                add("sec:cert:ha", "warn", "Сертифікат Home Assistant більше не діє", "з'єднання з ним браузери й застосунки вважатимуть небезпечним")
            elif days < CERT_WARN_DAYS:
                add("sec:cert:ha", "warn", f"Сертифікат Home Assistant спливає за {int(days)} дн.", "якщо він не поновлюється сам, поновіть його")
            elif days < CERT_NOTE_DAYS:
                add("sec:cert:ha", "note", f"Сертифікат Home Assistant спливає за {int(days)} дн.", "зазвичай він поновлюється сам")
            else:
                add("sec:cert:ha", "ok", "Сертифікат Home Assistant чинний", f"ще {int(days)} дн.")
        try:
            me = home.ws({"type": "auth/current_user"})[0] or {}
        except Exception as e:           # noqa: BLE001
            self.log.info("безпека: Home Assistant не відповів: %r", e)
            gaps.append("Home Assistant не відповів: вхід і токени не перевірено.")
            return out, gaps
        who = _clip(me.get("name") or "?")
        if not any(m.get("enabled") for m in me.get("mfa_modules") or []):
            add("sec:mfa:self", "note", f"Користувач Home Assistant «{who}», під яким працює Mozok, без двофакторного входу",
                "для окремого службового користувача з входом лише з домашньої мережі це прийнятно")
        try:
            users = home.ws({"type": "config/auth/list"})[0]
        except Exception:                # noqa: BLE001 — не адміністратор: переліку користувачів не дають
            users = None
        if not isinstance(users, list):
            gaps.append("Перелік користувачів Home Assistant недоступний: токен Mozok не має прав адміністратора.")
        else:
            people = [u for u in users if u.get("is_active") and not u.get("system_generated")]
            far = [_clip(u.get("name") or u.get("username") or "?", 30) for u in people
                   if not u.get("local_only") and (u.get("is_owner") or "system-admin" in (u.get("group_ids") or []))]
            if far:
                add("sec:admins", "note", f"Адміністратори Home Assistant із входом з інтернету: {', '.join(far[:6])}" + (f" (+{len(far) - 6})" if len(far) > 6 else ""),
                    "перевірте, що в кожного ввімкнено двофакторний вхід: Home Assistant показує це лише самому користувачеві, тож Mozok цього не бачить")
            add("sec:users", "ok", f"Користувачі Home Assistant: {len(people)}", f"адміністраторів із входом з інтернету: {len(far)}")
        try:
            tokens = home.ws({"type": "auth/refresh_tokens"})[0] or []
        except Exception:                # noqa: BLE001
            tokens = None
        if isinstance(tokens, list):
            long = [t for t in tokens if t.get("type") == "long_lived_access_token"]
            idle = []
            for t in long:
                if t.get("is_current"):
                    continue
                used, made = _stamp(t.get("last_used_at")), _stamp(t.get("created_at"))
                since = used if used is not None else made
                if since is not None and now - since >= TOKEN_IDLE_DAYS * 86400:
                    idle.append((_clip(t.get("client_name") or "без назви", 40), _days(now - since)))
            if idle:
                add("sec:tokens", "note", f"Довгі токени Home Assistant, якими не користувались понад {TOKEN_IDLE_DAYS} днів (у дужках — скільки): "
                    + ", ".join(f"«{n}» ({d})" for n, d in idle[:5]) + (f" (+{len(idle) - 5})" if len(idle) > 5 else ""),
                    f"користувач «{who}». Непотрібний токен краще видалити в профілі Home Assistant: він діє роками")
            else:
                add("sec:tokens", "ok", f"Довгі токени Home Assistant користувача «{who}»: {len(long)}", "усіма користувались останнім часом" if long else "")
            if isinstance(users, list) or not me.get("is_admin"):
                gaps.append("Токени інших користувачів Home Assistant Mozok не бачить: кожен бачить лише свої, у своєму профілі.")
        return out, gaps

    # ---- один прохід ----
    def tick(self) -> dict:
        now = self._now()
        rows = self._routers()
        found: list[dict] = []
        gaps: list[str] = []

        def add(id, state, title, detail=""):
            found.append({"id": id, "state": state, "title": title, "detail": detail})
        with self._lock:
            if self._devices(rows, now):
                self._save()
            for m, row in sorted(self._new.items(), key=lambda kv: -kv[1].get("at", 0)):
                where = " · ".join(x for x in (row.get("ip"), row.get("vendor"), "кабель" if row.get("wired") else row.get("network"),
                                              "приватна адреса" if random_mac(m) else "") if x)
                add("sec:new:" + m, "warn", f"Новий пристрій у мережі: {row.get('name') or m}", where)
            if rows and not self._new:
                add("sec:devices", "ok", "Нових пристроїв у мережі немає", f"знайомих: {len(self._known)}")
        if not rows:
            gaps.append("Роутер не під'єднано: нові пристрої в мережі й відкриті порти Mozok не бачить.")
        self._exposure(rows, add, gaps)
        if self._slow is None or now - self._slow[0] >= SLOW_EVERY:
            try:
                h, g = self._home(now)
            except Exception as e:       # noqa: BLE001 — одна невдала перевірка не має зупинити решту
                self.log.warning("безпека: перевірка Home Assistant: %r", e)
                h, g = [], ["Home Assistant не перевірено: збій перевірки."]
            self._slow = (now, h, g)
        found += self._slow[1]
        gaps += self._slow[2]
        problems = {f["id"]: f["title"] for f in found if f["state"] == "warn"}
        with self._lock:
            changed = set(problems) != set(self.confirmed)
            self.confirmed, self.findings, self.gaps, self._at = problems, found, gaps, now
        if changed:
            self.log.info("безпека: %s", "; ".join(problems.values()) or "зауважень немає")
            self.facade.run_engine_now("watchdog")
        return {"warn": len(problems), "notes": sum(1 for f in found if f["state"] == "note"), "gaps": len(gaps)}

    # ---- для інтерфейсу й агента ----
    def describe(self) -> dict:
        with self._lock:
            order = {"warn": 0, "note": 1, "ok": 2}
            rows = sorted(self.findings, key=lambda f: order.get(f["state"], 3))
            return {"findings": [{**f, **({"device": f["id"][8:]} if f["id"].startswith("sec:new:") else {})} for f in rows],
                    "gaps": [{"title": g} for g in self.gaps], "at": self._at, "new": len(self._new), "settle_days": SETTLE_DAYS}

    def know(self, device: str, actor: str) -> dict:
        """«Знаю цей пристрій» (або всі — device = "all"): знахідка зникає, пристрій стає знайомим."""
        with self._lock:
            which = list(self._new) if device == "all" else [device] if device in self._new else []
            if not which:
                raise SecurityError("Такого нового пристрою немає.")
            now, names = self._now(), []
            for m in which:
                names.append(self._new[m].get("name") or m)
                self._known[m] = now
                del self._new[m]
            self._save()
        self.facade.journal.add(actor, "security.known", True, "Безпека: пристрої позначено знайомими — " + ", ".join(f"«{n}»" for n in names[:8])
                                + (f" (+{len(names) - 8})" if len(names) > 8 else ""))
        self.request_run()
        self.tick()
        return self.describe()


def _covers(port, wanted) -> bool:
    """Чи зачіпає порт переадресації («8788», «8000-9000», «80,443») один із потрібних."""
    for part in str(port or "").replace(" ", "").split(","):
        lo, _, hi = part.partition("-")
        try:
            a, b = int(lo), int(hi or lo)
        except ValueError:
            continue
        if any(w is not None and a <= int(w) <= b for w in wanted):
            return True
    return False


def register(reg, sec: Security) -> None:
    from .checks import Check

    def run(_wd, _mem, _auth):
        return list(sec.confirmed.items())
    reg.register(Check("security", "Безпека дому", GROUP, ("sec:",), "Зауважень щодо безпеки немає", run,
                       "Нові пристрої в мережі, порти, відкриті в інтернет, сертифікат і вхід у Home Assistant, довгі токени. "
                       "Лише показує: нічого не блокує й не змінює."))
