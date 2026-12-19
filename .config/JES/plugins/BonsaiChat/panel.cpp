#include "jes-native-panel.h"
#include <cerrno>
#include <fcntl.h>
#include <cstring>
#include <signal.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <unistd.h>

static constexpr auto bridge = R"JESBONSAI(
"""Bonsai worker UI adapter. Never opens chat history; the existing agent owns it."""
import hashlib
import http.client
import json
import os
import shutil
from pathlib import Path
import subprocess
import time
import sys


def key(kind, id_):
    return kind + "_" + hashlib.sha256(id_.encode()).hexdigest()[:28]


def clip(s, count):
    if not isinstance(s, str):
        return ""
    return s.encode()[:count].decode("utf-8", "ignore")


def call(path, body=None):
    connection = http.client.HTTPConnection("127.0.0.1", int(os.getenv("JES_BONSAI_FIXTURE_PORT", "8377")), timeout=2.2)
    try:
        connection.request("GET" if body is None else "POST", path,
                           body=json.dumps(body).encode() if body is not None else None,
                           headers={"Content-Type": "application/json"} if body is not None else {})
        r = connection.getresponse()
        data = r.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise RuntimeError("Ответ агента слишком большой")
        data = json.loads(data)
        if r.status != 200:
            raise RuntimeError(clip(data.get("error", "Агент отклонил действие"), 230))
        return data
    finally:
        connection.close()


def chunks(value, maximum=1000):
    if not isinstance(value, str): return
    data=value.encode()
    pos=0
    while pos < len(data):
        end=min(len(data),pos+maximum)
        while end < len(data) and data[end] & 0xC0 == 0x80:
            end -= 1
        yield data[pos:end].decode()
        pos=end


