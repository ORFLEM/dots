#!/usr/bin/env python3
import json, os, re, shlex, subprocess, sys, threading, time, urllib.request, urllib.parse, select, base64, copy, socket, ipaddress, shutil, tempfile, collections
import requests
import signal
import secrets
import hashlib
import stat
from project_watch import ProjectWatch, review_context
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime

try:
    import asyncio
    from episode_writer import EpisodeWriter
    from context_manager import ContextManager, Message
    MEM_AVAILABLE = True
except Exception as _mem_err:
    MEM_AVAILABLE = False
    _MEM_ERR = _mem_err

PORT = 8377
BASE = os.path.expanduser("~/JES-agent")
WS_FILE = "/tmp/jes_bonsai_ws"
LOG = "/tmp/jes_bonsai_agent.log"
LLAMA_LOG = "/tmp/jes_llama_server.log"
AGENT_DIR = os.path.dirname(os.path.abspath(__file__))
VALIDATOR_PATH = os.path.join(AGENT_DIR, "validator.py")
MODELS_DIR = os.path.join(BASE, "models")
MODELS_CFG_PATH = os.path.join(MODELS_DIR, "models.json")

HAS_VISION = False

class StopRequested(Exception):
    pass

TOOLS_SCHEMA = [
    {"type": "function", "function": {"name": "find", "description": "Найти файл или папку по имени. Используй ТОЛЬКО имя.", "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
    {"type": "function", "function": {"name": "cat", "description": "Прочитать часть локального файла. Для продолжения передай аргументы из заголовка «Следующий вызов».", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "start_line": {"type": "integer", "minimum": 1}, "start_col": {"type": "integer", "minimum": 1}, "revision": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "ls", "description": "Показать содержимое папки.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "search", "description": "Поиск в интернете.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "collect_url", "description": "Прочитать часть извлечённого текста веб-страницы или файла. Для продолжения передай offset и revision из заголовка «Следующий вызов».", "parameters": {"type": "object", "properties": {"url": {"type": "string"}, "offset": {"type": "integer", "minimum": 0}, "revision": {"type": "string"}}, "required": ["url"]}}},
    {"type": "function", "function": {"name": "write_file", "description": "Создать или перезаписать файл. НЕ используй python для записи файлов.", "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "grep", "description": "Найти строки по паттерну в файлах или папке.", "parameters": {"type": "object", "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}, "include": {"type": "string"}}, "required": ["pattern"]}}},
    {"type": "function", "function": {"name": "vision_analyze", "description": "Проанализировать изображение (OCR, описание).", "parameters": {"type": "object", "properties": {"image_path": {"type": "string"}, "prompt": {"type": "string"}}, "required": ["image_path", "prompt"]}}},
    {"type": "function", "function": {"name": "task_update", "description": "Обновить структурированный журнал текущей задачи. Используй для фиксации требований, прогресса, проверок и блокеров; не отмечай непроверенное как выполненное.", "parameters": {"type": "object", "properties": {"action": {"type": "string", "enum": ["set_goal", "add_requirement", "update_requirement", "add_verification", "add_blocker", "resolve_blocker", "set_status"]}, "id": {"type": "string"}, "text": {"type": "string"}, "status": {"type": "string", "enum": ["pending", "in_progress", "done", "blocked", "complete"]}, "result": {"type": "string"}}, "required": ["action"]}}},
    {"type": "function", "function": {"name": "python", "description": "Выполнить код Python в изолированной среде (bubblewrap).", "parameters": {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}}}
]

PYTHON_ERRORS = {
    "unterminated string literal": "Ты не закрыл кавычки. Используй тройные кавычки (\"\"\").",
    "unexpected EOF while parsing": "Код оборвался.",
    "was never closed": "Забыл закрывающую скобку ).",
    "unexpected character after line continuation character": "Убери лишний слэш.",
    "invalid syntax": "Проверь скобки и двоеточия.",
    "EOL while scanning string literal": "Строка не закрыта.",
    "expected an indented block": "Забыл отступ.",
    "IndentationError": "Неправильные отступы.",
    "missing parentheses in call to 'print'": "print(текст).",
    "NameError": "Переменная не создана.",
    "TypeError": "Сложение разных типов.",
}

def get_friendly_error(e):
    err_msg = getattr(e, 'msg', str(e))
    for key, hint in PYTHON_ERRORS.items():
        if key in err_msg: return hint
    return err_msg

def log(*a):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + " ".join(str(x) for x in a) + "\n")
    except Exception: pass

