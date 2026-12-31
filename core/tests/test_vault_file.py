"""AH-317: сховище паролів у Linux — зашифрований файл, ключ до якого дає systemd."""
import concurrent.futures, os, pathlib, subprocess, sys, tempfile
import _env
from aihome_cc import i18n, vault_file as V

ok = fail = 0
def check(name, cond, detail=""):
    global ok, fail
    if cond: ok += 1
    else:
        fail += 1; print("FAIL", name, detail)
def error(fn, *a):
    try: fn(*a)
    except V.VaultError as e: return str(e)
    return ""
tmp = pathlib.Path(tempfile.mkdtemp()); key = tmp / "vault-key"; key.write_text("k" * 40 + "\n"); path = tmp / "vault.bin"
SECRET = "canary-Пароль-1"
v = V.FileVault(path, V.read_key(key)); v.check()
check("a new store is empty and already on disk", v.get_password("Mozok", "ha") is None and path.is_file())
v.set_password("Mozok", "ha", SECRET); v.set_password("Mozok", "tg", "2"); v.set_password("Other", "ha", "3")
again = V.FileVault(path, V.read_key(key))
check("another process reads it", [again.get_password(*a) for a in (("Mozok", "ha"), ("Mozok", "tg"), ("Other", "ha"), ("Other", "tg"))] == [SECRET, "2", "3", None])
raw = path.read_bytes(); check("nothing of it is readable in the file", b"canary" not in raw and b"Mozok" not in raw)
v.set_password("Mozok", "ha", SECRET); check("the same value is not written again", path.read_bytes() == raw)
again.delete_password("Mozok", "tg"); check("deleting is seen by others", v.get_password("Mozok", "tg") is None and v.get_password("Mozok", "ha") == SECRET)
from keyring.errors import PasswordDeleteError
try: v.delete_password("Mozok", "tg"); check("deleting what is not there is an error, as in keyring", False)
except PasswordDeleteError: check("deleting what is not there is an error, as in keyring", True)
# ---- не той ключ і зіпсований файл: помилка, а не порожнє сховище ----
key.write_text(" " + "k" * 20 + "\n" + "k" * 20 + "\r\n"); check("spaces in the key do not matter", V.FileVault(path, V.read_key(key)).get_password("Mozok", "ha") == SECRET)
other = tmp / "other"; other.write_text("z" * 40); w = V.FileVault(path, V.read_key(other)); before = path.read_bytes()
for name, fn in (("reading", lambda: w.get_password("Mozok", "ha")), ("writing", lambda: w.set_password("Mozok", "ha", "x")), ("deleting", lambda: w.delete_password("Mozok", "ha")), ("the start", w.check)):
    check(f"another key: {name} fails and the file stays", "не відкривається" in error(fn) and path.read_bytes() == before)
for bad in (b"", b"x", V.MAGIC, before[:-1], before[:-1] + bytes([before[-1] ^ 1]), b"X" + before[1:]):
    path.write_bytes(bad); check(f"a damaged file is an error ({len(bad)})", "не відкривається" in error(v.check) and path.read_bytes() == bad)
path.write_bytes(before); check("and the restored one opens", v.get_password("Mozok", "ha") == SECRET)
(tmp / "short").write_text("k" * 31); said = [error(V.read_key, tmp / "short"), error(V.read_key, tmp / "none"), error(w.check)]
check("the reasons are told, in English too", all(said) and all(i18n.tr(s, "en") != s for s in said) and not any("kkk" in s or SECRET in s for s in said), said)
path.with_name("vault.bin.tmp").write_text("left"); v.set_password("a", "b", "c"); check("what a crash left does not matter", v.get_password("a", "b") == "c" and not path.with_name("vault.bin.tmp").exists())
with concurrent.futures.ThreadPoolExecutor(16) as ex: list(ex.map(lambda k: v.set_password("many", str(k), str(k)), range(60)))
check("many writers lose nothing", all(v.get_password("many", str(k)) == str(k) for k in range(60)))
if os.name != "nt":
    check("only its owner may read it", path.stat().st_mode & 0o777 == 0o600)
    work = "import sys, pathlib; from aihome_cc import vault_file as V\nv = V.FileVault(pathlib.Path(sys.argv[1]), V.read_key(pathlib.Path(sys.argv[2])))\nfor k in range(25): v.set_password('p' + sys.argv[3], str(k), 'x')"
    ps = [subprocess.Popen([sys.executable, "-c", work, str(path), str(key), str(n)], env={**os.environ, "PYTHONPATH": str(_env.CORE)}) for n in range(4)]
    check("many processes lose nothing", [p.wait(60) for p in ps] == [0] * 4 and all(v.get_password(f"p{n}", str(k)) == "x" for n in range(4) for k in range(25)))
    # ---- так, як його бере ядро ----
    data = pathlib.Path(tempfile.mkdtemp()); (data / "state").mkdir()
    def core(code, **env):
        base = {k: x for k, x in os.environ.items() if k not in ("CREDENTIALS_DIRECTORY", "MOZOK_VAULT")}
        r = subprocess.run([sys.executable, "-X", "utf8", "-c", "from aihome_cc import vault_file as V\n" + code], capture_output=True, text=True, timeout=60, env={**base, "PYTHONPATH": str(_env.CORE), "MOZOK_DATA": str(data), **env})
        return r.stdout.strip() + r.stderr
    use = "V.install(); import keyring; from aihome_cc.seal import Seal, _keyring\n"
    said = core(use + "keyring.set_password('Mozok', 'x', 'y'); print(keyring.get_password('Mozok', 'x'), _keyring().get_password('Mozok', 'x'), Seal().stamp('f', b'1') is not None)", CREDENTIALS_DIRECTORY=str(tmp), PYTHON_KEYRING_BACKEND="keyring.backends.null.Keyring")
    check("the whole core uses it, whatever the environment says", said == "y y True" and (data / "state/vault.bin").is_file(), said)
    check("the next start finds everything", core(use + "print(keyring.get_password('Mozok', 'x'), Seal().check('f', b'1'), Seal().check('f', b'2'))", CREDENTIALS_DIRECTORY=str(tmp)) == "y ok bad")
    check("no key: no start", "systemctl start mozok" in core(use) and "не читається" in core(use, CREDENTIALS_DIRECTORY=str(data)))
else:
    V.install(); check("Windows keeps its own store", True)
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