def page(action, prefix, total, size):
    suffix=action.removeprefix(prefix)
    return min(int(suffix) if suffix.isascii() and suffix.isdigit() and len(suffix)<8 else 0,
               max(0,(total-1)//size))


def as_rows(data, k):
    v = data.get(k)
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def row(text, action=None):
    r = {"text": clip(text, 360)}
    if action:
        r["action"] = action
    return r


def launch(req):
    directory = req.get("plugin_dir") or os.getenv("JES_NATIVE_PLUGIN_DIR")
    if not directory:
        # This process is the bridge; its parent is the exact JES host.
        argv = Path("/proc") / str(os.getppid()) / "cmdline"
        args = argv.read_bytes().split(b"\0")
        if len(args) > 3 and args[1] == b"--source":
            directory = os.fsdecode(args[2])
    if not directory or not Path(directory).is_absolute():
        raise RuntimeError("JES не передал путь к плагину")
    agent = Path(directory) / "jes-bonsai-agent.py"
    if not agent.is_file() or agent.is_symlink():
        raise RuntimeError("Не найден локальный скрипт агента")
    local_python = Path(directory) / "python-backend"
    python = os.getenv("JES_BONSAI_PYTHON") or (os.fspath(local_python) if local_python.is_file() else sys.executable)
    if not Path(python).is_absolute():
        raise RuntimeError("Укажи абсолютный JES_BONSAI_PYTHON с модулем requests")
    probe = subprocess.run([python, "-c", "import requests"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,timeout=4)
    if probe.returncode:
        raise RuntimeError("В Python агента отсутствует requests; укажи JES_BONSAI_PYTHON")
    if shutil.which("systemd-run") and shutil.which("systemctl"):
        if subprocess.run(["systemctl","--user","is-active","--quiet","jes-bonsai-agent.service"],
                          stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=4).returncode == 0:
            return
        proc=subprocess.run(["systemd-run","--user","--quiet","--collect","--unit=jes-bonsai-agent",
                             "--property=Type=exec","--property=WorkingDirectory="+directory,
                             "--setenv=PATH="+os.environ.get("PATH",""),python,os.fspath(agent)],
                            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=7)
        if proc.returncode:
            raise RuntimeError("Не удалось запустить jes-bonsai-agent.service")
    else:
        subprocess.Popen([python, os.fspath(agent)], cwd=directory, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)



def render(req):
    panel = req.get("panel")
    action = req.get("action", "")
    text = req.get("text", "")
    text = text if isinstance(text, str) and len(text.encode()) <= 4096 else ""
    if panel not in ("chat", "watch"):
        return {"rows":[row("Неизвестная вкладка")]}
    if action == "launch":
        try:
            call("/health")
        except OSError:
            try: launch(req)
            except (OSError, RuntimeError, subprocess.SubprocessError) as error: return {"rows":[row(str(error)), row("Запустить агент", "launch")]}
        return {"rows":[row("Подключаемся к Bonsai Chat…")], "refresh_ms":1200}
    try:
        state = call("/state" if panel == "chat" else "/watch")
    except (OSError, ValueError, RuntimeError):
        return {"rows":[row("Бэкенд Bonsai Chat недоступен."), row("Запустить агент","launch"), row("Обновить","refresh")],
                "refresh_ms": 1800}
    hints = as_rows(state,"pending_hints")
    hints = [h for h in hints if isinstance(h.get("id"),str)]
    error, preload, reset = "", None, False
    if panel == "chat":
        busy = bool(state.get("busy") or state.get("launching"))
        waiting = bool(state.get("waiting_for_input"))
        approval = state.get("approval")
        models = [m for m in as_rows(state,"available_models") if isinstance(m.get("id"),str)]
        try:
            post = None
            if (action == "send" or action.startswith("hs_")) and text.strip() and not busy and not waiting:
                hint = next((h for h in hints if key("hs",h["id"]) == action), None)
                if action == "send" or hint:
                    post = ("/send", dict(text=text, **({"hint_id":hint["id"]} if hint else {})))
                    reset = True
            elif action == "input" and text and waiting:
                post = ("/input", {"text":text}); reset = True
            elif action == "toggle_plan":
                post = ("/plan", {"on":not bool(state.get("planMode"))})
            elif action == "stop" and busy:
                post = ("/stop",{})
            elif action in ("allow","deny") and isinstance(approval,dict):
                post = ("/approve",{"allow":action=="allow"})
            else:
                for m in models:
                    if not m.get("available"): continue
                    if action == key("model",m["id"]) and not (busy or state.get("external")):
                        post = ("/model",{"id":m["id"]})
                    if action == key("review",m["id"]):
                        post = ("/hints/model",{"id":m["id"]})
                for h in hints:
                    if action == key("hf",h["id"]) and not busy and not waiting:
                        preload = (clip(h.get("draft") or h.get("message"),4096), key("hs",h["id"]))
                    if action == key("hd",h["id"]):
                        post = ("/hints/dismiss",{"id":h["id"]})
            if post:
                call(*post)
                state = call("/state")
        except (OSError, ValueError, RuntimeError) as exc:
            reset = False
            error = clip(str(exc),270) if isinstance(exc,RuntimeError) else "Не удалось подтвердить действие. Проверь состояние агента."
        busy = bool(state.get("busy") or state.get("launching"))
        waiting = bool(state.get("waiting_for_input"))
        approval = state.get("approval")
        plan = bool(state.get("planMode"))
        controls = [row("Модель: " + (state.get("modelName") or "AI") + " · контекст: " + str(state.get("context_tokens",0))),
                    row("План: " + ("вкл" if plan else "выкл"), "toggle_plan")]
        if error: controls.insert(0,row(error))
        if busy: controls.append(row("Остановить","stop"))
        if isinstance(approval,dict):
            controls += [row("Требуется подтверждение операции")]
            controls += [row(str(p)) for p in (approval.get("paths") or [])[:3]]
            controls += [row("Разрешить","allow"),row("Отклонить","deny")]
        listing = action.startswith(("models_", "reviews_", "hints_"))
        menu_items = []
        if action.startswith(("models_", "reviews_")):
            prefix = "models_" if action.startswith("models_") else "reviews_"
            modes = [m for m in models if m.get("available")]
            member_page = page(action,prefix,len(modes),14)
            for m in modes[member_page*14:(member_page+1)*14]:
                allowed = prefix == "reviews_" or not (busy or state.get("external"))
                menu_items.append(row(clip(m.get("name") or m["id"],260),
                                      key("model" if prefix=="models_" else "review",m["id"]) if allowed else None))
            if member_page>0: menu_items.append(row("← Предыдущие модели",prefix+str(member_page-1)))
            if (member_page+1)*14<len(modes): menu_items.append(row("Следующие модели →",prefix+str(member_page+1)))
        elif action.startswith("hints_"):
            hint_page=page(action,"hints_",len(hints),6)
            for h in hints[hint_page*6:(hint_page+1)*6]:
                menu_items += [row(clip(h.get("message"),260),key("hf",h["id"])),
                               row("Скрыть подсказку",key("hd",h["id"]))]
            if hint_page: menu_items.append(row("← Предыдущие подсказки","hints_"+str(hint_page-1)))
            if (hint_page+1)*6<len(hints): menu_items.append(row("Следующие подсказки →","hints_"+str(hint_page+1)))
        if listing:
            controls += [row("← Назад к чату","refresh"), *menu_items]
        else:
            controls += [row("Модель чата","models_0"),row("Модель для обзора","reviews_0")]
            if hints: controls.append(row("Подсказки: "+str(len(hints)),"hints_0"))
        messages=as_rows(state,"messages")
        if isinstance(state.get("streaming"),dict):
            messages.append(dict(state["streaming"],role="_streaming"))
        history = action.startswith("history_")
        history_page=page(action,"history_",len(messages),10) if history else 0
        end=len(messages)-history_page*10
        timeline=[]
        from collections import deque
        timeline=deque(maxlen=40)
        for m in messages[max(0,end-10):end]:
            role = {"user":"user", "assistant":"assistant", "_streaming":"assistant"}.get(m.get("role"),"system")
            style="streaming" if m.get("role")=="_streaming" else "markdown"
            label=clip(m.get("model_label"),150)
            if label and role == "assistant":
                timeline.append({"text":label,"role":role,"style":"caption"})
            for content in chunks(m.get("content")):
                timeline.append({"text":content,"role":role,"style":style})
            steps=m.get("steps")
            for step in (steps[:8] if isinstance(steps,list) else []):
                if isinstance(step,dict):
                    detail=step.get("text") or step.get("name") or step.get("tool") or step.get("title")
                    if detail: timeline.append({"text":clip(detail,1000),"role":"system","style":"caption"})
        if end>10: controls.append(row("← Ранее в истории","history_"+str(history_page+1)))
        if history_page: controls.append(row("Позже в истории →","history_"+str(history_page-1)))
        composer={"placeholder":clip(state.get("input_prompt") if waiting else "Напиши сообщение…",250),
                  "action":"input" if waiting else "send","enabled":waiting or not busy,"send_label":"Ответить" if waiting else "Отправить"}
        previous_action=req.get("composer_action")
        if not waiting and not reset and isinstance(previous_action,str) and any(
                previous_action == key("hs",h["id"]) for h in hints):
            composer["action"] = previous_action
        if preload:
            composer["value"], composer["action"] = preload
            composer["revision"] = str(time.monotonic_ns())
        if reset:
            composer.update(value="", revision=str(time.monotonic_ns()))
        result={"rows":controls[:24],"timeline":list(timeline),"composer":composer,"scroll_to_end":reset}
        if not (listing or history_page):
            result["refresh_ms"]=450 if busy or state.get("streaming") else 1400
        return result
    rows=[row(state.get("config_error") or ("Загрузка состояния…" if state.get("ready") is False else "Наблюдение за проектами"))]
    for s in as_rows(state,"sources")[:32]:
        rows += [row(" · ".join(filter(None,[clip(s.get("name"),125),clip(s.get("check"),40),clip(s.get("source"),170)]))),
                 row("Последняя проверка: "+(clip(s.get("last_success"),140) or "ещё не было"))]
        if s.get("error"): rows.append(row(s["error"]))
    rows += [row("Ожидающие подсказки: "+str(len(hints)))]
    rows += [row(h.get("message")) for h in hints[:16]]
    # Watch rows are read-only; use the scrollable host timeline instead of the 24-action limit.
    return {"rows":[row("Обновить","refresh")], "timeline":[{"role":"system","text":r["text"]} for r in rows[:40]],"refresh_ms":5000}


try:
    output = render(json.load(sys.stdin))
except Exception:
    output = {"rows":[row("Ошибка адаптера BonsaiChat"),row("Обновить","refresh")]}
def encode():
    return json.dumps(output,ensure_ascii=False,separators=(",",":"))
encoded=encode()
while len(encoded.encode()) >= 63*1024 and output.get("timeline"):
    del output["timeline"][0]
    encoded=encode()
print(encoded)

)JESBONSAI";
extern "C" ptrdiff_t jes_isolated_panel_v1(const char* req, char* out, size_t cap) {
    const int in = memfd_create("bonsai-request", MFD_CLOEXEC);
    if (in < 0) return -1;
    const auto len = std::strlen(req);
    if (write(in, req, len) != static_cast<ssize_t>(len) || lseek(in, 0, SEEK_SET) < 0) {
        close(in); return -1;
    }
    int fds[2];
    if (pipe2(fds, O_CLOEXEC)) { close(in); return -1; }
    const auto parent = getpid();
    const auto pid = fork();
    if (pid == 0) {
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent ||
            dup2(in, STDIN_FILENO) < 0 || dup2(fds[1], STDOUT_FILENO) < 0) _exit(126);
        execlp("python3", "python3", "-c", bridge, nullptr);
        _exit(127);
    }
    close(in); close(fds[1]);
    if (pid < 0) { close(fds[0]); return -1; }
    size_t off = 0;
    while (off < cap) {
        const auto n = read(fds[0], out + off, cap - off);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        off += static_cast<size_t>(n);
    }
    close(fds[0]);
    if (off == cap) kill(pid, SIGKILL);
    int status = 0;
    pid_t waited;
    do { waited = waitpid(pid, &status, 0); } while (waited < 0 && errno == EINTR);
    return waited == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0 && off < cap
        ? static_cast<ptrdiff_t>(off) : -1;
}
