"""Перенесення Mozok на інший комп'ютер одним файлом (AH-218).

Файл профілю зашифровано цілком: AES-256-GCM, ключ — з пароля через scrypt. Пароль ніде не зберігається; без нього з
файла не видно нічого, крім того, що це профіль Mozok. Зміненого файла не розшифрувати: GCM звіряє вміст.

Що їде: під'єднання до Home Assistant, роутери, сповіщення, голос, записи копій, завдання, доручення з їхніми
власними ролями, список захищеного, сталі дозволи агентів, вимкнені перевірки, теки плагінів — і секрети до них зі сховища Windows.
Що ні: журнал та історія, розмови, під'єднані пристрої й доступ із мережі, помічник і схвалення в Telegram (двоє
з одним ботом заважають одне одному), адаптація (AH-306), тека дому, порти.

Профіль — це чужий файл, доки власник не сказав інакше: у ньому є команди й код. Тому:
  * імпорт — лише туди, де ще нічого не налаштовано, і лише з вікна застосунку, після переліку вмісту;
  * завдання, копії й доручення стають на паузу: на старому комп'ютері вони можуть ще працювати, і дві копії в одну
    теку зіпсували б одна одну. Пауза стоїть на тих id, які ядро справді прочитає (jobs.read_defs), а id зі
    вставками {code} чи {data} не приймаються: пауза на одне ім'я не має лишити завдання під іншим;
  * плагіни лежать вимкненими, а довіра, що лишилась тут від колишнього плагіна з такою самою назвою, стирається;
  * ключі, що лишились у сховищі Windows від попередньої установки, не йдуть на адреси з файла: запис кожного
    під'єднання або береться з файла, або стирається;
  * сталі дозволи агентам діють без запиту, тому переносяться лише за окремою згодою;
  * беруться лише відомі розділи налаштувань і значення того самого виду, що й типові. Порти, тека дому й сторінки
    вікна з файла не беруться ніколи.

Імпорт має два кроки. З вікна: секрети — у сховище Windows під тимчасовими іменами (NEW), решта — у
state/profile_import.json із печаткою (seal.py); чинних ключів і налаштувань цей крок не торкається. Під час
наступного старту, ще до двигунів, ядро розкладає файли й ставить ключі на місце: живі модулі тримають свій стан у
пам'яті й переписали б його поверх. Не вийшло — усе повертається, як було; після TRIES невдач перенесення скасовується.
"""
from __future__ import annotations
import base64
import json
import logging
import pathlib
import time

from . import paths
from .profile_file import NOT_OURS, ProfileError, lock, unlock
from .profile_collect import MAX_FILE, SERVICE, _accounts, _keyring, _own_jobs, collect
from .profile_check import check, summary
from .profile_roles import settle
from .profile_place import BEFORE, NEW, STAGED_SECRETS, TRIED, _keys_in, _peek, _plan, _remember, _spread, _tmp, _undo, _write

STAGED, SEAL = paths.STATE / "profile_import.json", "profile_import"
TRIES, UNDO = 3, "profile_undo"
PAUSES = (0.3, 1.0)                          # відкат не вдався — ще дві спроби одразу: файл найчастіше тримає антивірус, і то частку секунди
KEYS = paths.STATE / "profile_keys.json"     # назви записів (не ключі), які імпорт кладе в сховище: щоб прибрати їх і після обриву
BUSY = "Тут Mozok уже налаштовано. Профіль переноситься лише на нове встановлення, щоб нічого не затерти."


# ---- імпорт ----
def pending() -> bool:
    """Профіль прийнято, але його ще не розкладено: чекає перезапуску."""
    return STAGED.exists() and not _over


def cancelled() -> bool:
    """Перенесення скасовано, але повернути, як було, має ще перезапуск."""
    return pending() and _cancelled


_cancelled = False
_over = False                                    # імпорт закінчено, хоч сам файл зайнятий і ще лежить


