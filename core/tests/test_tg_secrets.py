"""Чи впізнаємо секрет у запиті агента, перш ніж він піде до Telegram (AH-305): хибна тривога теж шкодить — звичайне має проходити."""
import time
import _env  # noqa: F401 — ізольована тека даних
from aihome_cc import tg_secrets as t

good = fail = 0
def check(name, cond):
    global good, fail
    if cond: good += 1
    else: fail += 1; print("FAIL", name)

# Вигадані значення; назви складено з частин, щоб сам тест не виглядав файлом із секретами.
V, P, E = "hunter2" + "xq", "pass" + "word", "." + "env"
ok=[{"command":c} for c in ("ls","git status","git commit -m 'AH-1 Fix token refresh'","curl -H \"Authorization: Bearer $HA_TOKEN\" http://x/api","TOKEN=$(cat file) && echo done","pip install -r requirements.txt","python -m pytest tests/test_token_refresh.py","docker run -e DB_PASSWORD=$DB_PASSWORD img","grep -rn password src","echo $PATH > out.txt","git log --oneline > /dev/null 2>&1","export API_KEY=${API_KEY}","gh auth status","$env:TOKEN | Out-Null","rg 'token' --glob '*.py'","docker login -u me --password-stdin","rm -rf build dist","ssh host 'uptime'","npm run build -- --mode=prod")]
ok+=[{"projectKey":"AH"},{"issueIdOrKey":"AH-305"},{"max_tokens":4096},{"tokens":5},{"page_token":"","limit":10},{"next_page_token":"abc123DEF"},{"key":P,"path":"src"},{"pattern":"token","glob":"*.py"},
 {"cloudId":"3f2504e0-4f89-11d3-9a0c-0305e82c3301","summary":"Password field is too narrow","description":"The password field in the form is cut"},
 {"file_path":"src/tokenizer.py","old_string":"a","new_string":"b"},{"file_path":"tests/test_token_refresh.py","old_string":"a","new_string":"def test_x():\n    assert 1"},{"file_path":"aihome_cc/tg_secrets.py","content":"x = 1"},{"file_path":"docs/secrets.md","content":"How to keep them"},
 {"file_path":"a.py","old_string":"x","new_string":"token = get_token()\nif not password:\n    return None"},{"file_path":"i18n.py","old_string":"x","new_string":'"Пароль": "Password",\n"Токен": "Token",'},
 {"entity_id":"light.office","brightness":120},{"path":".env"},{"file_path":".env.example","content":"PORT=80"},{"questions":[{"question":"Яким способом зберігати пароль?","options":[{"label":"У сховищі Windows","description":"надійно"}]}]},{"plan":"1. Додати поле для пароля\n2. Перевірити токен оновлення"},{"id":"kitchen","password_policy":"strong"},{"tokenizer":"bpe"}]
bad=[{"env":[{"name":"DB_"+P.upper(),"value":V}]},{"env":[{"value":V,"key":"DB_"+P.upper()}]},{P+"s":[V]},{"args":["login","--"+P,V]},{"a":{P:{"main":[V]}}},{"content":f"| Хто | Пароль |\n|---|---|\n| я | {V} |"},{"command":f"curl\t-u\tadmin:{V}\thttp://x"},
 {"file_path":"C:/x/secrets.yaml","new_string":V},{"file_path":"C:/x/"+E+".local","content":V},{"path":"C:/x/"+E,"content":V},{"command":f"echo {V} > {E}"},{"command":f"echo {V} >> 'conf/{E}'"},{"variable":{"name":"DB_"+P.upper()},"value":V},
 {"command":f"echo {V} | sudo -S ls"},{"command":f"redis-cli -h x -a {V} ping"},{"command":f"openssl enc -aes-256-cbc -k {V} -in a"},{"command":f"$x = ConvertTo-SecureString '{V}' -AsPlainText -Force"},{"command":f"export {P.upper()}={V}"},{"command":f"DB_{P.upper()}='{V}' ./run"},
 {"api_key":"abc"},{"apiKey":V},{"pin":4821},{"headers":{"Authorization":"Bearer abc"+V}},{"command":f"curl -H 'Authorization: Bearer {V}Z9' http://x"},{"command":f"mysql -u root -p{V} db"},{"command":f"TOKEN=$(echo {V})"},{"command":f"net use x: \\\\a\\b /user:me {V}"},{"text":f"пароль від роутера {V}"},{"command":f"tee secrets.json <<< {V}"},{"command":f"set-content -Path token.txt {V}"},{"x":"sk-"+"a1B2"*6},{"command":f"git clone https://me:{V}@github.com/a/b"}]

