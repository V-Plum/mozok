"""Перевірка відновлення копій (AH-262): раз на місяць дістати вибірку файлів із кожної копії й звірити з оригіналом.

Копія, з якої не вдається відновити, — не копія. Свіжість копій вартовий бачить і так; тут перевіряється інше: що з
останньої копії кожного запису справді дістаються файли і що вони ті самі.

Як саме:
  * з тек, що копіюються, береться випадкова вибірка невеликих файлів, які не мінялись відтоді, як зроблено копію
    (з тими самими виключеннями, що й у копії), — тож кожен із них у копії мусить бути;
  * restic відновлює їх у тимчасову теку тим самим шляхом, яким відновлює людина зі сторінки «Бекапи»; дзеркало й
    архів читаються на місці (архів — наскрізь, заодно це перевірка, що він цілий), файли звіряються на льоту;
  * звірка — розмір і SHA-256 з оригіналом. Файл, що встиг змінитись, не рахується ні в плюс, ні в мінус;
  * тимчасова тека — у системній теці тимчасових файлів; прибирається після перевірки, а покинута перерваним
    запуском — на початку наступного;
  * одна перевірка за раз на весь Mozok: кнопка працює в ядрі, завдання за розкладом — окремим процесом, тож замок спільний;
  * файл, якого сама копія не прочитала (його тримала інша програма), — не «немає в копії»: виконавець копії записав його назву;
  * сховище недоступне або копія саме робиться — це «без висновку», а не тривога: за свіжістю копій стежить
    інша перевірка, а тут про себе нагадає давність останнього справжнього висновку;
  * нічого не змінює ні в копії, ні в робочих теках.

Раз на рік — нагадування про повне відновлення на іншому комп'ютері: вибірка файлів не доводить, що з копії
підніметься вся система.
"""
from __future__ import annotations
import contextlib
import datetime
import gzip
import hashlib
import json
import os
import pathlib
import random
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zlib

from . import backup_records as br
from . import backup_run as run
from . import mount_point, paths, sole_writer
from .os_process import NO_WINDOW

FILE = paths.STATE / "restore_verify.json"
ACTION = "backups.verify"
ACTION_FULL = "backups.full_restore_done"
JOB = "backup_verify"
SAMPLE = 24                    # файлів з однієї копії
MAX_FILE = 8 * 2 ** 20         # більші не беремо: перевірка має бути легкою
SCAN_SEC = 300                 # скільки щонайдовше обходити теки в пошуку вибірки
EVERY_DAYS = 27                # завдання приходить щодня, а перевіряє, коли минуло стільки
AT = "13:30"                   # удень: уночі йдуть самі копії та обслуговування restic
SSH_SEC = 2 * 3600             # скільки щонайдовше читати архів з іншої машини
STALE_TMP = 6 * 3600           # тимчасова тека, старша за це, — покинута перерваним запуском
OFFLINE = "Сховище зараз недоступне: перевірку відкладено."
RUNNING = "Перевірка відновлення вже виконується."
BUSY = "Копія саме робиться: перевірку відкладено."
WARN_DAYS = 45
FULL_DAYS = 365
RETRY_SEC = 5                  # сховище не відкрилось: мережа чи диск могли саме прокидатись, тож питаємо ще раз
_GLOB = set("*?[]\\")


_BROKEN = (tarfile.TarError, zlib.error, EOFError, OSError, ValueError)


class VerifyError(Exception):
    """Перевірку не вдалося провести; текст — для людини."""


class _Offline(Exception):
    """Сховище зникло посеред перевірки: висновку немає."""


def _same(name: str) -> str:
    """Назва для порівняння: великі й малі літери однакові лише у Windows."""
    return name.lower() if os.name == "nt" else name


