"""AH-190: справжнє ядро проти справжнього, щойно створеного Home Assistant (контейнер у CI, .github/workflows/real-home.yml).

Проходить те, чого не покаже жоден заступник: перше під'єднання; автоматизацію, яку агент пише з дозволу людини, — і чи
вона справді працює; зміну, повернення й видалення; серцебиття — попередження, коли Mozok убито, і «знову працює».
Дому людини не торкається: Home Assistant, у якому вже є користувач, скрипт не чіпає.

    python -X utf8 core/tools/real_home_run.py http://127.0.0.1:8123
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = pathlib.Path(__file__).resolve()
CORE, PORT = HERE.parents[1], 18787
sys.path.insert(0, str(CORE))


class Failed(Exception):
    pass


def ask(method: str, url: str, body=None, token: str = "", form: bool = False, timeout: float = 60):
    """(код, відповідь)."""
    head = {"Authorization": "Bearer " + token} if token else {}
    data = None
    if body is not None:
        data = (urllib.parse.urlencode(body) if form else json.dumps(body)).encode()
        head["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=head), timeout=timeout) as r:
            code, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read()
    try:
        return code, json.loads(raw or b"null")
    except ValueError:
        return code, raw.decode("utf-8", "replace")


def step(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, flush=True)


def need(cond, what: str, got="") -> None:
    if not cond:
        raise Failed(f"{what}: {str(got)[:1500]}" if got != "" else what)


def wait(what: str, fn, seconds: float, every: float = 1):
    end, got = time.time() + seconds, None
    while time.time() < end:
        try:
            got = fn()
            if got:
                return got
        except Failed:
            raise
        except Exception as e:           # noqa: BLE001 — мережа, WebSocket: ще спробуємо
            got = repr(e)
        time.sleep(every)
    raise Failed(f"не дочекались за {seconds:.0f} с: {what} ({got})")


class Home:
    """Home Assistant очима людини: перший запуск і перевірка, що сталося насправді."""

    def __init__(self, url: str):
        self.url, self.token = url.rstrip("/"), ""

    def begin(self) -> None:
        steps = wait("Home Assistant запустився", lambda: (lambda c, d: d if c == 200 and isinstance(d, list) else None)(*ask("GET", self.url + "/api/onboarding")), 300, 3)
        need(not any(s.get("done") for s in steps), "у цьому Home Assistant уже хтось є: скрипт працює лише з порожнім", steps)
        me = self.url + "/"
        c, d = ask("POST", self.url + "/api/onboarding/users", {"client_id": me, "name": "Test", "username": "test", "password": os.urandom(12).hex(), "language": "en"})
        need(c == 200, "користувача не створено", d)
        c, d = ask("POST", self.url + "/auth/token", {"grant_type": "authorization_code", "code": d["auth_code"], "client_id": me}, form=True)
        need(c == 200, "Home Assistant не дав токена", c)
        self.token = d["access_token"]
        for name, body in (("core_config", {}), ("analytics", {}), ("integration", {"client_id": me, "redirect_uri": me + "?auth_callback=1"})):
            c, _ = ask("POST", f"{self.url}/api/onboarding/{name}", body, self.token)
            need(c == 200, f"перший запуск Home Assistant, крок {name}", c)
        self.token = self.ws({"type": "auth/long_lived_access_token", "client_name": "Mozok", "lifespan": 1})
        need(self.token, "довгого токена не створено")
        wait("Home Assistant завантажився", lambda: self.api("GET", "/api/config")["state"] == "RUNNING", 180, 2)

    def ws(self, cmd: dict):
        from aihome_cc.home import ws_call
        return ws_call(self.url, self.token, cmd)[0]

    def api(self, method: str, path: str, body=None):
        c, d = ask(method, self.url + path, body, self.token)
        need(c in (200, 201), f"Home Assistant: {method} {path} → {c}", d)
        return d

    def state(self, eid: str) -> str:
        c, d = ask("GET", f"{self.url}/api/states/{eid}", token=self.token)
        return d["state"] if c == 200 else ""

    def switch(self, eid: str, on: bool) -> None:
        self.api("POST", "/api/services/input_boolean/turn_" + ("on" if on else "off"), {"entity_id": eid})

    def config(self, cid: str):
        c, d = ask("GET", f"{self.url}/api/config/automation/config/{cid}", token=self.token)
        return d if c == 200 else None

    def told(self) -> str:
        """Текст сповіщення серцебиття; порожньо — його немає."""
        from aihome_cc.beat import AUTOMATION
        rows = self.ws({"type": "persistent_notification/get"})
        need(rows is not None, "Home Assistant не віддав сповіщень")          # помилка — це не «тривоги немає»
        return next((n["message"] for n in rows if n["notification_id"] == AUTOMATION), "")

    def rules(self) -> list[str]:
        """id автоматизацій «A drives B», які Home Assistant справді завантажив."""
        return [str(s["attributes"].get("id")) for s in self.api("GET", "/api/states") if s["entity_id"].startswith("automation.") and s["attributes"].get("friendly_name") == "A drives B"]


class Core:
    """Справжнє ядро окремим процесом; сховище паролів — файл в одноразовій теці."""

    def __init__(self, data: pathlib.Path):
        self.data, self.proc = data, None
        self.url = f"http://127.0.0.1:{PORT}"
        (data / "state").mkdir(parents=True)
        (data / "config.yaml").write_text(f"""http: {{enabled: true, host: 127.0.0.1, port: {PORT}}}
