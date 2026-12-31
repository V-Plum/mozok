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
from . import paths, sole_writer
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
_GLOB = set("*?[]\\")


class VerifyError(Exception):
    """Перевірку не вдалося провести; текст — для людини."""


class _Offline(Exception):
    """Сховище зникло посеред перевірки: висновку немає."""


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
        data = self._read()
        if "since" not in data:                            # відлік для «ще ні разу не перевіряли» і для щорічного нагадування
            data["since"] = self._now()
            try:
                self._write(data)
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
    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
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
            data = self._read()
            data["full"] = self._now()
            self._write(data)
        return self.state()

    # ---- запуск ----
    def start(self, by: str = "ui", tids: list[str] | None = None) -> dict:
        if not self._targets():
            raise VerifyError("Копій, які веде Mozok, ще немає: перевіряти нічого.")
        lock = self._begin()
        threading.Thread(target=self._guarded, args=(by, tids, lock), daemon=True, name="backup-verify").start()
        return self.state()

    def _begin(self):
        with self._lock:
            lock = None if self._mine else self._take("")
            if lock is None:
                raise VerifyError(RUNNING)
            self._mine = True
            return lock

    def _end(self, lock) -> None:
        sole_writer.release(lock)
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
            started, prev = self._now(), {}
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
                row = {"ok": None, "result": f"{e} Перевірку відкладено." if self._there(t) else OFFLINE}
            except subprocess.TimeoutExpired:
                row = {"ok": False, "result": "Копія не відповіла вчасно: перевірку зупинено."}
            except Exception as e:                           # noqa: BLE001 — підсумок має дійти до людини
                self.log.exception("перевірка відновлення %s", t["id"])
                row = {"ok": False, "result": f"Перевірку не вдалося провести: {type(e).__name__}"}
            row = {"checked": 0, "matched": 0, "changed": 0, "missing": 0, "differ": 0, "copy": None, **row,
                   "at": self._now(), "took": round(self._now() - started, 1), "by": by}
            try:
                with self._file():
                    data = self._read()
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
        """Чи тека сховища зараз на місці (архів через SSH — невідомо, тож так)."""
        if "restic" in t:
            return os.path.isfile(run.long(pathlib.Path(t["restic"]["repo"]) / "config"))
        a = t.get("archives") or {}
        return bool(a.get("host")) or "dir" not in a or os.path.isdir(run.long(a["dir"]))

    def _one(self, t: dict) -> dict:
        rec = t["rec"]
        st = run.read_state(t["id"])
        if isinstance(st.get("last_start"), (int, float)) and st["last_start"] > (st.get("last_end") or 0) \
                and self._now() - st["last_start"] < 12 * 3600:
            return {"ok": None, "result": BUSY}              # копія пишеться: дзеркало наполовину нове, restic зайнятий
        copies = [c for c in self.backups.copies(t["id"]) if isinstance(c.get("time"), (int, float))]
        if not copies:
            return {"ok": None, "result": "Копії ще немає: перевіряти нічого."}
        if "mirror" in t and not os.path.isdir(run.long(t["mirror"])):
            return {"ok": None, "result": OFFLINE}
        copy = newest(copies, "archives" in t)
        # Файл, що змінився, поки копія робилась, міг потрапити в неї ще старим: межа — початок копіювання.
        began = st.get("last_start") if isinstance(st.get("last_start"), (int, float)) else copy["time"]
        picks = sample(list(rec["sources"]), br.Excludes(self.backups.shared, rec["exclude"]), min(copy["time"], began), rng=self._rng)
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
        n = {"matched": 0, "changed": 0, "missing": 0, "differ": 0}
        names, skipped = [], "\n".join(x for x in st.get("skipped") or [] if isinstance(x, str)).lower()
        for p in picks:
            try:
                now = os.stat(run.long(p["full"]))
                same = (now.st_size, now.st_mtime) == (p["size"], p["mtime"])
                want = (now.st_size, sha(p["full"])) if same else None
            except OSError:
                want = None
            if want is None:
                n["changed"] += 1                           # оригінал змінився чи зник, поки йшла перевірка
            elif p["arc"] not in got and p["full"].lower() in skipped:
                n["changed"] += 1                           # копія робилась, коли файл тримала інша програма: вона про це сказала
            elif p["arc"] not in got:
                n["missing"] += 1
                names.append(p["arc"])
            elif got[p["arc"]] != want:
                n["differ"] += 1
                names.append(p["arc"])
            else:
                n["matched"] += 1
        bad = n["missing"] + n["differ"]
        if bad:
            text = (f"Із {len(picks)} файлів у копії немає {n['missing']}, відрізняються {n['differ']}. Наприклад: " + "; ".join(names[:3]))[:400]
            if not n["differ"]:
                text += " Якщо ці файли щойно перенесли в теку, наступна копія це виправить."
        elif not n["matched"]:
            text = "Усі файли вибірки змінились, поки йшла перевірка: звірити не вдалося. Запустіть ще раз."
        else:
            text = f"Відновлено й звірено файлів: {n['matched']} із {len(picks)}." + (f" Змінились під час перевірки: {n['changed']}." if n["changed"] else "")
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
                raise VerifyError("restic не відновив вибірку: " + ((err or out or "").strip().splitlines() or [f"код {code}"])[-1][:300])

    def _read_archive(self, t: dict, name: str, picks: list[dict]) -> dict:
        """Прочитати архів наскрізь: розмір і SHA-256 потрібних файлів. Заодно це перевірка, що архів цілий:
        gzip дочитується до кінця разом із контрольною сумою, тож видно й пошкодження у файлах, яких немає у вибірці."""
        a = t["archives"]
        want = {p["arc"].lower(): p["arc"] for p in picks}
        got, proc, killer, raw = {}, None, None, None
        try:
            if a.get("host"):
                proc = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
                                         "-o", "ServerAliveCountMax=4", a["host"], "cat " + shlex.quote(f"{a['dir']}/{name}")],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
                killer = threading.Timer(SSH_SEC, proc.kill)      # зв'язок завис — не чекати вічно
                killer.daemon = True
                killer.start()
                raw = proc.stdout
            else:
                if not os.path.isfile(run.long(pathlib.Path(a["dir"]) / name)):
                    raise _Offline()                        # теки з архівами зараз немає: це не «архів зіпсований»
                raw = open(run.long(pathlib.Path(a["dir"]) / name), "rb")
            with raw, gzip.GzipFile(fileobj=raw) as gz, tarfile.open(fileobj=gz, mode="r|") as tar:
                for m in tar:
                    arc = want.get(m.name.lower())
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
                while gz.read(1 << 20):                      # хвіст: сума й довжина звіряються лише на самому кінці
                    pass
            if proc is not None and proc.wait(60) != 0:
                err = (proc.stderr.read() or b"").decode("utf-8", "replace").strip().splitlines()
                raise VerifyError("Архів не прочитався через SSH: " + (err[-1][:200] if err else f"код {proc.returncode}"))
        except (tarfile.TarError, zlib.error, EOFError, OSError) as e:
            if proc is not None:                             # ssh не з'єднався (255) — це «недоступне», а не «зіпсований архів»
                try:
                    code = proc.wait(15)
                except subprocess.TimeoutExpired:
                    code = None
                if code == 255:
                    raise _Offline() from None
            raise VerifyError(f"Архів {name} пошкоджений або не читається: {getattr(e, 'strerror', None) or e}"[:300]) from None
        finally:
            if killer is not None:
                killer.cancel()
            if proc is not None and proc.poll() is None:
                proc.kill()
        return got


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
                                "Прочитає з кожної копії кілька файлів і звірить з оригіналами. Нічого не змінює.", go))
        # confirm: це твердження людини про зроблене власноруч — агент сам його не ставить.
        actions.register(Action(ACTION_FULL, "Повне відновлення перевірено", "confirm",
                                "Запише, що ви відновили все з копії на іншому комп'ютері. Нагадування повернеться за рік.", full))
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
