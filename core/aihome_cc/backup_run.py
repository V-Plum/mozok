"""Виконавець копії (AH-179): `python -m aihome_cc.backup_run <id> [--plan]`. Запускає ядро за розкладом.

Один код для трьох типів: archive (tar.gz у теку або через SSH), mirror (robocopy /MIR), restic (історія версій).
--plan нічого не пише: лише рахує, що поїхало б.

Журнал — logs/backups/<id>.log (і, якщо сховище поруч, backup.log на ньому), підсумок — state/backups/<id>.json:
його читають сторінка «Бекапи» й вартовий. alert=True — копію зупинено не через недоступне сховище: сказати відразу.
"""
from __future__ import annotations
import datetime
import json
import logging
import os
import pathlib
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

from . import backup_records as br, mirror_copy, mount_point
from . import paths
from .config import Config
from .os_process import NO_WINDOW

GB = 2 ** 30
MARK = "=== старт"
OK = "копію зроблено"
LOG_DIR = paths.LOGS / "backups"
STATE_DIR = paths.STATE / "backups"
LOG_KEEP = 256 * 1024


class Stop(Exception):
    """Копію не зроблено. alert=False — сховище недоступне: за тривалою відсутністю стежить свіжість."""

    def __init__(self, text: str, alert: bool = True):
        super().__init__(text)
        self.alert = alert


def log_path(rid: str) -> pathlib.Path:
    return LOG_DIR / f"{rid}.log"