agents: {{enabled: false, host_port: {PORT + 4}}}
engines:
  watchdog: {{enabled: true, interval_sec: 60, notify: false}}
mqtt: {{enabled: false}}
""", encoding="utf-8")

    def start(self) -> None:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MOZOK_", "HA_", "AIHOME_"))}
        self.proc = subprocess.Popen([sys.executable, "-X", "utf8", str(HERE), "--core"], cwd=self.data, env={**env, "MOZOK_DATA": str(self.data), "MOZOK_HOUSE": "", "MOZOK_VAULT": "keyring", "MOZOK_OWNER": "none"})
        wait("ядро відповідає", lambda: self.proc.poll() is None and ask("GET", self.url + "/health")[0] == 200, 90)

    def token(self, name: str) -> str:
        return (self.data / "state" / name).read_text(encoding="ascii").strip()

    def api(self, method: str, path: str, body=None, code: int = 200):
        c, d = ask(method, self.url + "/api/v1" + path, body, self.token("api_token"))
        need(c == code, f"Mozok: {method} {path} → {c}", d)
        return d

    def agent(self, tool: str, **args) -> dict:
        c, d = ask("POST", self.url + "/api/agent/call", {"tool": tool, "args": args, "client": "test"}, self.token("agent_token"))
        need(c == 200, f"агент: {tool} → {c}", d)
        return d

    def approved(self, tool: str, **args) -> str:
        """Агент просить, людина дозволяє; повертає підсумок."""
        r = self.agent(tool, **args)
        need(r.get("status") == "approval_required", f"{tool} мав чекати на дозвіл", r)
        d = self.api("POST", "/approvals/" + r["approval_id"], {"approve": True})["decided"]
        need(d.get("state") == "done", f"{tool}: дозволено, але не вийшло", d)
        return d["result"]

    def kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(30)


def works(home: Home, on: bool) -> bool:
    """Увімкнути A й подивитись, чи автоматизація зробила з B те, що в ній написано."""
    home.switch("input_boolean.a", False)
    home.switch("input_boolean.b", not on)
    home.switch("input_boolean.a", True)
    end = time.time() + 10
    while time.time() < end and home.state("input_boolean.b") != ("on" if on else "off"):
        time.sleep(0.5)
    return home.state("input_boolean.b") == ("on" if on else "off")


def rule(action: str) -> dict:
    return {"alias": "A drives B", "mode": "single", "conditions": [],
            "triggers": [{"trigger": "state", "entity_id": "input_boolean.a", "to": "on"}],
            "actions": [{"action": "input_boolean." + action, "target": {"entity_id": "input_boolean.b"}}]}


def writing(home: Home, core: Core) -> None:
    step("агент пише автоматизацію")
    r = core.agent("ha_config_save", kind="automation", config={**rule("turn_on"), "triggers": [{"trigger": "no_such_thing"}]})
    need(r.get("status") == "error", "негодящий текст мав не пройти", r)
    r = core.agent("ha_config_save", kind="automation", config=rule("turn_on"))
    need(r.get("status") == "approval_required", "запис мав чекати на дозвіл", r)
    time.sleep(3)
    need(not home.rules(), "автоматизація з'явилась без дозволу")
    d = core.api("POST", "/approvals/" + r["approval_id"], {"approve": True})["decided"]
    need(d.get("state") == "done", "дозволено, але не записалось", d)
    need(len(home.rules()) == 1, "автоматизації після дозволу немає", home.rules())
    cid = home.rules()[0]
    need(works(home, True), "автоматизація записана, але не працює")

    step("зміна, повернення, видалення")
    core.approved("ha_config_save", kind="automation", id=cid, config=rule("turn_off"))
    need(works(home, False), "після зміни працює старий текст")
    last = core.api("GET", "/ha/changes")["items"][0]
    undo = core.api("GET", "/ha/changes?id=" + urllib.parse.quote(last["id"]))["undo"]
    need(undo and not undo["delete"], "повернути зміну нема як", undo)
    core.api("POST", "/ha/changes/restore", {"id": last["id"], "base": undo["base"]})
    need(works(home, True), "після повернення працює не попередній текст")
    core.approved("ha_config_delete", kind="automation", id=cid)
    need(home.config(cid) is None, "видалену автоматизацію Home Assistant досі має")
    wait("видалена автоматизація зникла", lambda: not home.rules(), 10)
    need(not works(home, True), "видалена автоматизація досі працює")
    last = core.api("GET", "/ha/changes")["items"][0]
    undo = core.api("GET", "/ha/changes?id=" + urllib.parse.quote(last["id"]))["undo"]
    need(undo, "видалене повернути нема як", last)
    core.api("POST", "/ha/changes/restore", {"id": last["id"], "base": undo["base"]})
    need(works(home, True), "повернена після видалення автоматизація не працює")


def heartbeat(home: Home, core: Core) -> None:
    step("серцебиття")
    core.api("POST", "/setup", {"action": "heartbeat", "params": {"lang": "en"}})
    got = next(s for s in core.api("GET", "/setup")["steps"] if s["id"] == "heartbeat")
    need(got["state"] == "done", "крок майстра не завершено", got)
    need(home.state("sensor.mozok_state") == "running", "сигнал не дійшов", home.state("sensor.mozok_state"))

    step("Mozok убито: чекаємо попередження")
    core.kill()
    since = time.time()
    text = wait("попередження в Home Assistant", home.told, 600, 5)
    took = time.time() - since
    need("not reported" in text, "попередження з іншим текстом", text)
    need(took > 200, f"зарано: за {took:.0f} с")
    step(f"  попередив за {took:.0f} с")

    core.start()
    wait("попередження зникло: Mozok знову працює", lambda: not home.told(), 180, 3)
    need(home.state("sensor.mozok_state") == "running", "після повернення сигналу немає")

    step("свідомий вихід тривоги не здіймає")
    core.api("POST", "/shutdown", {"deliberate": True})
    core.proc.wait(60)
    need(home.state("sensor.mozok_state") == "stopped", "прощання не дійшло", home.state("sensor.mozok_state"))
    time.sleep(420)                       # довше, ніж чекала тривога
    need(not home.told(), "тривога після свідомого виходу", home.told())


def run(url: str) -> None:
    home = Home(url)
    step("перший запуск Home Assistant")
    home.begin()
    for name in ("a", "b"):
        need(home.ws({"type": "input_boolean/create", "name": name}), f"помічника {name} не створено")
    core = Core(pathlib.Path(tempfile.mkdtemp(prefix="mozok-real-home-")) / "data")
    try:
        core.start()
        step("під'єднання")
        d = core.api("POST", "/home", {"url": home.url, "token": "wrong"}, 400)
        need("токен" in d["error"] or "token" in d["error"], "про негодящий токен сказано не те", d)
        core.api("POST", "/home", {"url": home.url, "token": home.token})
        got = next(s for s in core.api("GET", "/setup")["steps"] if s["id"] == "home")
        need(got["state"] == "done", "крок «Home Assistant» не завершено", got)
        need("input_boolean.a" in json.dumps(core.agent("ha_states", search="input_boolean")), "агент не бачить сутностей")
        writing(home, core)
        heartbeat(home, core)
        step("усе гаразд")
    except Exception:                     # noqa: BLE001 — що завгодно: журнал ядра пояснить
        for f in sorted((core.data / "logs").glob("*.log")):
            print(f"--- {f.name}\n" + "\n".join(f.read_text(encoding="utf-8", errors="replace").splitlines()[-60:]))
        raise
    finally:
        core.kill()


def as_core() -> None:
    """Усередині процесу ядра: сховище паролів — файл поруч із даними, щоб вхід пережив перезапуск."""
    import keyring
    import keyring.backend
    path = pathlib.Path(os.environ["MOZOK_DATA"]) / "vault.json"

    class File(keyring.backend.KeyringBackend):
        priority = 1

        def _all(self) -> dict:
            return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

        def get_password(self, service, username):
            return self._all().get(f"{service}/{username}")

        def set_password(self, service, username, password):
            path.write_text(json.dumps({**self._all(), f"{service}/{username}": password}), encoding="utf-8")

        def delete_password(self, service, username):
            path.write_text(json.dumps({k: v for k, v in self._all().items() if k != f"{service}/{username}"}), encoding="utf-8")

    keyring.set_keyring(File())
    from aihome_cc.__main__ import main as core_main
    core_main([])


if __name__ == "__main__":
    if not os.environ.get("GITHUB_ACTIONS"):
        sys.exit("Лише для одноразового Home Assistant у CI.")
    if sys.argv[1:] == ["--core"]:
        as_core()
    else:
        try:
            run(sys.argv[1])
        except Failed as e:
            sys.exit(f"ПРОВАЛ: {e}")