class Left:
    """Чого сама копія не прочитала: файл або ціла тека з переліку виконавця копії. Порівнюємо шляхи цілком, а не шматками."""

    def __init__(self, st: dict):
        self._paths = {br.norm(run.plain(x)) for x in st.get("skipped") or [] if isinstance(x, str) and x}
        self.more = bool(st.get("skipped_more"))            # перелік не вліз: чого в ньому бракує — невідомо

    def __contains__(self, full: str) -> bool:
        p = pathlib.PurePath(br.norm(full))
        return any(str(x) in self._paths for x in (p, *p.parents))


def sha(path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(run.long(path), "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                return h.hexdigest()
            h.update(block)


def named_day(name: str) -> float | None:
    """Початок дня з назви архіву (…-РРРРММДД.tar.gz)."""
    m = re.search(r"-(\d{8})\.tar\.gz$", name)
    try:
        return datetime.datetime.strptime(m[1], "%Y%m%d").timestamp() if m else None
    except (ValueError, OSError):
        return None


def newest(copies: list[dict], archives: bool) -> dict:
    """Найновіша копія. Архів — за датою в назві: час файла сховище могло переставити (відновили, переїхали), і тоді
    «найновішим» став би старий, а межа «файли, давніші за копію» — хибною."""
    if not archives:
        return max(copies, key=lambda c: c["time"])
    best = max(copies, key=lambda c: (named_day(c["id"]) or 0, c["time"]))
    day = named_day(best["id"])
    return best if day is None or day <= best["time"] < day + 2 * 86400 else dict(best, time=day)


def remove_tree(path) -> None:
    """Прибрати теку разом із файлами «лише для читання» (restic відновлює і цей атрибут)."""
    def retry(fn, p, _exc):
        try:
            os.chmod(p, 0o700)
            fn(p)
        except OSError:
            pass
    shutil.rmtree(run.long(path), onexc=retry)


def sample(sources: list[str], ex: br.Excludes, before: float, n: int = SAMPLE, rng: random.Random | None = None,
           limit_sec: float = SCAN_SEC, clock=time.monotonic) -> list[dict]:
    """Випадкові файли, які мусять бути в копії: не виключені, невеликі, не мінялись і не з'являлись щонайменше годину до копії.
    Рівномірна вибірка за один прохід; обхід обмежено часом — на величезній теці береться те, що встигли побачити."""
    rng = rng or random.Random()
    picked, seen, stop = [], 0, clock() + limit_sec
    for source in sources:
        for full, arc, is_dir in run.walk(source, ex):
            if clock() > stop:
                break
            if is_dir or _GLOB & set(arc):                 # знаки шаблонів у назві restic прочитав би як шаблон
                continue
            try:
                st = os.stat(run.long(full))
            except OSError:
                continue
            # Файл, покладений у теку після копії, часто має стару дату зміни (розпакували, скопіювали): дивимось і на
            # час появи. Перенесений у межах диска обидві дати зберігає — тому про «немає в копії» кажемо обережно.
            born = getattr(st, "st_birthtime", st.st_ctime)
            if not 0 < st.st_size <= MAX_FILE or max(st.st_mtime, born) > before - 3600:
                continue
            seen += 1
            row = {"full": full, "arc": arc, "source": source, "size": st.st_size, "mtime": st.st_mtime}
            if len(picked) < n:
                picked.append(row)
            else:
                i = rng.randrange(seen)
                if i < n:
                    picked[i] = row
    return picked


class Verify:
    def __init__(self, backups, log, path: pathlib.Path = FILE, now=time.time, rng: random.Random | None = None, tmp_root: str | None = None):
        self.backups, self.log, self.path, self._now, self._rng, self._tmp = backups, log, path, now, rng, tmp_root
        self._lock = threading.Lock()
        self._mine = False                                 # перевірка йде в цьому процесі
        self._name = "Mozok-verify-" + hashlib.sha256(str(path).lower().encode("utf-8")).hexdigest()[:16]
        if "since" not in self._read():                    # відлік для «ще ні разу не перевіряли» і для щорічного нагадування
            try:
                with self._file():
                    data = self._read(True)
                    if "since" not in data:
                        self._write(dict(data, since=self._now()))
            except OSError as e:
                log.warning("перевірка відновлення: стан не записано: %r", e)

    # ---- замки: перевірку веде й ядро, і завдання за розкладом ----
    def _take(self, name: str, tries: int = 10):
        for i in range(tries):                             # на мить замок бере й той, хто лише дивиться, чи йде перевірка
            lock = sole_writer.take(self._name + name, self.path.parent)
            if lock is not None:
                return lock
            time.sleep(0.05)
        return None

    @property
    def running(self) -> bool:
        if self._mine:
            return True
        lock = sole_writer.take(self._name, self.path.parent)
        if lock is None:
            return True
        sole_writer.release(lock)
        return False

    @contextlib.contextmanager
    def _file(self):
        """Прочитати, змінити й записати стан так, щоб інший процес не вклинився. Не дочекались — пишемо й так: підсумок важливіший."""
        with self._lock:
            lock = self._take("-file", 100)
            try:
                yield
            finally:
                sole_writer.release(lock)

    # ---- стан ----
    def _read(self, to_write: bool = False) -> dict:
        """to_write — прочитане зараз допишуть: зайнятий файл тоді не «порожній», а помилка, інакше ми стерли б чужі підсумки."""
        for attempt in range(8):
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (FileNotFoundError, ValueError):
                return {}
            except OSError:
                if attempt == 7 and to_write:
                    raise
                time.sleep(0.05)
        return {}

    def _write(self, data: dict) -> None:
        """Цілком або ніяк, із повторами: той самий файл читає ядро, а пише ще й завдання за розкладом."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(f".{os.getpid()}.tmp")
        for attempt in range(8):
            try:
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                tmp.replace(self.path)
                return
            except OSError:
                if attempt == 7:
                    raise
                time.sleep(0.05)

    def _targets(self) -> list[dict]:
        return [t for t in self.backups.targets if t.get("rec")]

    def state(self) -> dict:
        """Для сторінки: підсумок по кожній копії і чи час нагадати про повне відновлення.
        Давність рахується від останнього справжнього висновку (вдало чи ні): «без висновку» відліку не скидає."""
        data, now = self._read(), self._now()
        rows = data.get("rows") if isinstance(data.get("rows"), dict) else {}
        since = data.get("since") if isinstance(data.get("since"), (int, float)) else now
        full = data.get("full") if isinstance(data.get("full"), (int, float)) else None
        out = {}
        for t in self._targets():
            r = rows.get(t["id"]) if isinstance(rows.get(t["id"]), dict) else None
            born = run.read_state(t["id"]).get("since")                 # запис, доданий пізніше, не «давно не перевірявся»
            base = max(since, born) if isinstance(born, (int, float)) else since
            if r and isinstance(r.get("verdict_at"), (int, float)):
                base = max(base, r["verdict_at"])
            out[t["id"]] = {"last": r, "days": int((now - base) // 86400), "stale": now - base > WARN_DAYS * 86400,
                            "bad": bool(r) and r.get("ok") is False}
        return {"targets": out, "running": self.running, "warn_days": WARN_DAYS,
                "full": {"at": full, "due": bool(out) and now - (full or since) > FULL_DAYS * 86400}}

    def problems(self) -> list[tuple[str, str]]:
        """Для вартового: перевірка не вдалась, давно не проводилась, час повного відновлення."""
        st, out = self.state(), []
        titles = {t["id"]: t["title"] for t in self._targets()}
        for tid, x in st["targets"].items():
            if x["bad"]:
                out.append((f"backup:{tid}:verify", f"Копія «{titles[tid]}»: перевірка відновлення не вдалась. {x['last'].get('result') or ''}".strip()))
            elif x["stale"]:
                out.append((f"backup:{tid}:verify", f"Копія «{titles[tid]}»: відновлення не перевірялось {x['days']} дн."))
        if st["full"]["due"] and titles:
            out.append(("backup:full-restore", "Раз на рік варто відновити все з копії на іншому комп'ютері: вибірка файлів цього не доводить. "
                                               "Зробивши, позначте це на сторінці «Бекапи»."))
        return out

    def due(self) -> list[str]:
        """Копії, яким час перевірити відновлення (для завдання за розкладом)."""
        st = self.state()["targets"]
        # Без висновку (копії ще не було, усе змінилось під час звірки) — спробувати знову наступного разу.
        return [tid for tid, x in st.items() if x["last"] is None or x["last"].get("ok") is None or x["days"] >= EVERY_DAYS or x["bad"]]

    def mark_full(self, by: str) -> dict:
        with self._file():
            data = self._read(True)
            data["full"] = self._now()
            self._write(data)
        return self.state()

    # ---- запуск ----
    def start(self, by: str = "ui", tids: list[str] | None = None) -> dict:
        if not self._targets():
            raise VerifyError("Копій, які веде Mozok, ще немає: перевіряти нічого.")
        lock = self._begin()
        try:
            threading.Thread(target=self._guarded, args=(by, tids, lock), daemon=True, name="backup-verify").start()
        except RuntimeError:                                # потоку не дали: замок не має лишитись назавжди
            self._end(lock)
            raise VerifyError("Перевірку не вдалося запустити. Спробуйте ще раз.") from None
        return self.state()

    def _begin(self):
        with self._lock:
            lock = None if self._mine else self._take("")
            if lock is None:
                raise VerifyError(RUNNING)
            self._mine = True
            return lock

    def _end(self, lock) -> None:
        try:
            sole_writer.release(lock)
        finally:
            self._mine = False

    def scheduled(self, by: str = "розклад") -> dict | None:
        """Для завдання за розкладом: перевірити, кому час. None — перевірка вже йде (її запустили з вікна)."""
        try:
            lock = self._begin()
        except VerifyError:
            return None
        try:
            return self.run(by, todo) if (todo := self.due()) else {}
        finally:
            self._end(lock)

    def _guarded(self, by: str, tids, lock) -> None:
        try:
            self.run(by, tids)
        except Exception:                                   # noqa: BLE001
            self.log.exception("перевірка відновлення впала")
        finally:
            self._end(lock)

    def _sweep(self) -> None:
        """Тимчасові теки, покинуті перерваним запуском (завдання зупинили, комп'ютер вимкнули)."""
        root = pathlib.Path(self._tmp or tempfile.gettempdir())
        try:
            old = [p for p in root.glob("mozok-verify-*") if p.is_dir() and time.time() - p.stat().st_mtime > STALE_TMP]
        except OSError:
            return
        for p in old:
            try:
                remove_tree(p)
            except OSError as e:
                self.log.warning("перевірка відновлення: стару тимчасову теку %s не прибрано: %r", p.name, e)

    def run(self, by: str = "розклад", tids: list[str] | None = None) -> dict:
        """Перевірити копії одну за одною в цьому потоці. Повертає {id: підсумок}."""
        from .backups import BackupError, RepoError
        self._sweep()
        out = {}
        for t in self._targets():
            if tids is not None and t["id"] not in tids:
                continue
            started, prev, before = self._now(), {}, run.read_state(t["id"]).get("last_start")
            try:
                row = self._one(t)
            except VerifyError as e:
                row = {"ok": False, "result": str(e)}
            except _Offline:
                row = {"ok": None, "result": OFFLINE}
            except RepoError as e:                           # сховище на місці, а restic його не відкриває: з такої копії не відновити
                row = {"ok": False if self._there(t) else None, "result": str(e) if self._there(t) else OFFLINE}
            except BackupError as e:                         # перелік копій не дістався: чому саме — словами причини
                self.log.info("перевірка відновлення %s: %s", t["id"], e)
                row = {"ok": None, "result": f"{str(e).rstrip('. ')}. Перевірку відкладено." if self._there(t) else OFFLINE}
            except subprocess.TimeoutExpired:
                row = {"ok": False, "result": "Копія не відповіла вчасно: перевірку зупинено."}
            except Exception as e:                           # noqa: BLE001 — підсумок має дійти до людини
                self.log.exception("перевірка відновлення %s", t["id"])
                row = {"ok": False, "result": f"Перевірку не вдалося провести: {type(e).__name__}"}
            if row["ok"] is False and run.read_state(t["id"]).get("last_start") != before:
                row = {"ok": None, "result": BUSY}           # поки звіряли, почалась нова копія: дзеркало вже інше, старий архів могли прибрати
            row = {"checked": 0, "matched": 0, "changed": 0, "missing": 0, "differ": 0, "skipped": 0, "copy": None, **row,
                   "at": self._now(), "took": round(self._now() - started, 1), "by": by}
            try:
                with self._file():
                    data = self._read(True)
                    rows = data.get("rows") if isinstance(data.get("rows"), dict) else {}
                    prev = rows.get(t["id"]) if isinstance(rows.get(t["id"]), dict) else {}
                    # Час останнього справжнього висновку: «без висновку» його не оновлює, тож не ховає копію назавжди.
                    row["verdict_at"] = row["at"] if row["ok"] is not None else prev.get("verdict_at")
                    rows[t["id"]] = row
                    data["rows"] = {k: v for k, v in rows.items() if k in {x["id"] for x in self._targets()}}
                    self._write(data)
            except OSError as e:
                self.log.warning("перевірка відновлення %s: підсумок не записано: %r", t["id"], e)
            out[t["id"]] = row
            journal = getattr(self.backups.facade, "journal", None)
            same = row["ok"] is None and prev.get("ok") is None and prev.get("result") == row["result"]
            if journal is not None and not same:             # «без висновку» день у день — один рядок, а не щоденний
                try:
                    journal.add(by, ACTION, row["ok"], f"Перевірка відновлення копії «{t['title']}»: {row['result']}")
                except Exception as e:                       # noqa: BLE001
                    self.log.warning("перевірка відновлення %s: запис у журнал не вдався: %r", t["id"], e)
            self.log.info("перевірка відновлення %s: %s", t["id"], row["result"])
        return out

    # ---- одна копія ----
    @staticmethod
    def _there(t: dict) -> bool:
        """Чи тека сховища зараз на місці (архів через SSH — невідомо, тож так). Тека є, а всередині не те — це вже збій копії."""
        a = t.get("archives") or {}
        at = t["restic"]["repo"] if "restic" in t else t["mirror"] if "mirror" in t else None if a.get("host") else a.get("dir")
        if at is None:
            return True
        return os.path.isdir(run.long(at)) and not mount_point.lost(at, run.read_state(t["id"]).get("mount"))

    def _copies(self, t: dict) -> list[dict]:
        """Копії, які є просто зараз, а не ті, що пам'ятає сторінка: старий знімок чи архів міг уже зникнути."""
        from .backups import RepoError
        try:
            return self.backups.copies(t["id"], refresh=True)
        except RepoError:
            if not self._there(t):
                raise _Offline() from None
            time.sleep(RETRY_SEC)
            return self.backups.copies(t["id"], refresh=True)

    def _one(self, t: dict) -> dict:
        rec = t["rec"]
        st = run.read_state(t["id"])
        if isinstance(st.get("last_start"), (int, float)) and st["last_start"] > (st.get("last_end") or 0) \
                and self._now() - st["last_start"] < 12 * 3600:
            return {"ok": None, "result": BUSY}              # копія пишеться: дзеркало наполовину нове, restic зайнятий
        if (st.get("sources_at") or 0) > (st.get("last_ok") or 0):
            return {"ok": None, "result": "Перелік тек змінено після останньої копії: перевірку відкладено до наступної."}
        copies = [c for c in self._copies(t) if isinstance(c.get("time"), (int, float))]
        if not copies and not st.get("last_ok"):
            return {"ok": None, "result": "Копії ще немає: перевіряти нічого."}
        if not self._there(t):
            return {"ok": None, "result": OFFLINE}
        if not copies:
            raise VerifyError("Копії робились, а у сховищі їх немає.")
        copy = newest(copies, "archives" in t)
        # Файл, що змінився, поки копія робилась, міг потрапити в неї ще старим: межа — початок копіювання.
        began = st.get("last_start") if isinstance(st.get("last_start"), (int, float)) else copy["time"]
        sources = list(rec["sources"])
        if "restic" in t and copy.get("paths"):              # теку могли додати до копії вже після цього знімка
            inside = {br.norm(x) for x in copy["paths"] if isinstance(x, str)}
            sources = [s for s in sources if br.norm(s) in inside]
        picks = sample(sources, br.Excludes(self.backups.shared, rec["exclude"]), min(copy["time"], began), rng=self._rng)
        if not picks:
            return {"ok": None, "copy": copy["id"], "result": "У теках немає файлів, які не мінялись від останньої копії: звіряти нічого."}
        if "archives" in t:
            got = self._read_archive(t, copy["id"], picks)
        elif "mirror" in t:
            got = self._read_mirror(t, picks)
        else:
            tmp = pathlib.Path(tempfile.mkdtemp(prefix="mozok-verify-", dir=self._tmp))
            try:
                self._pull_restic(t, copy, picks, tmp)
                got = {}
                for p in picks:
                    f = tmp.joinpath(*p["arc"].split("/"))
                    if os.path.isfile(run.long(f)):
                        got[p["arc"]] = (os.path.getsize(run.long(f)), sha(f))
            finally:
                try:
                    remove_tree(tmp)
                except OSError as e:
                    self.log.warning("перевірка відновлення: тимчасову теку %s не прибрано: %r", tmp.name, e)
        n = {"matched": 0, "changed": 0, "missing": 0, "differ": 0, "skipped": 0}
        names, left = [], Left(st)
        for p in picks:
            try:
                now = os.stat(run.long(p["full"]))
                same = (now.st_size, now.st_mtime) == (p["size"], p["mtime"])
                want = (now.st_size, sha(p["full"])) if same else None
            except OSError:
                want = None
            if want is None:
                n["changed"] += 1                           # оригінал змінився чи зник, поки йшла перевірка
            elif p["arc"] not in got and p["full"] in left:
                n["skipped"] += 1                           # копія робилась, коли файл тримала інша програма: вона про це сказала
            elif p["arc"] not in got:
                n["missing"] += 1
                names.append(p["arc"])
            elif got[p["arc"]] != want:
                n["differ"] += 1
                names.append(p["arc"])
            else:
                n["matched"] += 1
        if n["missing"] and not n["differ"] and left.more:
            return {"ok": None, "checked": len(picks), **n, "copy": copy["id"],
                    "result": "Копія не прочитала забагато файлів: чи бракує в ній ще чогось, сказати не можна."}
        bad = n["missing"] + n["differ"]
        if bad:
            text = (f"Із {len(picks)} файлів у копії немає {n['missing']}, відрізняються {n['differ']}. Наприклад: " + "; ".join(names[:3]))[:400]
            if not n["differ"]:
                text += " Якщо ці файли щойно перенесли в теку, наступна копія це виправить."
        elif not n["matched"] and n["skipped"]:
            text = "Файли вибірки не потрапили в копію, бо їх тримала інша програма: звірити не вдалося. Запустіть ще раз."
        elif not n["matched"]:
            text = "Усі файли вибірки змінились, поки йшла перевірка: звірити не вдалося. Запустіть ще раз."
        else:
            text = f"Відновлено й звірено файлів: {n['matched']} із {len(picks)}." + (f" Змінились під час перевірки: {n['changed']}." if n["changed"] else "") \
                + (f" Не потрапили в копію, бо їх тримала інша програма: {n['skipped']}." if n["skipped"] else "")
        return {"ok": False if bad else True if n["matched"] else None, "checked": len(picks), **n, "copy": copy["id"], "result": text}

    def _read_mirror(self, t: dict, picks: list[dict]) -> dict:
        """Дзеркало — звичайні файли: читаємо їх на місці цілком (розмір і SHA-256), нічого нікуди не копіюючи."""
        got = {}
        for p in picks:
            f = t["mirror"].joinpath(*p["arc"].split("/"))
            try:
                if os.path.isfile(run.long(f)):
                    got[p["arc"]] = (os.path.getsize(run.long(f)), sha(f))
            except OSError as e:
                if not os.path.isdir(run.long(t["mirror"])):          # сховище зникло посеред читання
                    raise _Offline() from None
                raise VerifyError(f"Файл у дзеркалі не читається: {p['arc']} ({type(e).__name__})") from None
        if not got and not os.path.isdir(run.long(t["mirror"])):
            raise _Offline()
        return got

    def _pull_restic(self, t: dict, snap: dict, picks: list[dict], tmp: pathlib.Path) -> None:
        # Шлях беремо таким, як він записаний у знімку: restic розрізняє регістр, а «c:\\дім» і «C:\\Дім» для Windows одне.
        known = {br.norm(x): x for x in snap.get("paths") or [] if isinstance(x, str)}
        include = "--iinclude" if os.name == "nt" else "--include"
        for source in dict.fromkeys(p["source"] for p in picks):
            s = pathlib.PurePath(known.get(br.norm(source), source))
            inner = "/" + "/".join(x for x in (s.drive.strip("\\:").replace("\\", "/"), *s.parts[1:]) if x)
            args = ["restore", f"{snap['id']}:{inner}", "--target", str(tmp / pathlib.PurePath(source).name), "--no-lock"]
            for p in picks:
                if p["source"] == source:
                    args += [include, "/" + p["arc"].split("/", 1)[1]]
            code, out, err = self.backups._run(t["restic"], args, 3600)
            if code != 0:
                if not self._there(t):
                    raise _Offline()
                raise VerifyError("restic не відновив вибірку: " + ((err or out or "").strip().splitlines() or [f"код {code}"])[-1][:300])

    def _read_archive(self, t: dict, name: str, picks: list[dict]) -> dict:
        """Прочитати архів наскрізь: розмір і SHA-256 потрібних файлів. Заодно це перевірка, що архів цілий:
        gzip дочитується до кінця разом із контрольною сумою, тож видно й пошкодження у файлах, яких немає у вибірці."""
        a, got = t["archives"], {}
        want = {_same(p["arc"]): p["arc"] for p in picks}
        if not a.get("host"):
            path = pathlib.Path(a["dir"]) / name
            try:
                with open(run.long(path), "rb") as raw:
                    self._unpack(raw, want, got)
            except _BROKEN as e:
                if not self._there(t):
                    raise _Offline() from None
                raise VerifyError(f"Архів {name} пошкоджений або не читається: {getattr(e, 'strerror', None) or e}"[:300]) from None
            return got
        late = threading.Event()
        with tempfile.TemporaryFile() as said:               # не канал: балакучий ssh не має зупинитись на повному
            try:
                proc = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
                                         "-o", "ServerAliveCountMax=4", a["host"], "cat " + shlex.quote(f"{a['dir']}/{name}")],
                                        stdout=subprocess.PIPE, stderr=said, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
            except OSError as e:
                from .backups import BackupError
                raise BackupError(f"Не вдалося запустити ssh: {e.strerror or e}") from None
            killer = threading.Timer(SSH_SEC, lambda: (late.set(), proc.kill()))      # зв'язок завис — не чекати вічно
            killer.daemon = True
            killer.start()
            broken = None
            try:
                with proc.stdout as raw:
                    try:
                        self._unpack(raw, want, got)
                    except _BROKEN as e:
                        broken = e
                        while raw.read(1 << 20):             # дочитуємо: інакше обірваний нами ssh не скаже, чи був винен зв'язок
                            pass
                code = proc.wait(60)
            finally:
                killer.cancel()
                if proc.poll() is None:
                    proc.kill()
            if late.is_set():
                raise subprocess.TimeoutExpired("ssh", SSH_SEC)
            if code == 255 and broken is not None:           # ssh не з'єднався чи втратив зв'язок — це «недоступне», а не «зіпсований архів»
                raise _Offline()
            if code != 0:
                said.seek(0)
                err = said.read(20_000).decode("utf-8", "replace").strip().splitlines()
                raise VerifyError("Архів не прочитався через SSH: " + (err[-1][:200] if err else f"код {code}"))
            if broken is not None:
                raise VerifyError(f"Архів {name} пошкоджений або не читається: {getattr(broken, 'strerror', None) or broken}"[:300])
        return got

    @staticmethod
    def _unpack(raw, want: dict, got: dict) -> None:
        with gzip.GzipFile(fileobj=raw) as gz, tarfile.open(fileobj=gz, mode="r|", stream=True) as tar:      # stream: перелік файлів архіву в пам'яті не збирається
            for m in tar:
                arc = want.get(_same(m.name))
                if arc is None or not m.isreg():
                    continue
                h, size, f = hashlib.sha256(), 0, tar.extractfile(m)
                while True:
                    block = f.read(1 << 20)
                    if not block:
                        break
                    h.update(block)
                    size += len(block)
                got[arc] = (size, h.hexdigest())
            while gz.read(1 << 20):                          # хвіст: сума й довжина звіряються лише на самому кінці
                pass


def sync_job(facade, verify: Verify) -> None:
    """Завдання за розкладом є, доки є копії, які веде Mozok. Щоденне: невдала перевірка повторюється наступного дня."""
    jobs = getattr(facade, "jobs", None)
    if hasattr(jobs, "replace_defs"):
        rows = [{"id": JOB, "title": "Перевірка відновлення копій", "kind": "native", "category": "schedule", "risk": "safe",
                 "command": ["pythonw", "-m", "aihome_cc.backup_verify"], "cwd": str(paths.CODE), "daily": AT,
                 "timeout_sec": 3 * 3600, "catch_up": True}] if verify._targets() else []
        jobs.replace_defs("backup-verify", rows)


def register(facade, verify: Verify) -> None:
    """Дії для сторінки й завдання за розкладом. Перевірка нічого не змінює, тому підтвердження не потребує."""
    from .actions import Action, ActionError

    def go(params):
        try:
            tid = (params or {}).get("target")
            verify.start("ui", [str(tid)] if tid else None)
        except VerifyError as e:
            raise ActionError(str(e)) from None
        return "Перевірку відновлення запущено: підсумок з'явиться в картках копій."

    def full(_params):
        verify.mark_full("ui")
        return "Записано. Наступне нагадування — за рік."
    actions = getattr(facade, "actions", None)
    if actions is not None:
        actions.register(Action(ACTION, "Перевірити відновлення копій", "safe",
                                "Прочитає з кожної копії кілька файлів і звірить з оригіналами. Нічого не змінює.", go, params={"target": "string?"}))
        # confirm: це твердження людини про зроблене власноруч — агент сам його не ставить.
        actions.register(Action(ACTION_FULL, "Повне відновлення перевірено", "confirm",
                                "Запише, що ви відновили все з копії на іншому комп'ютері. Нагадування повернеться за рік.", full, params={}))
    sync_job(facade, verify)


if __name__ == "__main__":   # завдання за розкладом: щодня дивиться, кому час, і перевіряє лише їх
    import logging
    import types
    from .actions import Journal
    from .backups import Backups
    from .config import Config
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    lg = logging.getLogger("backup-verify")
    v = Verify(Backups(types.SimpleNamespace(journal=Journal(), config=Config(paths.CONFIG)), lg), lg)
    res = v.scheduled()
    if not res:
        print("перевірка вже йде: її запустили з вікна" if res is None else f"ще не час: усі копії перевірено менш ніж {EVERY_DAYS} дн. тому")
        sys.exit(0)
    sys.exit(0 if all(r["ok"] is not False for r in res.values()) else 1)