ok += [{"file_path": "a.ts", "old_string": "x", "new_string": c} for c in ("self.token = token", "password: props.password,", "apiKey: process.env.API_KEY,", "token = self._conf['token']", 'token = os.environ["HA_TOKEN"]', "const token = await vault.get(name);",
        "if (token === undefined) return;", 'password := r.FormValue("password")', "Authorization: `Bearer ${token}`", '"passwordLabel": "Enter your password"', 'raise ValueError("password: must not be empty")', "--token-color: #ff00aa;", "this.secret = opts?.secret;",
        "def f(token: str, password: str | None = None) -> None:", "token: Annotated[str, Field()]")]
ok += [{"title": "Password field too narrow", "text": "The field is cut"}, {"title": "AH-305 Token refresh", "data": {"a": "b"}}, {"name": "Token Ring", "text": "a network"}, {"include_tokens": "yes"}, {"secretary": "Olena"}, {"path": "tests/test_token.py", "text": "x = 1"}, {"file_path": "C:/x/id_rsa.pub", "content": "ssh"}]
ok += [{"file_path": "a.md", "content": "Токен: брати зі сховища"}, {"plan": "1. Пароль: зберігається у сховищі Windows"}]
bad += [{"content": f"{P}: monkey"}, {"command": f"mysql --{P}=whiskey"}, {"command": f"{P.upper()}=sunny.garden ./run"}, {"file_path": "a.yaml", "old_string": "x", "new_string": f"{P}: correct.horse.battery"}, {"command": f"echo '{P}: in the garden'"},
        {"file_path": "a.py", "old_string": "x", "new_string": f'{P} = "monkey"'}, {"op": "replace", "path": "/mqtt/" + P, "value": V}, {"path": "mqtt." + P, "value": V}, {"name": "DB_" + P.upper(), "content": V}, {"key": "mqtt_" + P, "text": V}, {"name": P.title(), "selector": "#" + P, "text": V}]
bad += [{"xml": f"<{P}>{V}</{P}>"}, {"xml": f"<db{P.title()}>{V}</db{P.title()}>"}, {"file_path": "C:/x/ssh/id_ed25519_my_agent", "content": V}, {"file_path": "/x/id_rsa_work", "content": V}, {"element": "Password field", "ref": "e12", "text": V}, {"selector": "#" + P, "text": V}, {"selector": f"input[name={P}]", "value": V},
        {"path": ["wifi", P], "value": V}, {"field": P, "new": V}, {"setting": P, "value": V}, {"command": f"login --{P} '$a{V}'"}, {"code": f"user.set_{P}('{V}')"}, {"code": f'set{P.title()}("{V}")'}, {"code": f"client.username_pw_set('mqtt', '{V}')"}, {"command": f"mosquitto_pub -h x -P {V} -t a"}, {"command": f"docker login -u me -p {V}"},
        {"command": f"net user admin {V}"}, {"command": f"schtasks /create /rp {V}"}, {"file_path": "C:/x/secrets.yaml.bak", "content": V}, {"files": [{"path": "a/" + E, "content": V}]}, {"content": f"cfg['{P}'] = '{V}'"}, {"content": f"{P}: {V}"}, {"content": f"{P} = \"{V}\""}, {"content": f"{P}: my.{V}"}]
for x in ok: check(f"ordinary, must pass: {x}", not t.holds_secret(x))
for x in bad: check(f"a secret, must be caught: {str(x).replace(V, 'V')}", t.holds_secret(x))
check("an exact value the core knows is found anywhere", t.holds_secret({"x": "aa відомийключ bb"}, ["відомийключ"]) and not t.holds_secret({"x": "aa bb"}, ["відомийключ"]))

# Текст пише агент: жоден не має затримати чергу повідомлень
N = t.MAX_RAW - 100
for name, key, part in (("curly", "x", "${"), ("paren", "x", "a("), ("quote", "x", "'•••"), ("echo", "command", "echo "), ("echo pipe", "command", "echo a|"), ("openssl", "command", "openssl "), ("redis", "command", "redis-cli "),
                        ("securestring", "command", "ConvertTo-SecureString "), ("tee", "command", "tee -a "), ("redirect", "command", ">"), ("block", "x", "if a\n"), ("bearer", "x", "bearer "), ("colons", "x", ":")):
    a = time.perf_counter(); t.holds_secret({key: part * (N // (len(part) + part.count("\n")))}); check(f"a hostile text is checked quickly: {name}", time.perf_counter() - a < 3)
for part in ("secrets.", "token_", "a-"):
    a = time.perf_counter(); t.holds_secret({"path": part * (N // len(part)), "content": "x"}); check(f"…a path: {part}", time.perf_counter() - a < 3)
def big(x):
    try: t.holds_secret(x)
    except t.TooBig: return True
check("more than a message can hold is not checked at all: it says so", big({"x": "a" * (t.MAX_RAW + 1)}) and big({"k" * 5000: [0] * 2000}))
print(f"{good} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