def configured(facade) -> bool:
    """Чи є тут що затерти."""
    from .home import link
    try:
        taken = _taken(facade.config)
    except OSError:                              # зайнятий файл — теж чиєсь
        taken = True
    return bool(link.configured() or pending() or taken
                or (facade.telegram is not None and facade.telegram.describe().get("source") == "app"))


def _taken(config) -> bool:
    """Те саме лише за файлами: на старті, поки модулів ще немає, а сховище вже тримає ключі з профілю."""
    _peek(paths.JOBS)
    guarded = _there("ha_protected.json", dict)
    return bool(any(config.get(k) for k in ("ha.url", "backups.records", "network.routers", "voice.stt", "voice.tts", "mqtt.enabled"))
                or _has_jobs() or paths.SECRETS.exists() or (paths.STATE / "telegram.json").exists()
                or any([_there(n, list) for n in ("errands.json", "approval_rules.json")]) or guarded.get("patterns") or guarded.get("legacy")
                or (paths.PLUGINS.is_dir() and any(paths.PLUGINS.glob("*/plugin.yaml"))))


def _there(name: str, kind: type):
    """Свій файл стану: зіпсований — теж чиєсь (непорожнє), зайнятий — OSError: «порожньо» було б здогадом."""
    raw = _peek(paths.STATE / name)
    try:
        v = kind() if raw is None else json.loads(raw)
    except ValueError:
        v = None
    return v if isinstance(v, kind) else [name] if kind is list else {"patterns": [name]}


def _has_jobs() -> bool:
    try:
        return bool(_own_jobs())
    except ProfileError:                         # є, але не читається: це теж чиєсь
        return True


