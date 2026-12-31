"""Усі набори паралельно: `python tests/run_all.py [частина назви…]`. Код виходу 0 — усе зелене."""
import concurrent.futures as cf
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent


def run(p: pathlib.Path):
    t = time.time()
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", str(p)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=str(HERE.parent), timeout=300)
        out, code = (r.stdout + r.stderr).strip().splitlines(), r.returncode
    except subprocess.TimeoutExpired:
        out, code = ["понад 300 с"], 1
    return p.stem, code, out, time.time() - t


want = sys.argv[1:]
files = [p for p in sorted(HERE.glob("test_*.py")) if not want or any(w in p.stem for w in want)]
bad = 0
with cf.ThreadPoolExecutor(8) as ex:
    for name, code, out, took in ex.map(run, files):
        last = next((x for x in reversed(out) if " ok, " in x), out[-1] if out else "?")
        failed = code != 0 or ", 0 fail" not in last
        bad += failed
        print(f"{'FAIL' if failed else 'skip' if last.startswith('0 ok') else 'ok  '} {name:24} {last}  ({took:.0f} с)")
        if failed:
            print("\n".join("      " + x for x in out if "FAIL" in x or "Error" in x or "Traceback" in x or 'tests' in x and "File" in x or x == out[-1])[:3000])
sys.exit(1 if bad else 0)