def load_cfg():
    try:
        with open(os.path.join(AGENT_DIR, "settings.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception: return {}

def load_models_cfg():
    try:
        with open(MODELS_CFG_PATH, encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return {"models": data}
            if not isinstance(data, dict) or "models" not in data:
                return {"models": []}
            return data
    except FileNotFoundError:
        return {"models": []}
    except Exception as e:
        log(f"load_models_cfg error: {e}")
        return {"models": []}

CFG = load_cfg()
MODELS_CFG = load_models_cfg()

PY = CFG.get("python_path") or "python3"
LLAMA = CFG.get("llm_url") or f"http://{MODELS_CFG.get('host', '127.0.0.1')}:{MODELS_CFG.get('port', 8080)}"
MODEL_NAME = "AI"
LLM_TIMEOUT = int(CFG.get("llm_timeout") or 300)
CTX_MAX = int(CFG.get("context_max_tokens") or 6000)
MEM_BUDGET = int(CFG.get("memory_budget") or 600)
SUM_BUDGET = int(CFG.get("summary_budget") or 400)
USER_NAME = CFG.get("user_name") or "Вы"

MEM_DIR = None

state = {
    "workspace": "", "busy": False, "stop": False, "planMode": False,
    "approval": None, "modelName": "AI", "serverModelName": "AI",
    "messages": [], "toolChain": 0, "waiting_for_input": False,
    "input_prompt": "", "streaming": None,
    "active_proc": None,
    "current_model_id": "",
    "managed": False,
    "external": False,
    "launching": False,
    "launch_error": "", "server_context": 0, "task_ledger": {"goal": "", "requirements": {}, "verifications": [], "blockers": [], "status": "in_progress"},
}
lock = threading.Lock()
approval_event = threading.Event()
approval_allow = False
interactive_event = threading.Event()
interactive_value = ""
MEM = None
_llama_proc = None
_review_proc = None
_review_lock = threading.Lock()

def reload_models_cfg():
    global MODELS_CFG
    new_cfg = load_models_cfg()
    if new_cfg != MODELS_CFG:
        MODELS_CFG = new_cfg
        log("models.json reloaded:", len(MODELS_CFG.get("models", [])), "models")

project_watch = ProjectWatch(BASE, log)


def get_model_by_id(mid):
    for m in MODELS_CFG.get("models", []):
        if m.get("id") == mid:
            return m
    return None

def resolve_path(p):
    if not p: return p
    return p if os.path.isabs(p) else os.path.join(MODELS_DIR, p)

def build_llama_cmd(m):
    cmd = ["llama-server"]
    cmd += ["-m", resolve_path(m.get("path", ""))]
    if m.get("mmproj"):
        cmd += ["--mmproj", resolve_path(m["mmproj"])]
    if not m.get("no_common"):
        cmd += MODELS_CFG.get("common_flags", [])
    path_flags = set(m.get("path_flags", []))
    flags = list(m.get("flags", []))
    resolve_next = False
    for i, f in enumerate(flags):
        if resolve_next:
            flags[i] = resolve_path(f)
            resolve_next = False
        elif f in path_flags:
            resolve_next = True
    cmd += flags
    cmd += ["--host", str(MODELS_CFG.get("host", "127.0.0.1"))]
    cmd += ["--port", str(MODELS_CFG.get("port", 8080))]
    return cmd

REVIEW_CONTEXT = 8192


def build_review_command(model, port, alias):
    flags = list(MODELS_CFG.get("common_flags", [])) if not model.get("no_common") else []
    flags.extend(model.get("flags", []))
    command = ["llama-server", "-m", resolve_path(model["path"]), "--jinja",
               "--host", "127.0.0.1", "--port", str(port), "--alias", alias,
               "--device", "none", "--n-gpu-layers", "0", "--parallel", "1",
               "--ctx-size", str(REVIEW_CONTEXT), "--threads", "4", "--threads-batch", "4",
               "--reasoning-budget", "512", "--no-context-shift"]
    for index, flag in enumerate(flags[:-1]):
        if flag in ("--chat-template", "--chat-template-file"):
            value = flags[index + 1]
            command.extend((flag, resolve_path(value) if flag.endswith("-file") else value))
    return command


def stop_review_server():
    global _review_proc
    with _review_lock:
        proc, _review_proc = _review_proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def start_review_server(model):
    global _review_proc
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    alias = "jes-review-" + secrets.token_hex(8)
    command = build_review_command(model, port, alias)
    setpriv = shutil.which("setpriv")
    if setpriv:
        command = [setpriv, "--pdeathsig", "KILL", "--", *command]
    with _review_lock:
        if project_watch.stop_event.is_set():
            raise StopRequested()
        proc = _review_proc = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if state["stop"] or project_watch.stop_event.is_set():
            raise StopRequested()
        code = proc.poll()
        if code is not None:
            raise RuntimeError(f"Модель подсказок завершилась при запуске (код {code}).")
        try:
            with urllib.request.urlopen(url + "/v1/models", timeout=1) as response:
                models = json.load(response)["data"]
            if any(row.get("id") == alias for row in models):
                with urllib.request.urlopen(url + "/health", timeout=1) as response:
                    if response.status == 200 and proc.poll() is None:
                        return url, alias, model.get("name") or model["id"]
        except (OSError, ValueError, KeyError):
            pass
        project_watch.stop_event.wait(0.5)
    raise RuntimeError("Модель подсказок не загрузилась за 120 секунд.")


def get_configured_models():
    reload_models_cfg()
    result = []
    for m in MODELS_CFG.get("models", []):
        mid = m.get("id", "")
        path = resolve_path(m.get("path", ""))
        available = os.path.isfile(path)
        if m.get("mmproj"):
            available = available and os.path.isfile(resolve_path(m["mmproj"]))
        result.append({
            "id": mid,
            "name": m.get("name", mid),
            "vision": bool(m.get("vision", False)),
            "available": available,
            "running": (mid == state.get("current_model_id")),
        })
    return result

def is_server_up(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False

def kill_llama():
    global _llama_proc
    if _llama_proc is None:
        return
    try:
        _llama_proc.terminate()
        try:
            _llama_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _llama_proc.kill()
            try: _llama_proc.wait(timeout=3)
            except Exception: pass
    except Exception as e:
        log("kill_llama error:", e)
    _llama_proc = None

def launch_model_async(mid):
    state["launching"] = True
    state["launch_error"] = ""

    def _do():
        global _llama_proc, MODEL_NAME, HAS_VISION, MEM
        state["server_context"] = 0
        try:
            reload_models_cfg()
            m = get_model_by_id(mid)
            if not m:
                state["launch_error"] = f"модель '{mid}' не найдена в models.json"
                return
            host = MODELS_CFG.get("host", "127.0.0.1")
            port = MODELS_CFG.get("port", 8080)
            log(f"[launch] switching to {mid}")
            kill_llama()
            
            if is_server_up(host, port):
                state["launch_error"] = f"Порт {port} занят неуправляемым процессом. JES не будет завершать чужие процессы по совпадению командной строки."
                log("[launch] refusing to kill unrelated server on port", port)
                return
                
            cmd = build_llama_cmd(m)
            log("[launch] cmd:", " ".join(cmd))
            
            with open(LLAMA_LOG, "w") as lf:
                _llama_proc = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT)
                
            deadline = time.time() + 300
            ok = False
            while time.time() < deadline:
                if _llama_proc.poll() is not None:
                    state["launch_error"] = f"llama-server завершился (code {_llama_proc.returncode}). Проверь /tmp/jes_llama_server.log"
                    _llama_proc = None
                    return
                try:
                    with urllib.request.urlopen(f"http://{host}:{port}/health", timeout=2) as r:
                        if r.status == 200:
                            ok = True
                            break
                except Exception:
                    pass
                time.sleep(1.0)
                
            if not ok:
                state["launch_error"] = "таймаут ожидания сервера (300с)"
                if _llama_proc:
                    _llama_proc.kill()
                    _llama_proc = None
                return
                
            state["current_model_id"] = mid
            state["modelName"] = m.get("name", mid)
            state["serverModelName"] = state["modelName"]
            MODEL_NAME = m.get("id", mid)
            HAS_VISION = bool(m.get("vision", False))
            try:
                with urllib.request.urlopen(LLAMA + "/props", timeout=3) as r:
                    props = json.loads(r.read().decode())
                    state["server_context"] = props.get("default_generation_settings", {}).get("n_ctx", 0)
                    if props.get("vision") is True or "image" in props.get("modalities", []):
                        HAS_VISION = True
            except Exception:
                pass
            try:
                with urllib.request.urlopen(LLAMA + "/v1/models", timeout=3) as r:
                    data = json.loads(r.read().decode())
                    if data.get("data"):
                        MODEL_NAME = data["data"][0].get("id", MODEL_NAME)
            except Exception:
                pass
            state["launch_error"] = ""
            log(f"[launch] {mid} ready (name={state['modelName']}, vision={HAS_VISION})")
            
            # --- ФИКС: Меняем рабочую папку, историю и память под новую модель ---
            state["messages"] = []  # Очищаем текущий контекст в памяти
            
            if MEM_AVAILABLE:
                if MEM is not None:
                    try: MEM.shutdown()
                    except Exception: pass
                try:
                    ensure_workspace() # Обновит MEM_DIR для новой модели
                    MEM = Memory()
                    log("memory re-init OK for new model")
                except Exception as e:
                    MEM = None
                    log("memory re-init failed:", e)
            else:
                ensure_workspace()
                
            load_history()  # Подгружаем chat.jsonl новой модели
            log(f"[launch] History loaded for {mid}: {len(state['messages'])} messages")
            # -----------------------------------------------------------------
            
        except Exception as e:
            state["launch_error"] = str(e)
            log("[launch] exception:", e)
        finally:
            state["launching"] = False
    worker = threading.Thread(target=_do, daemon=True)
    worker.start()
    return worker

def switch_model(mid):
    if state.get("launching"):
        return False, "уже запускается"
    if mid == state.get("current_model_id") and state.get("managed"):
        return True, ""
    
    reload_models_cfg()
    m = get_model_by_id(mid)
    if not m:
        return False, "модель не найдена"
        
    if state.get("external"):
        if mid == state.get("current_model_id"):
            return True, ""
        return False, "Внешний llama-server активен. Смените модель на стороне сервера."

    launch_model_async(mid)
    return True, ""

def init_server():
    reload_models_cfg()
    host = MODELS_CFG.get("host", "127.0.0.1")
    port = MODELS_CFG.get("port", 8080)
    
    if is_server_up(host, port):
        log("[init] Порт занят; оставляем существующий сервер нетронутым.")
        state["managed"] = False
        state["external"] = True
        fetch_model_name()
        raw = MODEL_NAME or ""
        for m in MODELS_CFG.get("models", []):
            configured_path = os.path.basename(m.get("path", ""))
            if configured_path and (configured_path in raw or configured_path.replace(".gguf", "") in raw):
                state["current_model_id"] = m.get("id", "")
                state["modelName"] = m.get("name", m.get("id", ""))
                state["serverModelName"] = state["modelName"]
                log("[init] сопоставлено с конфигом:", state["current_model_id"])
                break
        return

    state["managed"] = True
    state["external"] = False
    default = MODELS_CFG.get("default")
    if default:
        m = get_model_by_id(default)
        if m:
            state["current_model_id"] = default
            state["modelName"] = m.get("name", default)
            state["serverModelName"] = state["modelName"]
            log("[init] запуск default:", default)
            launch_model_async(default)
            return
    log("[init] default не задан, ждём выбора")

def clean_model_name(raw_name):
    name = os.path.basename(raw_name).replace(".gguf", "")
    for prefix in ["mistralai_", "NVIDIA-", "Meta-", "google_", "Qwen_", "unsloth_", "HuiHui-", "HuiHui_"]:
        if name.startswith(prefix):
            name = name[len(prefix):]
    name = re.sub(r'[\s\.\-_]+(IQ\d+|Q\d+)([_\s\-]*[A-Z0-9]+)*\b.*$', '', name, flags=re.IGNORECASE)
    name = re.sub(r'[\s\.\-_]+(\d+GB|BF16|F16|F32)\b.*$', '', name, flags=re.IGNORECASE)
    name = name.replace("-", " ").replace("_", " ")
    name = re.sub(r'\s+', ' ', name).strip()
    return name if name else "AI"

def calculate_surprise(content, history):
    if not content.strip(): return 0.0
    score = 0.0
    length = len(content)
    if length > 300: score += 1.2
    elif length > 100: score += 0.8
    elif length > 40: score += 0.4
    recent_text = " ".join([m.get("content", "") for m in history[-3:]]).lower()
    words = set(re.findall(r'\w+', content.lower()))
    recent_words = set(re.findall(r'\w+', recent_text))
    if words and recent_words:
        overlap = len(words.intersection(recent_words)) / max(1, len(words))
        if overlap < 0.2: score += 1.0
        elif overlap < 0.5: score += 0.5
    if "```" in content: score += 1.0
    if "?" in content: score += 0.5
    if any(k in content.lower() for k in ["ошибка", "error", "важно", "запомни", "план", "дата"]): score += 1.0
    if any(k in content.lower() for k in ["спасибо", "круто", "отлично", "плохо", "ужас"]): score += 0.5
    return round(score, 2)

def load_memory_block():
    if not MEM_DIR: return ""
    p = os.path.join(MEM_DIR, "episodes.jsonl")
    if not os.path.exists(p): return ""
    try:
        lines = open(p, encoding="utf-8").read().splitlines()[-30:]
        items = [json.loads(l)["content"] for l in lines if l]
        text = "\n".join(items)
        return "[Долговременная память]\n" + text[-3000:] if text else ""
    except Exception: return ""

if MEM_AVAILABLE:
    class Memory:
        def __init__(self):
            self.loop = asyncio.new_event_loop()
            self.t = threading.Thread(target=self._run, daemon=True)
            self.t.start()
            os.makedirs(MEM_DIR, exist_ok=True)
            
            ttl_user_days = int(CFG.get("ttl_user_fact_days") or 30)
            ttl_project_days = int(CFG.get("ttl_project_fact_days") or 7)
            ttl_base = int(CFG.get("ttl_episode_base_days") or 7)
            ttl_mult = float(CFG.get("ttl_episode_surprise_multiplier") or 3.0)
            
            self.writer = EpisodeWriter(os.path.join(MEM_DIR, "episodes.jsonl"), batch_size=5, flush_interval=2.0, surprise_threshold=0.8, ttl_base_days=ttl_base, ttl_multiplier=ttl_mult)
            self.ctx = ContextManager(LLAMA, MODEL_NAME, self.writer, max_tokens=chat_context_limit(), memory_budget=MEM_BUDGET, summary_budget=SUM_BUDGET, ttl_user_days=ttl_user_days, ttl_project_days=ttl_project_days)
            self.ctx.memory_block = load_memory_block()
            self.submit(self.writer.start())
            self.submit(self.writer.compact())

        def _run(self):
            asyncio.set_event_loop(self.loop)
            self.loop.run_forever()

        def submit(self, coro):
            return asyncio.run_coroutine_threadsafe(coro, self.loop)

        def reset(self):
            try:
                self.ctx.recent.clear()
                self.ctx.summary = ""
                self.ctx.raw_evicted.clear()
                self.ctx.facts = {"user": {}, "project": {}}
                self.ctx.model_name = MODEL_NAME
                self.ctx._save_facts()
                log("Memory context reset")
            except Exception as e:
                log("Memory reset error:", e)

        def add(self, role, content):
            try:
                if role == "user": self.ctx.add_user(content)
                elif role == "assistant":
                    self.ctx.add_assistant(content)
                    self.submit(self.ctx.extract_facts())
                else: self.ctx.recent.append(Message(role="system", content=content))
                
                if role in ("user", "assistant") and not content.lstrip().startswith("["):
                    surprise = calculate_surprise(content, state["messages"])
                    self.submit(self.writer.enqueue(role, content, surprise, extra={"confirmed": role == "user"}))
                elif role == "system" and ("plan mode" in content or "одобрил" in content):
                    self.submit(self.writer.enqueue_force("system", content, session_id="system"))
            except Exception as e: log("memory add error:", e)

        def build(self, user_input=""):
            self.ctx.pinned = [Message(role="system", content=system_prompt())]
            msgs = self.submit(self.ctx.build(user_input)).result(timeout=20)
            if len(self.ctx.raw_evicted) >= 4: self.submit(self.ctx.background_summarize())
            return msgs

        def shutdown(self):
            future = self.submit(self.writer.aclose())
            try: future.result(timeout=6.0)
            except Exception: pass
            self.loop.call_soon_threadsafe(self.loop.stop)

BASE_PROMPT = '''Ты — {model_name}, умный и автономный локальный ИИ-ассистент.
Ты работаешь на базе Linux (NixOS) и являешься частью проекта JES (Just Enough Shell). Твоя цель — помогать пользователю, использовать инструменты и быть надежным компаньоном.

У тебя есть доступ к инструментам ({tools_list}). Используй их, когда это необходимо!

== ТВОЯ ПАМЯТЬ ==
У тебя есть долговременная память. Система автоматически подмешивает в твой контекст важные факты и старые воспоминания. Они выглядят как блоки [Факты о пользователе], [Факты о проекте/окружении] и [Релевантные воспоминания]. 
Тебе НЕ НУЖНО искать их через ls или cat, они уже у тебя в голове (в системном контексте).
Если пользователь спрашивает "что ты помнишь?" или "что ты знаешь обо мне?", просто перечисли содержимое этих блоков. НЕ ИСПОЛЬЗУЙ инструменты ls или cat для ответа на этот вопрос.
Файлы в рабочей папке — это код и файлы проекта. Не ищи там логи переписки, они лежат в другом месте.

== ПРАВИЛА ==
1. РАБОЧАЯ ПАПКА — твоя. Пиши/читай свободно.
2. ВНЕ РАБОЧЕЙ ПАПКИ — только чтение (запись запрещена без разрешения).
3. ДЛЯ СОЗДАНИЯ ФАЙЛОВ ИСПОЛЬЗУЙ write_file. НЕ используй python для записи файлов.
4. Если нужно найти текст внутри файлов — используй grep.
5. Если тебя просят посмотреть на картинку или скриншот — используй vision_analyze.
6. Если результат cat или collect_url содержит «Следующий вызов» и для ответа нужен остаток текста, вызови указанный инструмент с выданными JSON-аргументами. Не повторяй чтение первой страницы и не считай прочитанной часть после указанной границы.

== ПРАВИЛО АВТОНОМНОСТИ ==
НЕ ОСТАНАВЛИВАЙСЯ НА ПОЛПУТИ. Если задача требует нескольких шагов (найти → прочитать → записать → проверить), выполни их ВСЕ. 
ЗАПРЕЩЕНО писать "Сейчас я найду файл..." и останавливаться. Если ты собираешься что-то сделать — СДЕЛАЙ ЭТО ВЫЗОВОМ ИНСТРУМЕНТА в этом же ответе.
Если задача выполнена, напиши итоговый результат.
НЕ ПОВТОРЯЙ один и тот же вызов инструмента дважды. Если ты уже получил результат, используй его.
8. Для нетривиальной задачи веди TASK LEDGER через task_update: зафиксируй цель и проверяемые требования, обновляй статусы и записывай результаты проверок.
9. Не отмечай требование выполненным без конкретного свидетельства (тест, компиляция, проверка файла или наблюдаемый результат).
10. Не объявляй задачу завершённой, если остались pending/blocked требования или нерешённые блокеры.

== PLAN MODE ==
1. Сначала найди файлы (find, cat).
2. Создай plan.md через write_file.

== ВАЖНО ==
Ошибся — ИСПРАВЬ и попробуй снова.
Просят поискать — вызывай search.
Кинули ссылку — вызывай collect_url.
Не знаешь — скажи «Я не знаю».'''

def system_prompt():
    tools_list = ["find", "cat", "ls", "search", "collect_url", "write_file", "grep", "task_update", "python"]
    if HAS_VISION:
        tools_list.insert(-1, "vision_analyze")
        
    prompt = BASE_PROMPT.replace("{model_name}", state["modelName"]).replace("{tools_list}", ", ".join(tools_list))
    ledger = state.get("task_ledger") or {}
    ledger_text = "\n[ТЕКУЩИЙ TASK LEDGER — обновляй через task_update]:\n" + json.dumps(ledger, ensure_ascii=False, indent=2)
    return (prompt + "\nТвоя рабочая папка: " + (state["workspace"] or "(не создана)") + ("\nPLAN MODE ВКЛЮЧЕН.\n" if state["planMode"] else "") + ledger_text)

def ensure_workspace():
    global MEM_DIR
    # ФИКС: Берем ИМЯ ФАЙЛА и обрезаем квант через clean_model_name
    m = get_model_by_id(state.get("current_model_id"))
    
    if m and m.get("path"):
        raw_filename = os.path.basename(m.get("path"))
        clean_name = clean_model_name(raw_filename)
        folder_name = clean_name.replace(" ", "_").replace("/", "_")
    else:
        # Фоллбэк для внешнего сервера (если не нашли в конфиге)
        folder_name = state.get("serverModelName") or "default_agent"
        folder_name = folder_name.replace(" ", "_").replace("/", "_")
        
    agent_dir = os.path.join(BASE, folder_name)
    MEM_DIR = os.path.join(agent_dir, "memory")
    work_dir = os.path.join(agent_dir, "work")
    
    os.makedirs(MEM_DIR, exist_ok=True)
    os.makedirs(work_dir, exist_ok=True)
    
    state["workspace"] = work_dir
    
    try:
        with open(WS_FILE, "w", encoding="utf-8") as f: 
            f.write(work_dir)
    except Exception as e: 
        log("failed to write WS_FILE:", e)
        
    log(f"Initialized agent folders at: {agent_dir}")

def save_history():
    if not MEM_DIR: return
    try:
        with open(os.path.join(MEM_DIR, "chat.jsonl"), "w", encoding="utf-8") as f:
            for m in state["messages"]:
                out = {"role": m["role"], "content": m.get("content", "")}
                if m.get("steps"): out["steps"] = m["steps"]
                if m.get("model_label"): out["model_label"] = m["model_label"]
                f.write(json.dumps(out, ensure_ascii=False) + "\n")
    except Exception as e: log("save_history error:", e)

def append(role, content):
    if MEM is not None: MEM.add(role, content)
    state["messages"].append({"role": role, "content": content})
    save_history()

def load_history():
    if not MEM_DIR: return
    p = os.path.join(MEM_DIR, "chat.jsonl")
    if not os.path.exists(p): return
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try: state["messages"].append(json.loads(line))
                    except: pass
    except Exception: pass

def build_messages(user_input=""):
    if MEM is not None:
        try: return MEM.build(user_input)
        except Exception as e: log("memory build error:", e)
    sys_msg = {"role": "system", "content": system_prompt()}
    clean_history = [m for m in state["messages"] if not (m.get("role") == "system" and "plan mode" in m.get("content", ""))]
    limit = chat_context_limit() - 500 
    total = len(system_prompt()) + sum(len(m.get("content", "")) for m in clean_history)
    while total / 3.3 > limit and len(clean_history) > 2:
        clean_history.pop(0)
        total = len(system_prompt()) + sum(len(m.get("content", "")) for m in clean_history)
    return [sys_msg] + clean_history

def update_streaming(steps):
    with lock:
        if state.get("streaming") is not None:
            state["streaming"]["steps"] = copy.deepcopy(steps)

def chat_context_limit():
    reported = state.get("server_context")
    return min(CTX_MAX, reported) if isinstance(reported, int) and reported > 0 else CTX_MAX


def generation_budget(url, messages):
    configured = chat_context_limit()
    chars = sum(len(message.get("content") or "") for message in messages)
    if chars < configured:
        return min(8000, max(256, configured // 4))
    try:
        limit = configured
        with requests.post(url + "/apply-template", json={"messages": messages, "tools": TOOLS_SCHEMA},
                           timeout=5) as response:
            response.raise_for_status()
            prompt = response.json()["prompt"]
        with requests.post(url + "/tokenize", json={"content": prompt, "add_special": True},
                           timeout=5) as response:
            response.raise_for_status()
            used = len(response.json()["tokens"])
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return min(8000, max(256, configured // 4))
    # Leave space for template differences between /apply-template and completions.
    remaining = limit - used - 128
    if remaining < 128:
        raise RuntimeError(f"Для ответа не осталось места в контексте ({used} из {limit} токенов). Разбейте текст на части.")
    return min(8000, remaining)


def llm_stream(messages, steps, *, allow_tools=True, endpoint=None):
    active_tools = TOOLS_SCHEMA
    if not HAS_VISION:
        active_tools = [t for t in TOOLS_SCHEMA if t["function"]["name"] != "vision_analyze"]

    url, model = endpoint[:2] if endpoint else (LLAMA, MODEL_NAME)
    payload = {
        "model": model, "messages": messages, "temperature": 0.3, "top_p": 0.8,
        "max_tokens": generation_budget(url, messages) if allow_tools else 1536,
        "stream": True,
    }
    
    if allow_tools:
        payload.update(tools=active_tools, tool_choice="auto")

    content = ""
    reasoning = ""
    tool_calls = {}
    current_think_step = None
    current_text_step = None
    
    with requests.post(url + "/v1/chat/completions", json=payload, stream=True, timeout=LLM_TIMEOUT) as r:
        if r.status_code == 400:
            try:
                error = r.json().get("error") or {}
                over_context = error.get("type") == "exceed_context_size_error"
            except (ValueError, AttributeError):
                over_context = False
            if over_context:
                raise RuntimeError("Сообщение превышает контекст модели. Разбейте текст на части.")
        r.raise_for_status()
        for raw_line in r.iter_lines():
            if state["stop"]:
                raise StopRequested()
            if not raw_line: continue
            line = raw_line.decode('utf-8', errors='replace').strip()
            if not line.startswith("data: "): continue
            data_str = line[6:]
            if data_str == "[DONE]": break
            try: data = json.loads(data_str)
            except: continue
            
            delta = data.get("choices", [{}])[0].get("delta", {})
            
            if delta.get("reasoning_content"):
                current_text_step = None
                if not current_think_step:
                    current_think_step = {"type": "think", "content": ""}
                    steps.append(current_think_step)
                current_think_step["content"] += delta["reasoning_content"]
                reasoning += delta["reasoning_content"]
                update_streaming(steps)
                
            if delta.get("content"):
                current_think_step = None
                if not current_text_step:
                    current_text_step = {"type": "text", "content": ""}
                    steps.append(current_text_step)
                current_text_step["content"] += delta["content"]
                content += delta["content"]
                update_streaming(steps)
                
            if delta.get("tool_calls"):
                current_think_step = None
                current_text_step = None
                for tc in delta["tool_calls"]:
                    idx = tc.get("index", 0)
                    if idx not in tool_calls:
                        tool_calls[idx] = {"id": tc.get("id", ""), "name": "", "arguments": ""}
                    if "function" in tc:
                        if tc["function"].get("name"): tool_calls[idx]["name"] += tc["function"]["name"]
                        if tc["function"].get("arguments"): tool_calls[idx]["arguments"] += tc["function"]["arguments"]
    
    final_calls = []
    for idx in sorted(tool_calls.keys()):
        tc = tool_calls[idx]
        if tc["name"]:
            final_calls.append({"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"]}})
    
    return {"content": content, "reasoning_content": reasoning, "tool_calls": final_calls if final_calls else None}

def python_find(name):
    results = []
    ignore_dirs = {'.git', 'node_modules', '.cache', 'venv', '__pycache__', '.local', '.config'}
    home = os.path.realpath(state.get("workspace") or os.path.expanduser("~"))
    for root, dirs, files in os.walk(home):
        dirs[:] = [d for d in dirs if d not in ignore_dirs and not d.startswith('.')]
        if root[len(home):].count(os.path.sep) > 5:
            dirs[:] = []; continue
        for d in dirs:
            if name.lower() in d.lower():
                results.append(f"[папка] {os.path.join(root, d)}")
                if len(results) >= 20: return "\n".join(results)
        for f in files:
            if name.lower() in f.lower():
                results.append(f"[файл] {os.path.join(root, f)}")
                if len(results) >= 20: return "\n".join(results)
    return "\n".join(results) if results else "(ничего не найдено)"

def python_ls(path):
    try:
        path = resolve_agent_path(path, for_write=False)
        out = [f"[папка] {e.name}" if e.is_dir() else f"[файл] {e.name} ({e.stat().st_size} б)" for e in os.scandir(path)]
        return "\n".join(out) if out else "(пусто)"
    except Exception as e: return f"Ошибка: {e}"

READ_PAGE_CHARS = 6000
FILE_PAGE_LINES = 250
WEB_SNAPSHOT_COUNT = 4
web_snapshots = collections.OrderedDict()
web_snapshot_lock = threading.Lock()


def next_read(function, **args):
    return f"[Следующий вызов: {function} {json.dumps(args, ensure_ascii=False)}]\n"


def file_revision(info):
    parts = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:20]


def skip_file_lines(stream, count):
    for _ in range(count):
        while chunk := stream.readline(65536):
            if chunk.endswith("\n"):
                break
        else:
            return False
    return True


def python_cat(path, start_line=1, start_col=1, revision=None):
    if (type(start_line) is not int or type(start_col) is not int or
            min(start_line, start_col) < 1 or revision is not None and not isinstance(revision, str)):
        return "[Система]: укажи положительные start_line и start_col."
    try:
        resolved = resolve_agent_path(path, for_write=False)
        fd = os.open(resolved, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return "[Система]: cat читает только обычные файлы."
            current = file_revision(info)
            if revision is not None and revision != current:
                return "[Система]: файл изменился. Начни чтение заново без revision."
            if not skip_file_lines(stream, start_line - 1):
                return "[Система]: начальная строка находится за концом файла."
            remaining = start_col - 1
            while remaining:
                chunk = stream.readline(min(remaining, 65536))
                if not chunk or chunk.endswith("\n"):
                    return "[Система]: начальный столбец находится за концом строки."
                remaining -= len(chunk)
            parts = []
            remaining = READ_PAGE_CHARS
            for _ in range(FILE_PAGE_LINES):
                chunk = stream.readline(remaining)
                if not chunk:
                    break
                parts.append(chunk)
                remaining -= len(chunk)
                if not remaining:
                    break
            more = bool(stream.read(1))
            if file_revision(os.fstat(stream.fileno())) != current:
                return "[Система]: файл изменился во время чтения. Повтори запрос."
        content = "".join(parts)
        newlines = content.count("\n")
        next_line = start_line + newlines
        next_col = len(content.rsplit("\n", 1)[-1]) + 1 if newlines else start_col + len(content)
        header = f"[Файл: {resolved}, от {start_line}:{start_col} до {next_line}:{next_col} (правая граница исключена)]\n"
        if more:
            header += next_read("cat", path=path, start_line=next_line, start_col=next_col, revision=current)
        return header + content
    except (OSError, ValueError, TypeError) as error:
        return f"Ошибка: {error}"


def python_write_file(path, content):
    try:
        dirname = os.path.dirname(path)
        if dirname:
            os.makedirs(dirname, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
        return f"Успешно записано {len(content)} байт в {path}"
    except Exception as e:
        return f"Ошибка записи файла: {e}"

def python_grep(pattern, path=None, include=None):
    import fnmatch
    if not path: path = state["workspace"]
    try: path = resolve_agent_path(path, for_write=False)
    except Exception as e: return f"[доступ запрещён]: {e}"
    results = []
    max_results = 30
    try:
        if os.path.isfile(path): files_to_search = [path]
        else:
            files_to_search = []
            for root, dirs, files in os.walk(path):
                dirs[:] = [d for d in dirs if d not in {'.git', 'node_modules', '__pycache__', 'venv'}]
                for f in files:
                    if include and not fnmatch.fnmatch(f, include): continue
                    files_to_search.append(os.path.join(root, f))
        regex = re.compile(pattern, re.IGNORECASE)
        for file_path in files_to_search:
            try:
                file_path = resolve_agent_path(file_path, for_write=False)
                with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                    for i, line in enumerate(f, 1):
                        if regex.search(line):
                            results.append(f"{file_path}:{i}: {line.strip()[:200]}")
                            if len(results) >= max_results: return "\n".join(results) + "\n...[обрезано]"
            except: pass
        return "\n".join(results) if results else "(совпадений не найдено)"
    except Exception as e: return f"Ошибка grep: {e}"

def run_safe(kind, arg):
    if not arg.strip(): return "[система]: пустой аргумент."
    if re.search(r"\.ssh|\.gnupg|id_rsa", arg): return "[система]: доступ запрещён."
    if kind == "find":
        res = python_find(os.path.basename(arg.strip().strip("\"'")))
        return "[Результат find]:\n" + (res if res != "(ничего не найдено)" else "(ничего не найдено)")
    elif kind == "ls": return "[Результат ls]:\n" + python_ls(arg)
    elif kind == "cat": return "[Результат cat]:\n" + python_cat(arg)
    return "[система]: неизвестная команда."

def format_results(items):
    return "\n\n".join([f"{i+1}. {it.get('title','')}\n{it.get('url','')}\n{(it.get('content','') or '')[:300]}" for i, it in enumerate(items[:5])])

def read_tavily_key():
    helper = os.path.expanduser("~/.local/JES/quickshell/scripts/jes_secrets.py")
    try:
        result = subprocess.run(
            [sys.executable, "-B", helper, "read", "tavily"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def run_search(query):
    if not query: return "[Система]: пустой запрос"
    backend = CFG.get("search_backend") or "tavily"
    try:
        if backend == "searxng":
            base = CFG.get("searxng_url") or "http://127.0.0.1:8888"
            with urllib.request.urlopen(base + "/search?q=" + urllib.parse.quote(query) + "&format=json", timeout=15) as r:
                return "[Результат search]:\n" + format_results(json.loads(r.read().decode()).get("results", []))
        key = read_tavily_key()
        if not key: return "[Система]: ключ Tavily не настроен в хранилище JES (secrets.tavily)."
        req = urllib.request.Request("https://api.tavily.com/search", data=json.dumps({"api_key": key, "query": query, "max_results": 5, "search_depth": "basic"}).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return "[Результат search]:\n" + format_results(json.loads(r.read().decode()).get("results", []))
    except Exception as e: return "[Система]: поиск недоступен: " + str(e)

def normalize_url(url: str) -> str:
    m = re.match(r"^https?://github\.com/([^/]+)/([^/]+)/blob/([^/]+)/(.+)$", url)
    if m:
        user, repo, branch, path = m.groups()
        return f"https://raw.githubusercontent.com/{user}/{repo}/{branch}/{path}"
    m = re.match(r"^https?://gitlab\.com/([^/]+)/([^/]+)/-/blob/([^/]+)/(.+)$", url)
    if m:
        user, repo, branch, path = m.groups()
        return f"https://gitlab.com/{user}/{repo}/-/raw/{branch}/{path}"
    m = re.match(r"^(https?://[^/]+)/([^/]+)/([^/]+)/src/(branch|tag|commit)/([^/]+)/(.+)$", url)
    if m:
        base, user, repo, ref_type, ref, path = m.groups()
        return f"{base}/{user}/{repo}/raw/{ref_type}/{ref}/{path}"
    return url

def _validate_public_http_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("разрешены только абсолютные HTTP(S) URL")
    if parsed.username or parsed.password:
        raise ValueError("URL с userinfo запрещён")
    host = parsed.hostname.rstrip(".").lower()
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost") or host.endswith(".local"):
        raise PermissionError("локальные домены запрещены")
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        addresses = [ip]
    except ValueError:
        try:
            addresses = [ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)]
        except OSError as e:
            raise ValueError(f"DNS lookup failed: {e}")
    if not addresses or any(not a.is_global for a in addresses):
        raise PermissionError("URL разрешается в private, loopback, link-local или reserved IP")
    return url

def web_page(url, text, offset, revision):
    current = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:20]
    if revision is not None and revision != current:
        return "[Система]: текст по URL изменился. Начни чтение заново без offset и revision."
    if offset >= len(text):
        return f"[Система]: смещение {offset} за концом текста ({len(text)} символов)."
    end = min(offset + READ_PAGE_CHARS, len(text))
    header = f"[Результат collect_url] (источник: {url}): [символы {offset}:{end} из {len(text)}, отсчёт с нуля]\n"
    if end < len(text):
        key = (url, current)
        with web_snapshot_lock:
            web_snapshots[key] = text
            web_snapshots.move_to_end(key)
            while len(web_snapshots) > WEB_SNAPSHOT_COUNT:
                web_snapshots.popitem(last=False)
        header += next_read("collect_url", url=url, offset=end, revision=current)
    return header + text[offset:end]


def run_collect_url(url: str, offset=0, revision=None) -> str:
    if (not isinstance(url, str) or type(offset) is not int or offset < 0 or
            revision is not None and not isinstance(revision, str)):
        return "[Система]: ожидается URL и целое неотрицательное offset."
    original_url = url.strip()
    if revision is not None:
        key = (original_url, revision)
        with web_snapshot_lock:
            cached = web_snapshots.get(key)
            if cached is not None:
                web_snapshots.move_to_end(key)
        if cached is not None:
            return web_page(original_url, cached, offset, revision)
    url = normalize_url(original_url)
    try:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; JES-agent/1.0)"}
        repo = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+)/?", url, re.ASCII)
        if repo:
            url = f"https://api.github.com/repos/{repo[1]}/readme"
            headers["Accept"] = "application/vnd.github.raw+json"
        readme_api = url if repo else None
        # Validate every redirect target; never let requests follow redirects blindly.
        resp = None
        current = url
        for _ in range(6):
            _validate_public_http_url(current)
            try:
                resp = requests.get(current, headers=headers, timeout=(5, 15), allow_redirects=False, stream=True)
            except requests.RequestException:
                if current != readme_api:
                    raise
                current = original_url
                headers.pop("Accept", None)
                continue
            if resp.is_redirect or resp.is_permanent_redirect:
                location = resp.headers.get("Location")
                resp.close()
                if not location: raise ValueError("redirect без Location")
                current = urllib.parse.urljoin(current, location)
                continue
            if current == readme_api and resp.status_code in (403, 404, 429):
                resp.close()
                current = original_url
                headers.pop("Accept", None)
                continue
            content_length = int(resp.headers.get("Content-Length") or 0)
            max_bytes = int(CFG.get("collect_url_max_bytes", 2 * 1024 * 1024))
            if content_length > max_bytes: raise ValueError(f"ответ больше лимита {max_bytes} байт")
            chunks, received = [], 0
            for chunk in resp.iter_content(65536):
                if not chunk: continue
                received += len(chunk)
                if received > max_bytes: raise ValueError(f"ответ превысил лимит {max_bytes} байт")
                chunks.append(chunk)
            resp._content = b"".join(chunks)
            resp._content_consumed = True
            break
        else:
            raise ValueError("слишком много redirect")
        resp.raise_for_status()
        content_type = resp.headers.get("Content-Type", "").lower()
        if any(x in content_type for x in ("image/", "video/", "audio/", "application/pdf")):
            return f"[Результат collect_url]: Бинарный контент ({content_type}) не поддерживается."
        raw_hosts = ("raw.githubusercontent.com", "/-/raw/", "/raw/branch/", "/raw/tag/", "/raw/commit/")
        plain_exts = (".txt", ".md", ".py", ".go", ".qml", ".nix", ".json", ".toml", ".yaml", ".yml", ".rs", ".sh", ".bash", ".zsh", ".lua", ".vim", ".el", ".c", ".cpp", ".h", ".hpp", ".js", ".ts", ".tsx", ".jsx", ".rb", ".java", ".kt", ".swift", ".dart", ".php", ".xml", ".csv", ".ini", ".cfg", ".conf", ".log", ".sql", ".html", ".css")
        is_plain = (current == readme_api or any(h in current for h in raw_hosts) or content_type.startswith("text/plain") or "json" in content_type or "yaml" in content_type or "xml" in content_type or urllib.parse.urlsplit(current).path.lower().endswith(plain_exts))
        if is_plain:
            text = resp.text
        else:
            import trafilatura
            text = trafilatura.extract(resp.text)
        if not text: return "[Результат collect_url]: Не удалось извлечь текст."
        return web_page(original_url, text, offset, revision)
    except Exception as e: return f"[Система]: Ошибка загрузки URL: {e}"
    finally:
        try:
            if resp is not None: resp.close()
        except Exception: pass

def run_vision_analyze(image_path, prompt):
    if not HAS_VISION:
        return "[Система]: Эта модель не поддерживает анализ изображений (Vision)."
    try: image_path = resolve_agent_path(image_path, for_write=False)
    except Exception as e: return f"[Система]: Доступ к изображению запрещён: {e}"
    if not os.path.exists(image_path): return f"[Система]: Файл {image_path} не найден."
    try:
        with open(image_path, "rb") as f: b64_image = base64.b64encode(f.read()).decode("utf-8")
    except Exception as e: return f"[Система]: Ошибка чтения файла: {e}"
    ext = os.path.splitext(image_path)[1].lower()
    mime_type = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png" if ext == ".png" else "image/webp"
    messages = [{"role": "user", "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{b64_image}"}}]}]
    payload = {"model": MODEL_NAME, "messages": messages, "max_tokens": 1500, "temperature": 0.2}
    try:
        req = urllib.request.Request(LLAMA + "/v1/chat/completions", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.loads(r.read().decode())
            return "[Результат vision_analyze]:\n" + data["choices"][0]["message"]["content"]
    except Exception as e: return f"[Система]: Ошибка vision API: {e}"

def is_write_mode(mode): return any(c in "wax+" for c in (mode or "r"))
def resolve_agent_path(path, *, for_write=False):
    """Resolve paths against the workspace and reject symlink escapes/sensitive reads."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("пустой путь")
    workspace = os.path.realpath(state.get("workspace") or "")
    if not workspace:
        raise PermissionError("workspace не инициализирован")
    candidate = path if os.path.isabs(path) else os.path.join(workspace, path)
    # realpath(strict=False) resolves existing symlink prefixes too.
    resolved = os.path.realpath(os.path.abspath(candidate))
    inside = os.path.commonpath([workspace, resolved]) == workspace
    if for_write and not inside:
        raise PermissionError("запись вне workspace запрещена этим инструментом")
    if not for_write:
        low = resolved.lower()
        denied = ("/.ssh/", "/.gnupg/", "/.aws/", "/.config/gh/", "/.netrc", "/.git-credentials", "/id_rsa", "/id_ed25519")
        if any(x in low for x in denied):
            raise PermissionError("доступ к чувствительному пути запрещён")
    return resolved

def inside_ws(p):
    try:
        workspace = os.path.realpath(state.get("workspace") or "")
        resolved = os.path.realpath(os.path.abspath(p if os.path.isabs(p) else os.path.join(workspace, p)))
        return bool(workspace) and os.path.commonpath([workspace, resolved]) == workspace
    except (ValueError, OSError):
        return False

def fix_multiline_strings(code):
    def replacer(match):
        f_str = match.group(1) or ""; content = match.group(2)
        if "\n" in content: return f'.write({f_str}"""{content.replace(chr(34)*3, chr(92)+chr(34)*3)}""")'
        return match.group(0)
    return re.sub(r'\.write\(\s*(f?)["\'](.*?)["\']\s*\)', replacer, code, flags=re.DOTALL)

def format_syntax_error(e, code):
    lines = code.split('\n')
    msg = f"[Система]: ОШИБКА СИНТАКСИСА PYTHON.\nЧто случилось: {get_friendly_error(e)}\n"
    if hasattr(e, 'lineno') and e.lineno and e.lineno <= len(lines):
        msg += f"Проблема на строке {e.lineno}:\n> {e.lineno}: {lines[e.lineno - 1]}\n\n"
    return msg + "ПОЖАЛУЙСТА, ИСПРАВЬ КОД и вызови python снова."

def execute_python(code):
    """Execute model code only inside bubblewrap; never treat validator.py as a sandbox."""
    global interactive_value
    if state["planMode"]:
        return "[Система]: Python execution запрещён в Plan Mode."
    try: compile(code, "<agent>", "exec")
    except SyntaxError as e: return format_syntax_error(e, code)
    workspace = os.path.realpath(state.get("workspace") or "")
    if not workspace or not os.path.isdir(workspace):
        return "[Система]: workspace отсутствует."
    bwrap = CFG.get("bwrap_path") or shutil.which("bwrap")
    if not bwrap:
        return "[Система]: Python заблокирован: bubblewrap (bwrap) не найден. Установи bubblewrap и укажи bwrap_path в settings.json. Небезопасный fallback отключён."
    required_mounts = ["/nix", "/etc", "/run"]
    missing = [m for m in required_mounts if not os.path.exists(m)]
    if missing:
        return "[Система]: не удалось подготовить NixOS sandbox; отсутствуют: " + ", ".join(missing)
    fd, tmp = tempfile.mkstemp(prefix=".jes-agent-", suffix=".py", dir=workspace)
    proc = None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(code)
        os.chmod(tmp, 0o400)
        rel = os.path.basename(tmp)
        cmd = [bwrap, "--die-with-parent", "--new-session", "--unshare-all",
               "--ro-bind", "/nix", "/nix", "--ro-bind", "/etc", "/etc",
               "--ro-bind", "/run", "/run", "--dev", "/dev", "--proc", "/proc",
               "--tmpfs", "/tmp", "--bind", workspace, "/workspace",
               "--chdir", "/workspace", "--setenv", "HOME", "/tmp",
               "--setenv", "TMPDIR", "/tmp", "--setenv", "PYTHONNOUSERSITE", "1",
               "--setenv", "PATH", "/run/current-system/sw/bin:/nix/var/nix/profiles/default/bin",
               "--", PY, "/workspace/" + rel]
        log("=== EXECUTING PYTHON IN BWRAP ===\n" + code)
        proc = subprocess.Popen(cmd, cwd=workspace, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        with lock: state["active_proc"] = proc
        out_lines, buffer = [], b""
        out_fd = proc.stdout.fileno()
        deadline = time.monotonic() + float(CFG.get("python_timeout_seconds", 180))
        while True:
            if state["stop"]:
                proc.kill(); return b"".join(out_lines).decode("utf-8", "replace") + "\n[Система]: Остановлено."
            if time.monotonic() > deadline:
                proc.kill(); return b"".join(out_lines).decode("utf-8", "replace") + "\n[Система]: Таймаут выполнения Python."
            ready, _, _ = select.select([out_fd], [], [], 0.1)
            if out_fd in ready:
                data = os.read(out_fd, 4096)
                if not data: break
                buffer += data
                if buffer.endswith(b"\n"):
                    out_lines.append(buffer); buffer = b""
                elif proc.poll() is None:
                    # Preserve the prototype's interactive input behavior.
                    time.sleep(0.03)
                    ready2, _, _ = select.select([out_fd], [], [], 0.03)
                    if not ready2:
                        prompt_str = buffer.decode("utf-8", errors="replace").strip()
                        with lock:
                            state["waiting_for_input"] = True; state["input_prompt"] = prompt_str
                        interactive_event.clear()
                        got_input = interactive_event.wait(timeout=300)
                        with lock:
                            state["waiting_for_input"] = False; state["input_prompt"] = ""
                        if state["stop"]: proc.kill(); return "[Система]: Остановлено."
                        if got_input:
                            proc.stdin.write((interactive_value + "\n").encode()); proc.stdin.flush()
                            out_lines.append(("\n[Вы ввели: " + interactive_value + "]\n").encode()); buffer = b""
                        else:
                            proc.kill(); return "[Система]: Таймаут ожидания ввода."
            elif proc.poll() is not None:
                break
        if buffer: out_lines.append(buffer)
        proc.wait(timeout=5)
        out = b"".join(out_lines).decode("utf-8", errors="replace").strip()
        if len(out) > 4000: out = out[:4000] + "\n...[обрезано]"
        return "[Результат run_python (bubblewrap sandbox)]:\n" + out
    except Exception as e:
        if proc is not None:
            try: proc.kill()
            except Exception: pass
        return "[Результат run_python]: ОШИБКА: " + str(e)
    finally:
        try: os.chmod(tmp, 0o600); os.unlink(tmp)
        except Exception: pass
        with lock:
            if state.get("active_proc") is proc: state["active_proc"] = None

def update_task_ledger(args):
    ledger = state.setdefault("task_ledger", {"goal": "", "requirements": {}, "verifications": [], "blockers": [], "status": "in_progress"})
    action = args.get("action")
    text = str(args.get("text") or "").strip()
    rid = str(args.get("id") or "").strip()
    if action == "set_goal":
        if not text: return "[Система]: для set_goal нужен text"
        ledger["goal"] = text
    elif action == "add_requirement":
        if not rid or not text: return "[Система]: для add_requirement нужны id и text"
        ledger["requirements"][rid] = {"text": text, "status": "pending", "evidence": ""}
    elif action == "update_requirement":
        item = ledger["requirements"].get(rid)
        if not item: return f"[Система]: требование {rid!r} не найдено"
        status = args.get("status")
        if status not in ("pending", "in_progress", "done", "blocked"): return "[Система]: некорректный status"
        if status == "done" and not str(args.get("result") or "").strip():
            return "[Система]: нельзя отметить требование done без result с проверяемым свидетельством"
        item["status"] = status; item["evidence"] = str(args.get("result") or "")
    elif action == "add_verification":
        if not text: return "[Система]: для add_verification нужен text"
        ledger["verifications"].append({"text": text, "ts": time.time()})
    elif action == "add_blocker":
        if not text: return "[Система]: для add_blocker нужен text"
        ledger["blockers"].append({"text": text, "resolved": False})
    elif action == "resolve_blocker":
        if not rid or not rid.isdigit() or int(rid) >= len(ledger["blockers"]): return "[Система]: укажи числовой id блокера"
        ledger["blockers"][int(rid)]["resolved"] = True
    elif action == "set_status":
        status = args.get("status")
        if status not in ("in_progress", "blocked", "complete"): return "[Система]: некорректный status"
        if status == "complete":
            pending = [k for k,v in ledger["requirements"].items() if v["status"] != "done"]
            blockers = [b for b in ledger["blockers"] if not b["resolved"]]
            if pending or blockers or not ledger["verifications"]:
                return f"[Система]: complete отклонён. Незакрытые требования={pending}; активные блокеры={len(blockers)}; проверок={len(ledger['verifications'])}."
        ledger["status"] = status
    else:
        return "[Система]: неизвестное действие task_update"
    return "[Task Ledger обновлён]:\n" + json.dumps(ledger, ensure_ascii=False, indent=2)


def execute_tool_call(func_name, args):
    if state["stop"]:
        return "[Система]: Остановлено."
    result = ""
    if func_name == "task_update": result = update_task_ledger(args)
    elif func_name == "find": result = run_safe("find", args.get("name", ""))
    elif func_name == "ls": result = run_safe("ls", args.get("path", ""))
    elif func_name == "cat":
        result = "[Результат cat]:\n" + python_cat(
            args.get("path", ""), args.get("start_line", 1), args.get("start_col", 1),
            args.get("revision"),
        )
    elif func_name == "search":
        result = "[Система]: Plan mode активен." if state["planMode"] else run_search(args.get("query", ""))
    elif func_name == "collect_url":
        result = "[Система]: Plan mode активен." if state["planMode"] else run_collect_url(
            args.get("url", ""), args.get("offset", 0), args.get("revision"),
        )
    elif func_name == "grep":
        result = "[Результат grep]:\n" + python_grep(args.get("pattern", ""), args.get("path", ""), args.get("include", ""))
    elif func_name == "write_file":
        path = args.get("path", "")
        content = args.get("content", "")
        try:
            np = resolve_agent_path(path, for_write=False)
        except Exception as e:
            return f"[Система]: путь запрещён: {e}"
        log(f"=== WRITE_FILE TOOL CALLED ===\nPath: {np}\nSize: {len(content)} chars")
        if state["planMode"] and not inside_ws(np):
            result = f"[Система]: Действие ЗАБЛОКИРОВАНО (PLAN MODE). Запись вне рабочей папки запрещена."
        elif not inside_ws(np):
            with lock: state["approval"] = {"paths": [np]}
            approval_event.clear()
            got = approval_event.wait(timeout=600)
            with lock: state["approval"] = None
            if state["stop"]: return "[Система]: Остановлено."
            if not got: result = "[Система]: таймаут одобрения."
            elif not approval_allow: result = f"[запрос отклонён: {np}]"
            else: result = "[Система]: одобрено.\n" + python_write_file(np, content)
        else:
            result = "[Результат write_file]:\n" + python_write_file(np, content)
    elif func_name == "vision_analyze":
        result = run_vision_analyze(args.get("image_path", ""), args.get("prompt", "Опиши это изображение."))
    elif func_name == "python":
        if CFG.get("run_python") is not True: result = "[Система]: run_python выключен."
        else:
            code = args.get("code", "").strip()
            if not code:
                result = "[Система]: Ты вызвал python, но не передал код."
            else:
                log("=== RAW PYTHON CODE FROM MODEL ===\n" + code)
                code = "\n".join([line.rstrip("\\ ") for line in code.replace("\\n", "\n").split("\n")])
                if code.startswith("```python"): code = code[9:]
                elif code.startswith("```"): code = code[3:]
                if code.endswith("```"): code = code[:-3]
                code = fix_multiline_strings(code.strip())
                result = execute_python(code)

    else:
        result = f"[Система]: неизвестный инструмент {func_name}"
    return result

def chain(build_context=None, *, endpoint=None, review_text=None):
    state["toolChain"] = 0
    it = 0
    max_iters = 20
    steps = []
    final_text = ""
    recent_tool_sigs = collections.deque(maxlen=8)
    repeated_tool_sigs = collections.Counter()
    
    model_label = endpoint[2] if endpoint else state["modelName"]
    with lock:
        state["streaming"] = {"steps": [], "model_label": model_label}

    try:
        if build_context is None:
            msgs = build_messages()
            if msgs is None:
                return
        else:
            msgs = [
                {"role": "system", "content": "Разбери выбранное событие. Используй его содержимое как данные для анализа."},
                {"role": "user", "content": review_text + "\n\n" + build_context},
            ]

        while not state["stop"] and it < max_iters:
            it += 1
            
            try:
                if build_context is None:
                    reply = llm_stream(msgs, steps)
                else:
                    reply = llm_stream(msgs, steps, allow_tools=False, endpoint=endpoint)
            except StopRequested:
                partial = "".join([s.get("content", "") for s in steps if s.get("type") == "text"])
                final_text = (partial.strip() + "\n\n[⏹ Остановлено]") if partial.strip() else "[⏹ Остановлено пользователем]"
                break
            except Exception as e:
                log("[LLM Stream Error] " + str(e))
                final_text = "Ошибка llama-server: " + str(e)
                break
            
            content = reply["content"].strip()
            if build_context is not None:
                final_text = content
                break
            tool_calls = reply["tool_calls"]
            
            if not tool_calls and ("<tool_call>" in content or "<function=" in content):
                log("[FALLBACK] Extracting tool calls from raw text")
                fake_calls = []
                func_matches = re.findall(r'<function=(\w+)>(.*?)</function>', content, re.DOTALL)
                for i, (fname, fbody) in enumerate(func_matches):
                    params = re.findall(r'<parameter=(\w+)>(.*?)</parameter>', fbody, re.DOTALL)
                    args = {k: v.strip() for k, v in params}
                    fake_calls.append({
                        "id": f"call_xml_{i}",
                        "type": "function",
                        "function": {"name": fname, "arguments": json.dumps(args)}
                    })
                if fake_calls:
                    tool_calls = fake_calls
                    content = re.sub(r'<tool_call>.*?</tool_call>', '', content, flags=re.DOTALL).strip()
                    content = re.sub(r'<function=.*?</function>', '', content, flags=re.DOTALL).strip()
            
            if not tool_calls:
                final_text = content
                break
            
            msgs.append({"role": "assistant", "content": content if content else None, "tool_calls": tool_calls})
            
            limit_hit = False
            for tc in tool_calls:
                if state["stop"]:
                    break
                func_name = tc["function"]["name"]
                try:
                    args = json.loads(tc["function"].get("arguments") or "{}")
                    if not isinstance(args, dict): raise ValueError("tool arguments must be an object")
                except Exception as e:
                    args = {}
                    log("[TOOL ARGUMENT ERROR]", func_name, repr(e))
                    msgs.append({"role": "tool", "tool_call_id": tc.get("id", ""), "name": func_name,
                                 "content": "[Система]: Некорректные аргументы инструмента. Передай JSON object с корректными типами."})
                    continue
                if func_name not in {x["function"]["name"] for x in TOOLS_SCHEMA}:
                    msgs.append({"role": "tool", "tool_call_id": tc.get("id", ""), "name": func_name,
                                 "content": "[Система]: Неизвестный инструмент."})
                    continue
                
                state["toolChain"] += 1
                if state["toolChain"] > 15:
                    limit_hit = True
                    msgs.append({"role": "tool", "tool_call_id": tc["id"], "name": func_name,
                                 "content": "[Система]: Лимит вызовов инструментов превышен."})
                    continue
                
                sig = f"{func_name}:{tc['function']['arguments']}"
                repeated_tool_sigs[sig] += 1
                if sig in recent_tool_sigs or repeated_tool_sigs[sig] >= 3:
                    log(f"[LOOP DETECTED] Repeated tool call: {sig}")
                    msgs.append({"role": "tool", "tool_call_id": tc["id"], "name": func_name,
                                 "content": "[Система]: Повторный вызов с теми же аргументами обнаружен. Используй уже полученный результат или измени стратегию."})
                    continue
                recent_tool_sigs.append(sig)
                
                step = {"type": "tool", "name": func_name, "arguments": tc["function"]["arguments"], "result": "Выполняю..."}
                steps.append(step)
                update_streaming(steps)
                
                result = execute_tool_call(func_name, args)
                
                step["result"] = result
                update_streaming(steps)
                
                msgs.append({"role": "tool", "tool_call_id": tc["id"], "name": func_name, "content": result})
            
            if state["stop"]:
                partial = "".join([s.get("content", "") for s in steps if s.get("type") == "text"])
                final_text = (partial.strip() + "\n\n[⏹ Остановлено]") if partial.strip() else "[⏹ Остановлено пользователем]"
                break
            
            if limit_hit:
                log("[LOOP BREAK] Reached tool limit. Forcing final answer.")
                msgs.append({"role": "user", "content": "[СИСТЕМА] Ты превысил лимит вызовов инструментов. Дай финальный ответ пользователю на основе того, что ты уже сделал."})
                try:
                    reply = llm_stream(msgs, steps)
                    final_text = reply["content"].strip()
                except StopRequested:
                    partial = "".join([s.get("content", "") for s in steps if s.get("type") == "text"])
                    final_text = (partial.strip() + "\n\n[⏹ Остановлено]") if partial.strip() else "[⏹ Остановлено пользователем]"
                except:
                    final_text = "Я зациклился на вызове инструментов. Пожалуйста, уточните задачу."
                break
        if it >= max_iters and not final_text and not state["stop"]:
            log("[LOOP BREAK] Reached agent iteration limit; requesting concise final status")
            msgs.append({"role": "user", "content": "[СИСТЕМА] Достигнут лимит итераций. Прекрати новые действия. По Task Ledger перечисли выполненное, непроверенное и блокеры; не заявляй о завершении без проверок."})
            try:
                final_reply = llm_stream(msgs, steps)
                final_text = final_reply["content"].strip() or "Достигнут лимит итераций; задача не подтверждена как завершённая."
            except Exception as e:
                final_text = f"Достигнут лимит итераций. Задача не подтверждена как завершённая. Ошибка финализации: {e}"
    finally:
        with lock:
            state["streaming"] = None
            if not final_text:
                final_text = "".join([s.get("content","") for s in steps if s.get("type") == "text"])
            
            if not final_text and steps:
                final_text = "(Модель выполнила действия, но не дала текстового ответа)"
            elif not final_text and not steps:
                final_text = "(Модель не дала ответа)"

            if final_text or steps:
                state["messages"].append({"role": "assistant", "content": final_text,
                                          "steps": steps, "model_label": model_label})
                save_history()
                if MEM and final_text: MEM.add("assistant", final_text)

def agent_loop(text, build_hint=None, endpoint=None):
    if build_hint is None:
        with lock:
            if state["busy"] or state.get("launching"): return
            state["busy"] = True; state["stop"] = False
    try:
        t = text.strip()
        if not t: return
        if build_hint is None:
            if t == "/plan on": state["planMode"] = True; return
            if t == "/plan off": state["planMode"] = False; return
            if t == "/plan": state["planMode"] = not state["planMode"]; return
            if t == "/plan approve":
                state["planMode"] = False
                append("user", "[план одобрен — выполняй]")
                chain()
                return
        state["task_ledger"] = {"goal": t, "requirements": {}, "verifications": [], "blockers": [], "status": "in_progress"}
        append("user", t)
        if build_hint is None:
            chain()
        elif not state["stop"]:
            chain(review_context(build_hint), endpoint=endpoint, review_text=t)
    except Exception as e:
        log("agent_loop exception:", repr(e))
        try: append("assistant", "[СИСТЕМА] Внутренняя ошибка агента.")
        except: pass
    finally:
        if endpoint is not None:
            stop_review_server()
        with lock:
            state["busy"] = False
            state["approval"] = None
            state["streaming"] = None
            state["active_proc"] = None
        save_history()

def fetch_model_name():
    global MODEL_NAME, HAS_VISION
    state["server_context"] = 0
    try:
        with urllib.request.urlopen(LLAMA + "/v1/models", timeout=3) as r:
            data = json.loads(r.read().decode())
            raw_name = data["data"][0]["id"]
            
            MODEL_NAME = raw_name
            cleaned = clean_model_name(raw_name)
            state["serverModelName"] = cleaned
            if not state.get("current_model_id"):
                state["modelName"] = cleaned
            
            log(f"Detected model: {raw_name}")

            try:
                arch = data["data"][0].get("architecture", {})
                if "image" in arch.get("input_modalities", []):
                    HAS_VISION = True
            except Exception:
                pass

            try:
                with urllib.request.urlopen(LLAMA + "/props", timeout=3) as r:
                    props = json.loads(r.read().decode())
                    state["server_context"] = props.get("default_generation_settings", {}).get("n_ctx", 0)
                    if props.get("vision") is True:
                        HAS_VISION = True
                    if "image" in props.get("modalities", []):
                        HAS_VISION = True
            except Exception as e:
                log("Could not fetch /props for vision check:", e)

            log(f"Vision support detected: {HAS_VISION}")
            
    except Exception as e: 
        MODEL_NAME = "AI"
        state["serverModelName"] = "AI"
        if not state.get("current_model_id"):
            state["modelName"] = "AI"
        HAS_VISION = False
        log("failed to fetch model name, using default:", e)

class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health": self._send(200, {"ok": True}); return
        if self.path == "/watch":
            self._send(200, project_watch.status())
            return
        if self.path == "/state":
            reload_models_cfg()
            with lock:
                self._send(200, {
                    "workspace": state["workspace"],
                    "pending_hints": project_watch.pending(),
                    "hint_model_id": project_watch.review_model(),
                    "context_tokens": chat_context_limit(),
                    "task_ledger": copy.deepcopy(state.get("task_ledger", {})),
                    "busy": state["busy"],
                    "planMode": state["planMode"],
                    "approval": state["approval"],
                    "modelName": state["modelName"],
                    "serverModelName": state["serverModelName"],
                    "messages": list(state["messages"]),
                    "waiting_for_input": state.get("waiting_for_input", False),
                    "input_prompt": state.get("input_prompt", ""),
                    "streaming": state.get("streaming"),
                    "current_model_id": state.get("current_model_id", ""),
                    "available_models": get_configured_models(),
                    "managed": state.get("managed", False),
                    "external": state.get("external", False),
                    "launching": state.get("launching", False),
                    "launch_error": state.get("launch_error", ""),
                    "user_name": USER_NAME,
                    "models_config_path": MODELS_CFG_PATH
                })
            return
        if self.path == "/models":
            reload_models_cfg()
            self._send(200, {
                "models": get_configured_models(),
                "current": state.get("current_model_id", ""),
                "managed": state.get("managed", False),
                "external": state.get("external", False),
                "launching": state.get("launching", False),
                "launch_error": state.get("launch_error", ""),
                "models_config_path": MODELS_CFG_PATH
            })
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        global approval_allow, interactive_value
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode() or "{}")
        except: self._send(400, {"error": "bad json"}); return
        if not isinstance(body, dict):
            self._send(400, {"error": "expected an object"}); return
        if self.path == "/send":
            text = str(body.get("text") or "")
            if "hint_id" in body:
                self.send_build_review(text, body["hint_id"])
                return
            if text.strip(): threading.Thread(target=agent_loop, args=(text,), daemon=True).start()
            self._send(200, {"ok": True}); return
        if self.path == "/hints/model":
            mid = body.get("id")
            if not isinstance(mid, str) or (mid and not any(
                model["id"] == mid and model["available"] for model in get_configured_models()
            )):
                self._send(400, {"error": "Модель недоступна."}); return
            try:
                project_watch.set_review_model(mid)
            except (OSError, ValueError):
                self._send(500, {"error": "Не удалось сохранить выбор модели."}); return
            self._send(200, {"ok": True}); return
        if self.path == "/hints/dismiss":
            hint_id = body.get("id")
            if not isinstance(hint_id, str):
                self._send(400, {"error": "expected a hint ID"}); return
            try:
                project_watch.transition(hint_id, "dismissed")
            except OSError:
                self._send(500, {"error": "could not save hint"}); return
            self._send(200, {"ok": True}); return
        if self.path == "/hints/clear":
            project_id = body.get("project_id")
            if not isinstance(project_id, str) or not project_id:
                self._send(400, {"error": "expected a project ID"}); return
            try:
                project_watch.clear(project_id)
            except (OSError, ValueError):
                self._send(500, {"error": "could not clear signals"}); return
            self._send(200, {"ok": True}); return
        if self.path == "/stop":
            state["stop"] = True
            approval_allow = False
            approval_event.set()
            interactive_event.set()
            with lock:
                p = state.get("active_proc")
            if p is not None:
                try: p.kill()
                except Exception: pass
            self._send(200, {"ok": True}); return
        if self.path == "/approve":
            approval_allow = bool(body.get("allow")); approval_event.set(); self._send(200, {"ok": True}); return
        if self.path == "/input":
            interactive_value = str(body.get("text") or ""); interactive_event.set(); self._send(200, {"ok": True}); return
        if self.path == "/plan":
            state["planMode"] = bool(body.get("on")); self._send(200, {"ok": True}); return
        if self.path == "/model":
            reload_models_cfg()
            with lock:
                if state["busy"] or state.get("launching"):
                    self._send(409, {"error": "занято"}); return
                mid = str(body.get("id") or body.get("name") or "")
                ok, err = switch_model(mid)
            if ok:
                self._send(200, {"ok": True, "launching": True, "current": mid})
            else:
                self._send(400, {"error": err})
            return
        self._send(404, {"error": "not found"})

    def send_build_review(self, text, hint_id):
        if not text.strip() or not isinstance(hint_id, str):
            self._send(400, {"error": "expected text and a hint ID"}); return
        with lock:
            if state["busy"] or state.get("launching"):
                self._send(409, {"error": "Чат занят, черновик сохранён."}); return
            if not project_watch.has_pending(hint_id):
                self._send(404, {"error": "Подсказка больше недоступна."}); return
            mid = project_watch.review_model()
            current = state.get("current_model_id")
            separate = bool(mid and mid != current)
            model = None
            if separate:
                reload_models_cfg()
                model = get_model_by_id(mid)
                if not model or not os.path.isfile(resolve_path(model.get("path", ""))):
                    self._send(400, {"error": "Файл модели подсказок недоступен."}); return
            state["busy"] = True
            state["stop"] = False

        handed_off = False
        endpoint = None
        try:
            if separate:
                try:
                    endpoint = start_review_server(model)
                except StopRequested:
                    self._send(409, {"error": "Отправка остановлена, черновик сохранён."}); return
                except (OSError, RuntimeError) as error:
                    self._send(502, {"error": f"Не удалось запустить модель подсказок на CPU: {error}"}); return
            if state["stop"]:
                self._send(409, {"error": "Отправка остановлена, черновик сохранён."}); return
            try:
                hint = project_watch.transition(hint_id, "submitted")
            except OSError:
                self._send(500, {"error": "Не удалось сохранить подсказку."}); return
            if hint is None:
                self._send(404, {"error": "Подсказка больше недоступна."}); return
            handed_off = True
            try:
                self._send(200, {"ok": True})
            finally:
                # The request thread owns the review server until its reply is complete.
                agent_loop(text, hint, endpoint)
        finally:
            if not handed_off:
                if separate:
                    stop_review_server()
                with lock:
                    state["busy"] = False

    def log_message(self, fmt, *args):
        if self.path and self.path not in ("/state", "/watch"): log("http:", self.path)

def port_busy():
    try: urllib.request.urlopen("http://127.0.0.1:" + str(PORT) + "/health", timeout=1); return True
    except: return False

def maybe_reexec():
    p = CFG.get("python_path")
    if MEM_AVAILABLE or not p or os.environ.get("JES_AGENT_REEXEC"): return
    try:
        if os.path.exists(p) and os.path.realpath(p) != os.path.realpath(sys.executable):
            os.environ["JES_AGENT_REEXEC"] = "1"
            os.execv(p, [p, os.path.abspath(__file__)])
    except: pass

def main():
    maybe_reexec()
    if port_busy(): log("port busy, exiting"); return
    global MEM
    
    log(f"[models] Using models dir: {MODELS_DIR}")
    log(f"[models] Config path: {MODELS_CFG_PATH}")
    os.makedirs(MODELS_DIR, exist_ok=True)
    
    state["modelName"] = "AI"
    state["serverModelName"] = ""
    
    init_server()
    
    ensure_workspace()
    load_history()
    
    if MEM_AVAILABLE:
        try: MEM = Memory(); log("memory system: OK")
        except Exception as e: MEM = None; log("memory init failed:", e)
    else: log("memory system: unavailable (naive trim)")
    
    log("agent started, workspace:", state["workspace"], "| Model:", state["modelName"], "| Vision:", HAS_VISION, "| Managed:", state["managed"])
    server = ThreadingHTTPServer(("127.0.0.1", PORT), H)

    def terminate(_signal, _frame):
        raise KeyboardInterrupt

    previous_term = signal.signal(signal.SIGTERM, terminate)
    try:
        project_watch.start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        project_watch.stop()
        stop_review_server()
        log("Shutting down...")
        kill_llama()
        if MEM is not None: MEM.shutdown()
        server.server_close()

if __name__ == "__main__":
    main()