def _names() -> list[str]:
    """Записи сховища, які поклав імпорт (і той, що обірвався). Не прочиталось — OSError: «нічого» було б неправдою."""
    try:
        v = json.loads(KEYS.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return []
    return [a for a in v if isinstance(a, str)] if isinstance(v, list) else []


def _off(kr, account: str) -> None:
    if kr.get_password(SERVICE, account):
        kr.delete_password(SERVICE, account)


def _junk() -> list[pathlib.Path]:
    """Проміжні файли, які без STAGED уже нічого не означають. KEYS тут немає: він іде останнім, після сховища."""
    return [STAGED_SECRETS, TRIED, *map(_tmp, (STAGED, STAGED_SECRETS, TRIED, KEYS))]


def _tidy(seal, log) -> bool:
    """Прибрати сліди закінченого імпорту. Обірветься — доробить наступний старт. False — якийсь файл лишився."""
    gone = True
    for f in _junk():
        try:
            f.unlink(missing_ok=True)
        except OSError as e:
            gone = False
            log.warning("профіль: %s не прибрано: %r", f.name, e)
    try:
        kr = seal.vault()
        for a in _names():
            _off(kr, NEW + a)
            _off(kr, BEFORE + a)
        seal.put_macs({SEAL: None, UNDO: None})
        KEYS.unlink(missing_ok=True)
    except Exception as e:                       # noqa: BLE001 — список назв лишився: прибере наступний старт
        log.warning("профіль: тимчасові ключі зі сховища ще не прибрано: %r", e)
    return gone


def cancel(seal, log) -> bool:
    """Закінчити імпорт: перенесений, скасований чи відкинутий. Чинних файлів і ключів не чіпає.

    Межа одна — зникає STAGED (або, якщо файл зайнятий, його печатка разом із печаткою відкату). До неї не стерто нічого,
    після неї наступний старт уже нічого не переносить і не відкочує, а лише прибирає. False — щось лишилось."""
    global _over
    try:
        STAGED.unlink(missing_ok=True)
    except OSError as e:
        log.warning("профіль: %s не прибрано: %r", STAGED.name, e)
        try:
            seal.put_macs({SEAL: None, UNDO: None})
        except OSError:
            try:
                _write(TRIED, json.dumps({"over": True}))
                _over = True                     # мовчить і сховище: наступному старту скаже цей запис
            except OSError:
                pass
            return False
        _over = True                             # у файлі паролів немає, і наступний старт його прибере
        return _tidy(seal, log)
    return _tidy(seal, log)


def stage(p: dict, seal, keyring_fn=_keyring) -> None:
    """Секрети — у сховище під тимчасовими іменами, решта — у файл із печаткою до наступного старту."""
    global _over
    rest = {k: v for k, v in p.items() if k not in ("secrets", "secrets_file", "plugins")}
    rest["plugins"] = {pid: {n: base64.b64encode(b).decode("ascii") for n, b in files.items()} for pid, files in p["plugins"].items()}
    text = json.dumps(rest, ensure_ascii=False, sort_keys=True)
    accounts = _accounts(p["config"])
    try:
        kr, stale = keyring_fn(), _names()
        _write(KEYS, json.dumps(sorted({*accounts, *stale})))      # раніше за ключі: обірветься далі — буде що прибрати
        for a in {*accounts, *stale}:
            if value := p["secrets"].get(a) if a in accounts else None:
                kr.set_password(SERVICE, NEW + a, value)
            else:
                _off(kr, NEW + a)
            _off(kr, BEFORE + a)                 # лишок давнього імпорту: свіжий відкат не має прийняти його за свій
        for f in _junk():
            f.unlink(missing_ok=True)
        if p["secrets_file"].strip():
            _write(STAGED_SECRETS, p["secrets_file"])
        if not seal.stamp(SEAL, text.encode("utf-8")):
            raise OSError("no seal")
        _write(STAGED, text)
        _over = False
    except Exception as e:                       # noqa: BLE001
        cancel(seal, logging.getLogger("aihome_cc"))
        raise ProfileError("Профіль не збережено: сховище паролів або диск не відповідає. Тут нічого не змінилось.") from e


def apply(config, seal, log) -> str | None:
    """На старті, до двигунів: розкласти підготовлений профіль по файлах. Повертає рядок для журналу."""
    global _cancelled
    _cancelled = False
    try:
        raw = STAGED.read_bytes()
    except FileNotFoundError:
        if any(f.exists() for f in (KEYS, *_junk())):      # прийняття чи прибирання обірвалось: доробляємо
            _tidy(seal, log)
        return None
    except OSError as e:           # зайнятий: спробуємо наступного разу
        log.warning("профіль: файл імпорту не читається: %r", e)
        return WAITS
    if _ended():
        cancel(seal, log)
        return None
    said = seal.check(SEAL, raw)
    if said == "off":                            # сховище паролів ще не відповідає: перевірити нічим, чекаємо наступного старту
        log.warning("профіль: сховище паролів недоступне — перенесення відкладено")
        return WAITS
    try:
        tries, undo = _tries(seal)
    except OSError as e:                         # що повертати, зараз не дізнатись: «нічого» було б неправдою
        log.warning("профіль: запис про минулу спробу не читається: %r", e)
        return WAITS
    whole, mine = _back(undo, config, seal, log) if undo else (True, False)
    if whole and said == "new":                  # печатки вже немає: імпорт закінчено (файл тоді був зайнятий) або його скасувала людина
        cancel(seal, log)
        return (CANCELLED_MINE if mine else CANCELLED) if undo else None
    if not whole:
        if said == "new":
            _cancelled = True
            return CANCEL_WAITS
        return WAITS                             # минула спроба обірвалась посередині, а повернути, як було, ще не вийшло: паузи лишились
    if said != "ok":
        log.error("профіль: файл імпорту змінено не через Mozok — відкинуто")
        return _close(seal, log, "Перенесення профілю відкинуто: підготовлений файл змінено не через Mozok")
    p = json.loads(raw)
    same = isinstance(p.get("plugins"), dict) and any((paths.PLUGINS / pid).exists() for pid in p["plugins"])
    try:
        taken = mine or same or _taken(config)
    except OSError as e:
        log.warning("профіль: не видно, чи тут уже щось налаштовано: %r", e)
        return WAITS
    if taken:                                    # між прийняттям і перезапуском тут щось налаштували: своє важливіше
        return _close(seal, log, "Перенесення профілю скасовано: доки воно чекало перезапуску, тут уже щось налаштували")
    undo, n = None, tries + 1
    try:
        plan = _plan(p, config, seal)
        was = _remember(config, p, plan, seal)
        _note(seal, n, was)
        undo = was
        _spread(plan, config, seal)
        _keys_in(seal.vault(), p["config"])
    except Exception as e:                       # noqa: BLE001 — ядро мусить запуститись, а місце лишитись таким, як було
        log.exception("профіль: вміст не розкладено")
        if undo is not None and not _back(undo, config, seal, log)[0]:
            return AGAIN                         # запис для відкату лишається на диску, доки він не вдасться
        if n < TRIES and not isinstance(e, (ValueError, TypeError, KeyError)):      # вміст не той — повторювати нічого
            try:
                _note(seal, n, None)
            except OSError:                      # не записалось — старий запис відкату ще раз поверне те саме: це безпечно
                pass
            return AGAIN
        return _close(seal, log, FAILED)
    log.info("профіль: налаштування перенесено")
    return _close(seal, log, "Налаштування перенесено з іншого комп'ютера. Завдання, копії й доручення стоять на паузі, плагіни вимкнені"
                  + (". Деяким дорученням треба вибрати роль заново: «Агенти» → «Доручення»" if plan["homeless"] else ""))


def _close(seal, log, text: str) -> str:
    """Закінчити імпорт. Не вдалось навіть позначити кінець — наступний старт візьметься за нього знову, тож і кажемо так."""
    cancel(seal, log)
    return AGAIN if pending() else text


def _ended() -> bool:
    try:
        return json.loads(TRIED.read_text(encoding="utf-8")).get("over") is True
    except (OSError, ValueError, AttributeError):
        return False


CANCELLED = "Перенесення профілю скасовано, тут усе, як було"
CANCEL_WAITS = "Перенесення профілю скасовано, але повернуто ще не все: диск або сховище паролів не відповіли. Mozok спробує після перезапуску"
CANCELLED_MINE = "Перенесення профілю скасовано. Те, що ви відтоді змінили самі, лишилось"


WAITS = "Перенесення профілю чекає: диск або сховище паролів ще не відповіли. Mozok спробує після перезапуску"
AGAIN = "Перенесення профілю не завершено: диск або сховище паролів не відповіли. Mozok спробує ще раз після перезапуску"
FAILED = "Перенесення профілю не вдалося, тут усе лишилось, як було. Подробиці — у журналі ядра"


def _note(seal, n: int, undo: dict | None) -> None:
    text = json.dumps({"n": n, "undo": undo})
    seal.stamp(UNDO, text.encode("utf-8"))
    _write(TRIED, text)


def _tries(seal) -> tuple[int, dict | None]:
    """(скільки разів пробували, що повернути після останньої спроби).

    OSError — зараз не дізнатись. Печатка не сходиться лише тоді, коли запис обірвався до початку спроби: повертати нічого."""
    try:
        text = TRIED.read_text(encoding="utf-8")
    except (FileNotFoundError, ValueError):
        return 0, None
    said = seal.check(UNDO, text.encode("utf-8"))
    if said == "off":
        raise OSError("vault")
    try:
        d = json.loads(text)
        return int(d["n"]), d["undo"] if said == "ok" else None
    except (ValueError, TypeError, KeyError):
        return 0, None


def _back(rec: dict, config, seal, log) -> tuple[bool, bool]:
    whole, mine = _undo(rec, config, seal, log)
    for pause in PAUSES:
        if whole:
            break
        time.sleep(pause)
        whole, more = _undo(rec, config, seal, log)
        mine = mine or more
    return whole, mine


class Profile:
    """Двері для вікна."""

    def __init__(self, facade, seal, keyring_fn=_keyring):
        self.facade, self.seal, self._kr = facade, seal, keyring_fn

    def export(self, password: str, actor: str) -> dict:
        p = collect(self.facade, self._kr)
        blob, inside = lock(p, password), summary(check(p))      # чого не прийняв би імпорт, того й не зберігаємо
        self.facade.journal.add(actor, "profile.export", True, "Профіль для перенесення збережено у файл (із ключами, під паролем)")
        return {"name": time.strftime("mozok-%Y-%m-%d.mozok"), "data": base64.b64encode(blob).decode("ascii"), "summary": inside}

    def _open(self, data, password) -> dict:
        try:
            if not isinstance(data, str) or len(data) > MAX_FILE * 4 // 3 + 4:
                raise ValueError
            blob = base64.b64decode(data, validate=True)
        except ValueError:
            raise ProfileError(NOT_OURS) from None
        return check(unlock(blob, password if isinstance(password, str) else ""))

    def _seen(self, p: dict) -> dict:
        """Підсумок для людини: ролі й доручення — такими, якими вони ляжуть саме на цей комп'ютер."""
        try:
            s = settle(p["roles"], p["errands"], _peek(paths.STATE / "agent_roles.json"), self.seal)
        except OSError:
            raise ProfileError("Перелік власних ролей зараз не звірити: диск або сховище паролів не відповідає. Спробуйте ще раз.") from None
        return summary({**p, "roles": s.used, "errands": s.errands}, s.why)

    def preview(self, data, password) -> dict:
        if configured(self.facade):
            raise ProfileError(BUSY)
        return {"summary": self._seen(self._open(data, password))}

    def bring(self, data, password, actor: str, rules: bool = False) -> dict:
        """rules — людина окремо погодилась на сталі дозволи з файла: вони діють без запиту."""
        if configured(self.facade):
            raise ProfileError(BUSY)
        p = self._open(data, password)
        if rules is not True:
            p["rules"] = []
            for j in p["jobs"]:                  # «safe» — це теж дозвіл: такі завдання агент запускає й знімає з паузи без запиту
                for part in (j, j.get("native") or {}):
                    if part.get("risk") == "safe":
                        part["risk"] = "confirm"
        seen = self._seen(p)
        stage(p, self.seal, self._kr)
        self.facade.journal.add(actor, "profile.import", True, "Профіль з іншого комп'ютера прийнято: налаштування почнуть діяти після перезапуску Mozok")
        return {"summary": seen, "restart": True}

    def cancel(self, actor: str) -> dict:
        """Передумали до перезапуску."""
        global _cancelled
        log = logging.getLogger("aihome_cc")
        if not pending() and not any(f.exists() for f in _junk()):      # проміжне без самого імпорту — залишок першої спроби скасувати
            raise ProfileError("Перенесення, яке чекало б перезапуску, немає.")
        try:
            undo = _tries(self.seal)[1] if pending() else None      # невдала спроба могла лишити половину: спершу повертаємо, як було
            if undo:
                # Модулі вже прочитали покладене з файла: повернути його зараз — вони записали б своє поверх. Тож лише
                # позначаємо (печатки немає — не переносити), а повертає, як було, наступний старт, до модулів.
                self.seal.put_macs({SEAL: None})
                _cancelled = True
                self.facade.journal.add(actor, "profile.import", None, "Перенесення профілю скасовано: перезапуск поверне все, як було")
                return {"cancelled": True, "restart": True}
            gone = cancel(self.seal, log)
        except OSError:
            gone = False
        if not gone:
            raise ProfileError("Прийнятий профіль не прибрано: диск не відповідає. Спробуйте ще раз.")
        self.facade.journal.add(actor, "profile.import", None, "Перенесення профілю скасовано до перезапуску")
        return {"cancelled": True}