def read_state(rid: str) -> dict:
    try:
        return json.loads((STATE_DIR / f"{rid}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(rid: str, **kw) -> dict:
    st = {**read_state(rid), **kw}
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    p = STATE_DIR / f"{rid}.json"
    for attempt in range(8):                 # Windows не дає замінити файл, поки його саме читають
        try:
            tmp = p.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
            break
        except OSError:
            if attempt == 7:
                raise
            time.sleep(0.05)
    return st


def restic_exe() -> str:
    base = pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    found = sorted(base.glob("restic.restic_*/restic*.exe"), key=lambda p: p.stat().st_mtime)
    exe = str(found[-1]) if found else shutil.which("restic")
    if not exe:
        raise Stop("програму restic не знайдено (winget install restic.restic)")
    return exe


def long(p) -> str:
    """Шлях довший за 260 символів: лише з префіксом \\\\?\\."""
    p = os.path.abspath(str(p))
    if os.name != "nt":
        return p
    return p if p.startswith("\\\\?\\") else "\\\\?\\UNC\\" + p[2:] if p.startswith("\\\\") else "\\\\?\\" + p


def plain(p: str) -> str:
    """Той самий шлях без префікса довгих шляхів."""
    return "\\\\" + p[8:] if p.startswith("\\\\?\\UNC\\") else p[4:] if p.startswith("\\\\?\\") else p


def restic_unread(stderr: str | None) -> list[str]:
    """Файли й теки, яких restic не прочитав: із --json помилки йдуть рядками JSON, шлях — у полі item."""
    out = []
    for row in (stderr or "").splitlines():
        try:
            m = json.loads(row)
        except ValueError:
            continue
        if isinstance(m, dict) and m.get("message_type") == "error" and isinstance(m.get("item"), str) and m["item"]:
            out.append(plain(m["item"]))
    return list(dict.fromkeys(out))


def walk(source: str, ex: br.Excludes):
    """(повний шлях, шлях у копії, чи тека) — усе, що йде в архів. Кеші з CACHEDIR.TAG і точки з'єднання — ні."""
    top = os.path.basename(source)
    stack = [(source, top)]
    while stack:
        path, arc = stack.pop()
        if os.path.isfile(long(os.path.join(path, "CACHEDIR.TAG"))):
            continue
        yield path, arc, True
        try:
            entries = sorted(os.scandir(long(path)), key=lambda e: e.name)
        except OSError:
            continue
        dirs = []
        for e in entries:
            full = os.path.join(path, e.name)
            if ex.hit(full, e.name) or e.is_junction() or e.is_symlink():
                continue
            if e.is_dir(follow_symlinks=False):
                dirs.append((full, f"{arc}/{e.name}"))
            elif os.name == "nt" or e.is_file(follow_symlinks=False):      # у Linux бувають канали й сокети: читання каналу чекало б вічно
                yield full, f"{arc}/{e.name}", False
        stack.extend(reversed(dirs))


class _Exact:
    """Файл міг змінитись, поки його читали: віддати рівно стільки байт, скільки обіцяно в заголовку архіву."""

    def __init__(self, f, size: int):
        self.f, self.left, self.short = f, size, False

    def read(self, n: int = -1) -> bytes:
        n = self.left if n < 0 else min(n, self.left)
        data = self.f.read(n)
        if len(data) < n:
            self.short = True
            data += b"\0" * (n - len(data))
        self.left -= n
        return data


MAX_SKIPPED = 20_000      # рядків у стані копії


class Runner:
    def __init__(self, rec: dict, shared: list[str], plan: bool = False, run=subprocess.run, log=print):
        self.rec, self.plan, self._sub, self._print = rec, plan, run, log
        self.ex = br.Excludes(shared, rec["exclude"])
        self.max = rec["max_gb"] * GB
        self.root = None if rec["dest"]["kind"] == "ssh" else pathlib.Path(rec["dest"]["path"])
        self.remote_log = False
        self.report: dict = {}
        self.skipped: list[str] | None = None      # чого зроблена копія не прочитала (повні шляхи); None — копії цього разу не вийшло

    # ---- журнал ----
    def log(self, text: str) -> None:
        line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {text}"
        self._print(line)
        if self.plan:
            return
        targets = [log_path(self.rec["id"])] + ([self.root / "backup.log"] if self.remote_log else [])
        for p in targets:
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                with p.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    def sh(self, cmd: list[str], timeout: float = 3600):
        return self._sub(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW,
                         timeout=timeout, stdin=subprocess.DEVNULL)

    # ---- увесь запуск ----
    def go(self) -> int:
        rid, t0 = self.rec["id"], time.time()
        if not self.plan:
            write_state(rid, last_start=t0)
            p = log_path(rid)
            if p.exists() and p.stat().st_size > 2 * LOG_KEEP:
                p.write_bytes(p.read_bytes()[-LOG_KEEP:])
        ok, alert, text = False, True, ""
        try:
            for s in self.rec["sources"]:
                if not os.path.isdir(s) or not any(os.scandir(s)):      # порожнє джерело стерло б дзеркало
                    raise Stop(f"тека {s} порожня або її немає")
            if self.root is not None:
                if not self.root.is_dir():
                    if self.plan or read_state(rid).get("last_ok") or not self.root.parent.is_dir():
                        raise Stop(f"сховище недоступне: {self.root}", alert=False)
                    self.root.mkdir()
                if mount_point.lost(self.root, read_state(rid).get("mount")):
                    raise Stop(f"сховище не під'єднано: {self.root}", alert=False)
                self.remote_log = self.rec["type"] != "archive"
            self.log(f"{MARK}: {self.rec['title']} ===")
            self.export_tasks()
            getattr(self, self.rec["type"])()
            self.attach()
            self.log("перевірку без запису завершено" if self.plan else OK)
            ok = True
        except Stop as e:
            text, alert = str(e), e.alert
        except subprocess.TimeoutExpired as e:
            text = f"{pathlib.Path(str(e.cmd[0])).name} не відповідає"
            alert = False
        except OSError as e:
            text = f"{type(e).__name__}: {e.strerror or e} {e.filename or ''}".strip()
        if not ok:
            self.log(f"ПОМИЛКА: {text}")
        if not self.plan:
            now = time.time()
            write_state(rid, last_end=now, ok=ok, **self._left(ok), error=text, alert=not ok and alert, **({"last_ok": now, "mount": mount_point.of(self.root) if self.root is not None else ""} if ok else {}))
        return 0 if ok else 1

    def _left(self, ok: bool) -> dict:
        """Чого немає в копії, яка лежить у сховищі. Копія вже там, а впало щось після неї — перелік однаково її."""
        if self.skipped is None and not ok:
            return {}
        rows = self.skipped or []
        return {"skipped": rows[:MAX_SKIPPED], "skipped_more": max(0, len(rows) - MAX_SKIPPED)}

    def guard(self, new: float, first: bool) -> None:
        self.log(f"нових даних: {new / GB:.2f} ГБ")
        self.report["new"] = new
        if not first and new > self.max:
            raise Stop(f"зупинено запобіжником: {new / GB:.1f} ГБ нових даних, межа {self.rec['max_gb']:g} ГБ. "
                       "Перевірте, що виросло, або підніміть межу в налаштуваннях копії")
        free = shutil.disk_usage(self.root).free
        if new > free:
            raise Stop(f"на сховищі мало місця: потрібно {new / GB:.1f} ГБ, вільно {free / GB:.1f} ГБ")

    def attach(self) -> None:
        for src in self.rec.get("attach") or []:
            if self.plan or not os.path.isfile(src):
                continue
            if self.root is None:
                self.scp(src, f"{self.rec['dest']['path']}/{os.path.basename(src)}")
            else:
                shutil.copy2(src, self.root / os.path.basename(src))

    def export_tasks(self) -> None:
        """Опис задач Windows поруч із копією: потрібен для відновлення на чистій машині."""
        cfg = self.rec.get("export_tasks")
        if not cfg or self.plan:
            return
        ps = ("$n=0; Get-ScheduledTask | ForEach-Object { $t=$_; "
              "$s=($t.Actions | ForEach-Object { \"$($_.Execute) $($_.Arguments) $($_.WorkingDirectory)\" }) -join ' '; "
              "if (\"$s $($t.TaskName)\" -match $env:MOZOK_MATCH) { "
              "$f=Join-Path $env:MOZOK_DIR (($t.TaskName -replace '[\\\\/:*?\"<>|]','_') + '.xml'); "
              "Export-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath | Out-File $f -Encoding unicode; $n++ } }; $n")
        try:
            os.makedirs(cfg["dir"], exist_ok=True)
            r = self._sub(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, text=True,
                          errors="replace", creationflags=NO_WINDOW, timeout=300, stdin=subprocess.DEVNULL,
                          env=dict(os.environ, MOZOK_DIR=str(cfg["dir"]), MOZOK_MATCH=str(cfg.get("match") or "Mozok")))
            self.log(f"експортовано задач Windows: {r.stdout.strip() or 'помилка'}")
        except (OSError, subprocess.TimeoutExpired) as e:
            self.log(f"задачі Windows не експортовано: {type(e).__name__}")

    # ---- архів ----
    def archive(self) -> None:
        name = f"{br.prefix(self.rec)}-{datetime.datetime.now():%Y%m%d}.tar.gz"
        if self.plan:
            files = [(a, os.path.getsize(long(p))) for s in self.rec["sources"] for p, a, d in walk(s, self.ex) if not d]
            self.report.update(files=len(files), bytes=sum(n for _, n in files))
            return self.log(f"в архів пішло б файлів: {len(files)}, {self.report['bytes'] / GB:.2f} ГБ до стиснення")
        tmpdir = pathlib.Path(tempfile.gettempdir())
        for old in tmpdir.glob(f"mozok-{self.rec['id']}-*.tar.gz"):      # лишок запуску, що впав посередині
            old.unlink(missing_ok=True)
        staging = tmpdir / f"mozok-{self.rec['id']}-{os.getpid()}.tar.gz"
        try:
            files, unread, changed = self.pack(staging)
            size = staging.stat().st_size
            self.log(f"архів зібрано: {name}, файлів {files}, {size / GB:.2f} ГБ")
            for what, rows in (("не прочитано", unread), ("змінився під час читання", changed)):
                for row in rows[:10]:
                    self.log(f"  {what}: {row}")
                if len(rows) > 10:
                    self.log(f"  {what}: ще {len(rows) - 10}")
            (self.put_ssh if self.root is None else self.put_dir)(staging, name, size, [plain(x) for x in (*unread, *changed)])
        finally:
            staging.unlink(missing_ok=True)

    def pack(self, staging: pathlib.Path) -> tuple[int, list[str], list[str]]:
        files, unread, changed = 0, [], []
        with open(staging, "wb") as raw, tarfile.open(fileobj=raw, mode="w:gz", compresslevel=6) as tar:
            tar.dereference = True               # жорсткі посилання — окремими файлами: архів читається будь-чим
            for src in self.rec["sources"]:
                for path, arc, is_dir in walk(src, self.ex):
                    if raw.tell() > self.max:
                        raise Stop(f"зупинено запобіжником: архів більший за {self.rec['max_gb']:g} ГБ. Перевірте, що виросло, "
                                   "або підніміть межу в налаштуваннях копії")
                    try:
                        if is_dir:
                            tar.addfile(tar.gettarinfo(long(path), arcname=arc))
                            continue
                        f = open(long(path), "rb")
                    except OSError:
                        unread.append(path)
                        continue
                    with f:
                        ti = tar.gettarinfo(arcname=arc, fileobj=f)
                        body = _Exact(f, ti.size)
                        try:
                            tar.addfile(ti, body)
                        except OSError as e:         # заголовок уже записано: архів зіпсований
                            raise Stop(f"файл {path} не дочитано: {e.strerror or e}") from None
                        files += 1
                        if body.short:
                            changed.append(path)
        if raw.closed and staging.stat().st_size > self.max:
            raise Stop(f"зупинено запобіжником: архів більший за {self.rec['max_gb']:g} ГБ. Перевірте, що виросло, "
                       "або підніміть межу в налаштуваннях копії")
        return files, unread, changed

    def outdated(self, names: list[str]) -> list[str]:
        """Зайві архіви — лише власні: назва-РРРРММДД.tar.gz."""
        mine = re.compile(re.escape(br.prefix(self.rec)) + r"-\d{8}\.tar\.gz")
        return sorted((n for n in names if mine.fullmatch(n)), reverse=True)[self.rec["keep"]["count"]:]

    def put_dir(self, staging, name, size, skipped) -> None:
        if size > shutil.disk_usage(self.root).free:
            raise Stop(f"на сховищі мало місця для архіву {size / GB:.1f} ГБ")
        part = self.root / (name + ".part")
        try:
            shutil.copyfile(staging, part)
            if part.stat().st_size != size:
                raise Stop("архів записався не повністю")
            part.replace(self.root / name)
            self.skipped = skipped                   # архів уже на місці, навіть коли старі не приберуться
        finally:
            part.unlink(missing_ok=True)
        old = self.outdated([p.name for p in self.root.iterdir()])
        for n in old:
            (self.root / n).unlink()
        self.log(f"записано {self.root / name}; старих прибрано: {len(old)}")

    def ssh(self, cmd: str, timeout: float = 60):
        r = self.sh(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", self.rec["dest"]["host"], cmd], timeout)
        if r.returncode == 255:
            raise Stop(f"{self.rec['dest']['host']} не відповідає по SSH", alert=False)
        return r

    def scp(self, src, dst: str) -> None:
        r = self.sh(["scp", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", str(src), f"{self.rec['dest']['host']}:{dst}"])
        if r.returncode:
            raise Stop("передати через SSH не вдалося: " + ((r.stderr or "").strip().splitlines() or ["невідома помилка"])[-1][:200])

    def put_ssh(self, staging, name, size, skipped) -> None:
        d = self.rec["dest"]["path"]
        full, part = f"{d}/{name}", f"{d}/{name}.part"
        if self.ssh(f"mkdir -p {shlex.quote(d)}").returncode:
            raise Stop(f"тека {d} на {self.rec['dest']['host']} недоступна для запису")
        try:
            self.scp(staging, part)
            r = self.ssh(f"stat -c %s {shlex.quote(part)}")
            if r.stdout.strip() != str(size):
                raise Stop("архів передався не повністю")
            if self.ssh(f"mv -f {shlex.quote(part)} {shlex.quote(full)}").returncode:
                raise Stop("архів передано, але не вдалося перейменувати")
            self.skipped = skipped
        except Stop:
            self.sh(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", self.rec["dest"]["host"], f"rm -f {shlex.quote(part)}"], 60)
            raise
        old = self.outdated(self.ssh(f"ls -1 {shlex.quote(d)}").stdout.split("\n"))
        for n in old:
            self.ssh(f"rm -f {shlex.quote(d + '/' + n)}")
        self.log(f"передано на {self.rec['dest']['host']}: {full}; старих прибрано: {len(old)}")

    # ---- дзеркало ----
    def robocopy(self, src: str, dst: pathlib.Path) -> list[str]:
        return ["robocopy", src, str(dst), "/MIR", "/XJ", "/R:1", "/W:1", "/COPY:DAT", "/DCOPY:DAT", *self.ex.robocopy(),
                "/NFL", "/NDL", "/NP", "/NJH"]

    def mirror(self) -> None:
        marker = self.root / "last-backup.json"
        try:
            known = json.loads(marker.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            known = {}
        mine = {br.norm(s) for s in known.get("sources") or [known.get("source") or ""] if s}
        pairs = [(s, self.root / os.path.basename(s)) for s in self.rec["sources"]]
        for s, dst in pairs:                 # /MIR стирає в цілі все зайве: чужу теку не чіпати
            if br.norm(s) not in mine and dst.is_dir() and any(os.scandir(dst)):
                raise Stop(f"у теці {dst} вже щось лежить, і це не копія, яку робив Mozok. Вкажіть порожню теку")
        new = 0
        plans = {} if os.name == "nt" else {s: mirror_copy.plan(s, str(dst), self.ex) for s, dst in pairs}
        for s, dst in pairs:
            if plans:
                new += plans[s].bytes
                continue
            r = self.sh([*self.robocopy(s, dst), "/L", "/BYTES"])
            rows = re.findall(r"^[^:\n]+:\s+(\d+)\s+(\d+)\s+\d+\s+\d+\s+\d+\s+\d+\s*$", r.stdout, re.M)
            if len(rows) < 3:                # теки, файли, байти — за порядком, бо підписи залежать від мови Windows
                raise Stop("robocopy не порахував обсяг змін")
            new += int(rows[2][1])
        self.guard(new, first=not mine)
        if self.plan:
            return
        if not mine:                         # позначити своїм до копіювання: перерване продовжиться наступного разу
            marker.write_text(json.dumps({"source": self.rec["sources"][0], "sources": self.rec["sources"]}), encoding="utf-8")
        code = 0
        for s, dst in pairs:
            if plans:
                bad = mirror_copy.apply(s, str(dst), self.ex, plans[s])
                for line in bad[:6]:
                    self.log(f"  {line[:200]}")
                if bad:
                    raise Stop(f"частину файлів не скопійовано: {len(bad)}")
                continue
            r = self.sh([*self.robocopy(s, dst), "/NJS"], 6 * 3600)
            code = max(code, r.returncode)
            if r.returncode >= 8:            # 0–7 — успіх (біти: скопійовано, зайве, відмінності)
                for line in [x.strip() for x in r.stdout.splitlines() if x.strip()][-6:]:
                    self.log(f"  {line[:200]}")
                raise Stop(f"robocopy завершився з кодом {r.returncode}: частину файлів не скопійовано")
        self.log("дзеркало OK" if plans else f"robocopy OK, код {code}")
        marker.write_text(json.dumps({"last_backup": f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}", "source": self.rec["sources"][0],
                                      "sources": self.rec["sources"], "robocopy_code": code}, ensure_ascii=False), encoding="utf-8")

    # ---- restic ----
    def restic_cmd(self, *args) -> list[str]:
        return [restic_exe(), "-r", str(self.root / "repo"), "--password-file", str(self.root / "restic-password.txt"), *args]

    def restic_args(self) -> list[str]:
        return ["backup", *self.rec["sources"], "--json", "--tag", self.rec.get("tag") or self.rec["id"], *self.ex.restic()]

    @staticmethod
    def _tail(r) -> str:
        return " | ".join((r.stderr or r.stdout or "").strip().splitlines()[-3:])[:400]

    @staticmethod
    def _summary(r) -> dict:
        return next((json.loads(x) for x in reversed((r.stdout or "").splitlines()) if '"message_type":"summary"' in x), {})

    def restic(self) -> None:
        repo, key = self.root / "repo", self.root / "restic-password.txt"
        if not (repo / "config").exists() or not key.exists():
            # Сховище створюється один раз. Зникло пізніше — це збій, а не привід почати порожнє.
            if self.plan or read_state(self.rec["id"]).get("last_ok") or not self.rec.get("create") or repo.exists() or key.exists():
                raise Stop(f"сховище restic недоступне: {repo}", alert=False)
            with key.open("x", encoding="ascii") as f:
                f.write(secrets.token_urlsafe(32))
            r = self.sh(self.restic_cmd("init"))
            if r.returncode:
                raise Stop(f"сховище не створилось: {self._tail(r)}")
            self.log("сховище restic створено")
        if not self.plan:
            self.sh(self.restic_cmd("unlock"))        # знімає лише застарілі замки (вимкнення комп'ютера посеред копії)
        snaps = self.sh(self.restic_cmd("snapshots", "--json", "--no-lock"))
        if snaps.returncode:
            raise Stop(f"сховище не читається: {self._tail(snaps)}")
        first = not json.loads(snaps.stdout or "[]")
        dry = self._summary(self.sh(self.restic_cmd(*self.restic_args(), "--dry-run")))
        self.guard(dry.get("data_added", 0), first)
        if self.plan:
            self.report.update(files=dry.get("total_files_processed"), bytes=dry.get("total_bytes_processed"))
            return
        r = self.sh(self.restic_cmd(*self.restic_args()), 6 * 3600)
        s = self._summary(r)
        if r.returncode not in (0, 3) or not s.get("snapshot_id"):
            raise Stop(f"restic завершився з кодом {r.returncode}: {self._tail(r)}")
        self.log(f"файлів {s['total_files_processed']}, {s['total_bytes_processed'] / GB:.2f} ГБ; "
                 f"додано {s.get('data_added_packed', 0) / GB:.2f} ГБ; {s['total_duration']:.0f} с")
        self.skipped = restic_unread(r.stderr)        # код 3: знімок є, але частину файлів тримала інша програма
        for line in (self.skipped or (r.stderr or "").strip().splitlines() if r.returncode == 3 else [])[:10]:
            self.log(f"  не прочитано: {line[:300]}")
        self.log(f"restic OK, знімок {s['snapshot_id'][:8]}")
        k = self.rec["keep"]
        weekly = datetime.date.today().weekday() == 6
        f = self.sh(self.restic_cmd("forget", "--tag", self.rec.get("tag") or self.rec["id"],
                                    *(a for n in ("daily", "weekly", "monthly") if k[n] for a in (f"--keep-{n}", str(k[n]))),
                                    *(["--prune"] if weekly else [])), 2 * 3600)
        if f.returncode:
            raise Stop(f"старі знімки не прибрано: {self._tail(f)}")
        if weekly:
            c = self.sh(self.restic_cmd("check", "--read-data-subset=10%"), 2 * 3600)
            if c.returncode:
                raise Stop(f"перевірка цілісності не пройшла: {self._tail(c)}")
            self.log("цілісність перевірено")


def main(argv: list[str]) -> int:
    plan = "--plan" in argv
    ids = [a for a in argv if not a.startswith("--")]
    conf = Config(paths.CONFIG).get("backups", {}) or {}
    rec = next((r for r in br.load(conf.get("records"), logging.getLogger("backup")) if ids and r["id"] == ids[0]), None)
    if rec is None:
        print("usage: python -m aihome_cc.backup_run <id> [--plan]", file=sys.stderr)
        return 2
    out = (lambda s: print(s, flush=True)) if sys.stdout else (lambda s: None)
    return Runner(rec, br.clean_exclude(conf.get("exclude")), plan, log=out).go()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
