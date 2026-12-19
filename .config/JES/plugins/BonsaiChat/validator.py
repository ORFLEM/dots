import sys, os, io, json, shutil, subprocess, builtins, contextlib, socket, types, signal
from pathlib import Path

_priv = types.ModuleType("_vpriv")
sys.modules["_vpriv"] = _priv
_priv.ORIGINALS = []
_priv.real_import = builtins.__import__
_priv.real_settrace = sys.settrace

def rec(path, mode="r"):
    try: records.append({"path": str(path), "mode": mode})
    except: pass

class FakeFile(io.StringIO):
    def __init__(self): super().__init__("")
    def __enter__(self): return self
    def __exit__(self, *args): return False

class DummyPopen:
    def read(self): return ""
    def readline(self): return ""
    def close(self): pass
    def wait(self): return 0
    def poll(self): return 0
    def __enter__(self): return self
    def __exit__(self, *args): return False

class DummyResult:
    returncode = 0; stdout = ""; stderr = ""
    def check_returncode(self): pass

def fake_open(file, mode="r", *args, **kwargs):
    rec(file, mode if isinstance(mode, str) else "r")
    return FakeFile()

def fake_subprocess(*args, **kwargs):
    rec("subprocess_call", "w")
    return DummyResult()

def _blocked_socket(*a, **k): raise OSError("сеть запрещена")

class _BlockedSocket:
    def __init__(self, *a, **k): pass
    def connect(self, *a, **k): raise OSError("сеть запрещена")
    def connect_ex(self, *a, **k): raise OSError("сеть запрещена")
    def __getattr__(self, name): raise OSError("сеть запрещена")

class _BlockedSocketFactory:
    def __init__(self, *a, **k): self._s = _BlockedSocket()
    def __getattr__(self, name): return getattr(self._s, name)

def fake_import(name, *args, **kwargs):
    blocked = ("ctypes", "_ctypes", "cffi", "importlib", "signal", "pty", "_posixsubprocess")
    if any(name == b or name.startswith(b + ".") for b in blocked): raise ImportError(f"Импорт {name} запрещён")
    return _priv.real_import(name, *args, **kwargs)

def _swap(obj, name, value):
    _priv.ORIGINALS.append((obj, name, getattr(obj, name)))
    setattr(obj, name, value)

def _patch():
    _swap(builtins, "open", fake_open)
    _swap(builtins, "__import__", fake_import)
    _swap(sys, "settrace", lambda *a, **k: None)
    _swap(os, "_exit", lambda code=0: rec("exit", "w"))
    _swap(sys, "exit", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("exit blocked")))
    for name in ("remove", "unlink", "rmdir", "mkdir", "makedirs"): _swap(os, name, lambda path, *a, **k: rec(path, "w"))
    for name in ("rename", "replace"): _swap(os, name, lambda src, dst, *a, **k: (rec(src, "w"), rec(dst, "w")))
    _swap(os, "system", lambda *a, **k: (rec("subprocess_call", "w"), 0)[1])
    _swap(os, "popen", lambda *a, **k: (rec("subprocess_call", "w"), DummyPopen())[1])
    _swap(shutil, "rmtree", lambda path, *a, **k: rec(path, "w"))
    _swap(shutil, "copy", lambda s, d, *a, **k: (rec(s, "r"), rec(d, "w")))
    _swap(shutil, "copy2", lambda s, d, *a, **k: (rec(s, "r"), rec(d, "w")))
    _swap(shutil, "copyfile", lambda s, d, *a, **k: (rec(s, "r"), rec(d, "w")))
    _swap(shutil, "move", lambda s, d, *a, **k: (rec(s, "w"), rec(d, "w")))
    _swap(subprocess, "run", fake_subprocess)
    _swap(subprocess, "call", lambda *a, **k: 0)
    _swap(subprocess, "check_call", lambda *a, **k: 0)
    _swap(subprocess, "check_output", lambda *a, **k: "")
    _swap(subprocess, "Popen", lambda *a, **k: (rec("subprocess_call", "w"), DummyPopen())[1])
    _swap(Path, "open", lambda self, mode="r", *a, **k: fake_open(self, mode))
    _swap(Path, "read_text", lambda self, *a, **k: "")
    _swap(Path, "read_bytes", lambda self, *a, **k: b"")
    _swap(Path, "write_text", lambda self, data="", *a, **k: (rec(self, "w"), len(data))[1])
    _swap(Path, "write_bytes", lambda self, data=b"", *a, **k: (rec(self, "w"), len(data))[1])
    _swap(Path, "unlink", lambda self, *a, **k: rec(self, "w"))
    _swap(Path, "mkdir", lambda self, *a, **k: rec(self, "w"))
    _swap(Path, "rmdir", lambda self, *a, **k: rec(self, "w"))
    _swap(Path, "touch", lambda self, *a, **k: rec(self, "w"))
    _swap(Path, "rename", lambda self, target, *a, **k: (rec(self, "w"), rec(target, "w")))
    _swap(Path, "replace", lambda self, target, *a, **k: (rec(self, "w"), rec(target, "w")))
    _swap(socket, "create_connection", _blocked_socket)
    _swap(socket, "socket", _BlockedSocketFactory)

def _restore():
    while _priv.ORIGINALS:
        obj, name, orig = _priv.ORIGINALS.pop()
        setattr(obj, name, orig)

def _limiter(frame, event, arg):
    if event == "line":
        _limiter.n += 1
        if _limiter.n > 100000: raise TimeoutError("превышен лимит исполнения")
    return _limiter
_limiter.n = 0

def _alarm_handler(signum, frame): raise TimeoutError("таймаут валидации (2 сек)")

def analyze(code):
    global records
    records = []
    compiled = compile(code, "<agent>", "exec")
    _patch()
    try:
        _limiter.n = 0
        sys.settrace(_limiter)
        signal.signal(signal.SIGALRM, _alarm_handler)
        signal.alarm(2)
        
        # ФИКС: подмена stdin, чтобы input() не падал при валидации
        old_stdin = sys.stdin
        sys.stdin = io.StringIO("test_input\n")
        
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                exec(compiled, {"__name__": "__main__"})
        finally:
            sys.stdin = old_stdin
            signal.alarm(0)
            _priv.real_settrace(None)
    finally:
        _restore()
    return list(records)

def main():
    code = sys.stdin.read()
    try:
        result = analyze(code)
        print(json.dumps({"records": result}, ensure_ascii=False))
    except (TimeoutError, Exception) as e:
        print(json.dumps({"error": str(e), "records": records}, ensure_ascii=False))

if __name__ == "__main__":
    main()
