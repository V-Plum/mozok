"""Підставний Claude Code для тестів розмов: процес, у який тест сам кладе рядки потоку й читає, що йому надіслано."""
import json, queue, time

class Pipe:
    def __init__(self): self.q = queue.Queue(); self.closed = False
    def __iter__(self): return self
    def __next__(self):
        x = self.q.get()
        if x is None: raise StopIteration
        return x
    def put(self, o): self.q.put(json.dumps(o) + "\n" if not isinstance(o, str) else o)
    def end(self): self.q.put(None)

class Proc:
    def __init__(self, argv, cwd):
        self.argv, self.cwd, self.stdout, self.stderr, self.sent, self.code = argv, cwd, Pipe(), Pipe(), [], None
        self.stdin = self
    def write(self, s): self.sent.append(json.loads(s))
    def flush(self): pass
    def poll(self): return self.code
    def wait(self): 
        while self.code is None: time.sleep(0.01)
        return self.code
    def kill(self): self.code = -9; self.stdout.end(); self.stderr.end()
    def exit(self, code=0): self.code = code; self.stdout.end(); self.stderr.end()

procs = []
def spawn(argv, cwd):
    p = Proc(argv, cwd); procs.append(p); return p
def settle(cond, t=2.0):
    end = time.time() + t
    while time.time() < end and not cond(): time.sleep(0.01)
    return cond()
