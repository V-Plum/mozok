"""Що з визначення сервера MCP бачить вікно: значень секретів там не має бути, хоч би як їх записали."""
import _env  # noqa: F401
from aihome_cc.mcp_safe import safe_args, safe_target, safe_url

ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

HIDE = {"docker": ["run", "-i", "-e", "GITHUB_PAT=S3CRET", "ghcr.io/x/y"], "docker, one word": ["--env=MODE=S3CRET"], "mcp-remote": ["mcp-remote", "https://x.example.com", "--header", "Authorization: Bearer S3CRET"],
        "header, one word": ["--header=X-Mine: S3CRET"], "any header": ["-H", "X-Mine:S3CRET"], "a bare pair": ["API_KEY=S3CRET"], "a short flag": ["--key", "S3CRET"], "flag=value": ["--api-key=S3CRET"],
        "after a flag that takes nothing": ["--no-auth", "--token", "S3CRET"], "an address": ["postgres://me:S3CRET@db/x"], "an address in a flag": ["--url=https://x.example.com/?k=S3CRET"],
        "a bare header": ["Authorization: S3CRET"], "a known kind of key": ["ghp_S3CRET"], "in a flag nobody knows": ["--x=sk-S3CRET"], "JSON": ['{"token": "S3CRET"}'], "a cookie": ["--cookie", "S3CRET"],
        "a key that starts with a dash": ["--token", "-AbS3CRET"], "a login pair": ["-u", "me:S3CRET"], "-p": ["-p", "S3CRET"], "a fragment": ["https://x.example.com/#access_token=S3CRET"],
        "a password with a slash": ["postgres://me:a/S3CRET@db/x"], "a password with @": ["postgres://me:a@S3CRET@db/x"]}
WHOLE = {"cmd /c": ["/c", "npx -y foo --token S3CRET"], "set": ["/c", "set API_KEY=S3CRET&& npx foo"], "sh -c": ["-c", "exec npx foo --api-key=S3CRET"], "a connection string": ["Server=db;User=sa;Password=S3CRET;"],
         "libpq": ["host=x password=S3CRET dbname=y"], "a quoted value": ["--password", "my S3CRET pass"], "a quoted variable": ["-e", "NOTE=a S3CRET b"]}
for name, args in WHOLE.items():
    check(name, "S3CRET" not in " ".join(safe_args(args)))
    check(name + ", glued in quotes", "S3CRET" not in safe_target(" ".join(f'"{a}"' if " " in a or ";" in a else a for a in args)))
for name, args in HIDE.items():
    check(name, "S3CRET" not in " ".join(safe_args(args)) and len(safe_args(args)) == len(args))
    check(name + ", glued", "S3CRET" not in safe_target(" ".join(args)))
SHOW = ["-y", "@scope/server@1.2", "--port", "8080", "--mode=fast", "C:\\Tools\\srv.js", "run", "-i", "--rm", "--name=x", "https://x.example.com/mcp", "-p", "8080:80", "https://x.example.com:8443/a", "a sentence with spaces", "-e", "API_KEY"]
check("ordinary arguments stay as they are", safe_args(SHOW) == SHOW)
check("the name stays, the value does not", safe_args(["-e", "A_TOKEN=1", "--header", "Authorization: Bearer 1"]) == ["-e", "A_TOKEN=***", "--header", "Authorization: ***"])
check("quotes in a glued line", "S3CRET" not in safe_target('npx mcp-remote u --header "Authorization: Bearer S3CRET" x'))
check("address", safe_url("https://u:p@x.example.com/a?k=v&n=1") == "https://***@x.example.com/a?k=***&n=***")
print(f"{ok} ok, {fail} fail")
raise SystemExit(1 if fail else 0)
