"""Поточний екран сесії з pty.raw (через емулятор pyte) — щоб подивитись, що вона показує."""
import pathlib, sys
import pyte
screen = pyte.Screen(140, 40)
stream = pyte.Stream(screen)
stream.feed(pathlib.Path(sys.argv[1], "pty.raw").read_text(encoding="utf-8", errors="replace"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
print("\n".join(l.rstrip() for l in screen.display if l.strip()))
