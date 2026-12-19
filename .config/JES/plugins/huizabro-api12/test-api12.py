#!/usr/bin/env python3
"""Synthetic API 1.2 test. No system devices or real app actions."""
import argparse
from base64 import b64encode
import json
import os
from pathlib import Path
import selectors
import signal
import socket
import stat
import sys
import tempfile
from uuid import uuid4

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--read-only", action="store_true", help="publish without input socket")
args = p.parse_args()
uid = json.loads(Path(__file__).with_name("manifest.json").read_text())["uuid"]
state = Path(os.environ.get("XDG_STATE_HOME", ""))
if not state.is_absolute():
    state = Path.home() / ".local/state"
feed = state / "JES/plugin-bar"
feed.mkdir(parents=True, mode=0o700, exist_ok=True)
snapshot = feed / f"{uid}.json"
visible, menu, count, last = True, False, 7, "Событий пока нет"
osd = None
wrote = False

def badge(rgb):
    return {"width": 12, "height": 12,
            "rgba": b64encode(bytes((*rgb, 255)) * 144).decode("ascii")}

def rows():
    if menu:
        return [{"id": "back", "label": "Назад", "icon": "‹", "actions": ["click"]},
                {"id": "demo", "label": "Тестовый пункт", "actions": ["click"]}]
    return [{"id": "counter", "label": f"Счётчик: {count}",
             "icon": badge((240, 126, 62)),
             "actions": ["click", "right_click", "middle_click", "scroll"]},
            {"id": "readonly", "label": "Строка без действий", "icon": "·"}]

def publish():
    global wrote
    payload = {"widgets": {
        "popup-demo": {"text": "API 1.2", "visible": visible, "popup": {
            "title": "Huizabro 1.2", "lines": [last], "items": rows()}},
        "live-demo": {"text": str(count), "icon": "󰕓", "visible": True},
    }}
    if osd is not None:
        payload["osd_event"] = osd
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    if len(data) > 16 * 1024:
        raise ValueError("snapshot exceeds JES limit")
    with tempfile.NamedTemporaryFile(dir=feed, delete=False) as out:
        temporary = Path(out.name)
        out.write(data)
    try:
        temporary.replace(snapshot)
        wrote = True
    finally:
        temporary.unlink(missing_ok=True)

def accept(event):
    global menu, count, last
    if not visible or not isinstance(event, dict) or type(event.get("api")) is not int:
        return
    if event["api"] != 1 or event.get("widget") != "popup-demo":
        return
    item, action, delta = (event.get(k) for k in ("item", "action", "delta"))
    if not isinstance(item, str) or not isinstance(action, str) or type(delta) is not int:
        return
    row = next((r for r in rows() if r["id"] == item), {})
    if action not in row.get("actions", []) or (action == "scroll" and not 0 < abs(delta) <= 120) or (action != "scroll" and delta):
        return
    if item == "counter":
        if action == "right_click": menu = True
        elif action == "middle_click": count = 0
        elif action == "click": count = min(99, count + 1)
        elif action == "scroll": count = max(0, min(99, count + (1 if delta > 0 else -1)))
    elif item == "back": menu = False
    last = f"{item}: {action}" + (f" ({delta:+})" if delta else "")
    print(json.dumps(event), flush=True)
    publish()

def command(line):
    global visible, menu, osd
    cmd = line.strip()
    if cmd == "quit":
        return False
    if cmd == "hide":
        visible, menu = False, False
    elif cmd == "show":
        visible = True
    elif cmd == "osd":
        osd = {"id": f"hua-{uuid4().hex}", "text": "Кейс открыт · 70%"}
    elif cmd == "osd-legacy":
        osd = {"id": f"hua-{uuid4().hex}", "title": "Huizabro 1.2", "body": "Тест прежнего формата"}
    elif cmd.startswith("level "):
        raw = cmd.split(maxsplit=1)[1]
        if not raw.isascii() or not raw.isdecimal() or len(raw)>3 or not 0 <= int(raw) <= 100:
            print("level: expected an integer 0..100", flush=True)
            return True
        osd = {"id": f"hua-{uuid4().hex}", "value": int(raw)}
    elif cmd == "repeat" and osd is not None:
        pass
    else:
        print("Commands: osd | level 70 | osd-legacy | repeat | hide | show | quit", flush=True)
        return True
    publish()
    return True

def stop(*_):
    raise KeyboardInterrupt

runtime = Path(os.environ["XDG_RUNTIME_DIR"])
if not runtime.is_absolute():
    raise SystemExit("XDG_RUNTIME_DIR must be absolute")
endpoint = runtime / "jes-plugin-popup-input" / f"{uid}.sock"
bound = False
lock = runtime / f"huizabro-{uid}.lock"
# Exclusive ownership protects this test's snapshot even in read-only mode.
lock.mkdir(mode=0o700)
signal.signal(signal.SIGTERM, stop)
try:
    with selectors.DefaultSelector() as sel, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
        if not args.read_only:
            endpoint.parent.mkdir(mode=0o700, exist_ok=True)
            meta = endpoint.parent.lstat()
            if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
                raise SystemExit("unsafe input directory")
            old = os.umask(0o177)
            try:
                receiver.bind(str(endpoint))
                bound = True
            finally:
                os.umask(old)
            endpoint.chmod(0o600)
            sel.register(receiver, selectors.EVENT_READ, "input")
        sel.register(sys.stdin, selectors.EVENT_READ, "stdin")
        publish()
        print("READY: osd | level 70 | osd-legacy | repeat | hide | show | quit", flush=True)
        buffer = b""
        running = True
        while running:
            for key, _ in sel.select():
                if key.data == "stdin":
                    data = os.read(sys.stdin.fileno(), 1024)
                    if not data:
                        running = False
                        break
                    buffer += data
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        if not command(line.decode("utf-8", "replace")):
                            running = False
                            break
                    if len(buffer) > 1024:
                        buffer = b""
                else:
                    try:
                        event = json.loads(receiver.recv(512))
                    except (UnicodeDecodeError, ValueError):
                        continue
                    accept(event)
except KeyboardInterrupt:
    pass
finally:
    if wrote:
        snapshot.unlink(missing_ok=True)
    if bound:
        endpoint.unlink(missing_ok=True)
    lock.rmdir()

