"""Poll explicitly configured build results independently of the chat."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone

import requests
from github_watch import KINDS, REPOSITORY, github_events, github_hint, github_review


GITHUB_INTERVAL = 300


def read_regular(path, limit, *, tail=False):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("expected a regular file")
        if tail:
            stream.seek(max(0, info.st_size - limit))
        data = stream.read(limit if tail else limit + 1)
        if len(data) > limit:
            raise ValueError("file exceeds size limit")
        return data


def notify(message):
    executable = shutil.which("notify-send")
    if executable:
        subprocess.run(
            [executable, "--app-name=Bonsai Chat", "--", message],
            timeout=3, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )


class ProjectWatch:
    def __init__(self, directory, report=print, *, interval=3, send_notification=notify):
        self.config_path = Path(directory) / "project-watch.json"
        self.state_path = Path(directory) / "project-watch-state.json"
        self.report = report
        self.interval = interval
        self.send_notification = send_notification
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread = None
        self.data = {"sources": {}, "seen": {}, "hints": {}}
        self.ready = False
        self.github_due = {}
        self.statuses = {}
        self.status_ready = False
        self.config_error = ""

    def start(self):
        self.thread = threading.Thread(target=self.run, name="project-watch", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join()

    def run(self):
        last_error = None
        while not self.stop_event.is_set():
            try:
                self.poll()
                last_error = None
            except (OSError, ValueError, TypeError, KeyError) as error:
                message = str(error)
                if message != last_error:
                    self.report("project watch:", message)
                    last_error = message
            self.stop_event.wait(self.interval)

    def configuration(self):
        try:
            config = json.loads(read_regular(self.config_path, 65536))
        except FileNotFoundError:
            return {}, {}
        if not isinstance(config, dict):
            raise ValueError("project watch config must be an object")
        mode = config.get("mode", "off")
        if mode == "off":
            return {}, {}
        if mode not in ("projects", "activity"):
            raise ValueError("project watch mode must be off, projects or activity")
        cooldown = config.get("cooldown_seconds", 1800)
        if type(cooldown) is not int or cooldown < 1:
            raise ValueError("cooldown_seconds must be a positive integer")
        projects = {}
        entries = config.get("projects", [])
        if not isinstance(entries, list):
            raise ValueError("projects must be a list")
        for project in entries:
            if not isinstance(project, dict):
                raise ValueError("project must be an object")
            if project.get("enabled") is not True:
                continue
            checks = project.get("checks", [])
            if not isinstance(checks, list):
                raise ValueError("checks must be a list")
            if "build" not in checks:
                continue
            project_id = project["id"]
            name = project["name"]
            root = Path(project["path"]).expanduser()
            if not isinstance(project_id, str) or not project_id or project_id in projects:
                raise ValueError("project IDs must be unique nonempty strings")
            if not isinstance(name, str) or not name.strip() or not root.is_absolute():
                raise ValueError("each project requires a name and an absolute path")
            result = root / project["result_file"]
            projects[project_id] = (name, root, result, mode, cooldown)
        github = {}
        entries = config.get("github", [])
        if not isinstance(entries, list):
            raise ValueError("github must be a list")
        if mode == "projects":
            for entry in entries:
                if not isinstance(entry, dict):
                    raise ValueError("GitHub entry must be an object")
                if entry.get("enabled") is not True:
                    continue
                key, repo, kind = entry["id"], entry["repository"], entry["check"]
                if not isinstance(key, str) or not key or key in projects or key in github:
                    raise ValueError("project IDs must be unique nonempty strings")
                if not isinstance(repo, str) or not REPOSITORY.fullmatch(repo) or repo.split("/")[1] in (".", ".."):
                    raise ValueError("expected a GitHub owner/repository")
                if kind not in KINDS:
                    raise ValueError("expected a GitHub check: pulls, issues or commits")
                label = entry.get("name", repo)
                if not isinstance(label, str) or not label.strip():
                    raise ValueError("expected a GitHub display name")
                github[key] = (repo, kind, label)
        return projects, github

    def _load(self):
        try:
            with self.state_path.open(encoding="utf-8") as stream:
                data = json.load(stream)
                if not isinstance(data, dict) or not all(
                    isinstance(data.get(key), dict) for key in ("sources", "seen", "hints")
                ):
                    raise ValueError("invalid project-watch-state.json")
                self.data = data
        except FileNotFoundError:
            pass
        self.ready = True

    def _save(self, data):
        fd, path = tempfile.mkstemp(prefix=".project-watch-", dir=self.state_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(path, self.state_path)
        finally:
            Path(path).unlink(missing_ok=True)
        self.data = data

    def poll(self):
        with self.lock:
            if not self.ready:
                self._load()
        try:
            projects, github = self.configuration()
        except (OSError, ValueError, TypeError, KeyError) as error:
            with self.lock:
                self.config_error = str(error)
            raise
        snapshots, errors = self._fetch_github(github)
        if self.stop_event.is_set():
            return
        notifications = []
        with self.lock:
            self.config_error = ""
            statuses = {}
            for key, (repo, kind, name) in github.items():
                status = self._status(key, name, kind, repo)
                if key in snapshots:
                    status.update(last_success=datetime.now(timezone.utc).isoformat(), error="")
                elif key in errors:
                    status["error"] = errors[key]
                statuses[key] = status
            # Copy mutable records so a failed save never advances a cursor in memory.
            sources = {key: value.copy() for key, value in self.data["sources"].items()
                       if key in projects or key in github}
            seen = self.data["seen"].copy()
            hints = self.data["hints"].copy()
            for project_id, (name, root, result, mode, cooldown) in projects.items():
                status_row = statuses[project_id] = self._status(project_id, name, "build", str(result))
                source_key = json.dumps([str(root), str(result), mode])
                cursor = sources.get(project_id)
                baseline = cursor is None or cursor["source"] != source_key
                if baseline:
                    cursor = sources[project_id] = {"source": source_key, "failures": 0, "last_ping": 0}
                try:
                    event = json.loads(read_regular(result, 8192))
                    event_id = event["id"]
                    status = event["status"]
                    if not isinstance(event_id, str) or not event_id or len(event_id) > 256:
                        raise ValueError("invalid result ID")
                    if status not in ("success", "failure"):
                        raise ValueError("invalid build status")
                except FileNotFoundError:
                    status_row["error"] = "Ожидается файл результата."
                    continue
                except (OSError, ValueError, TypeError, KeyError) as error:
                    status_row["error"] = str(error)
                    self.report("project watch:", project_id, str(error))
                    # An unreadable initial snapshot has not established a baseline yet.
                    if baseline:
                        sources.pop(project_id, None)
                    continue
                status_row.update(last_success=datetime.now(timezone.utc).isoformat(), error="")
                hint_id = hashlib.sha256(json.dumps([project_id, str(result), event_id]).encode()).hexdigest()
                if hint_id in seen:
                    continue
                seen[hint_id] = True
                if baseline:
                    continue
                if status == "success":
                    cursor["failures"] = 0
                    continue
                now = time.time()
                if mode == "activity":
                    cursor["failures"] = min(3, cursor["failures"] + 1)
                    if cursor["failures"] < 3 or now - cursor["last_ping"] < cooldown:
                        continue
                    cursor["failures"] = 0
                    cursor["last_ping"] = now
                message = (f"{name}: сборка упала. Разобрать последний лог?"
                           if mode == "projects" else f"{name}: Хочешь, посмотрю последний лог?")
                log_path = event.get("log")
                hints[hint_id] = {
                    "id": hint_id, "event_id": event_id, "project_id": project_id,
                    "project": name, "reason": "build_failure", "message": message,
                    "time": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                    "state": "pending", "source": source_key, "root": str(root),
                    "log": log_path if isinstance(log_path, str) else None,
                    "draft": f"Разбери лог неудачной сборки проекта «{name}» и объясни причину сбоя.",
                }
                notifications.append(message)
            self._apply_github(github, snapshots, sources, seen, hints, notifications)
            data = {**self.data, "sources": sources, "seen": seen, "hints": hints}
            if data != self.data:
                self._save(data)
            self.statuses = statuses
            self.status_ready = True
        # Persist the notification attempt before contacting the desktop. A crash
        # can skip an attempt but cannot cause the same event to notify twice.
        for message in notifications:
            if self.stop_event.is_set():
                break
            try:
                self.send_notification(message)
            except (OSError, subprocess.SubprocessError) as error:
                self.report("project notification:", str(error))

    def _status(self, key, name, kind, source):
        previous = self.statuses.get(key, {})
        same_source = previous.get("source") == source and previous.get("check") == kind
        return {"name": name, "check": kind, "source": source,
                "last_success": previous.get("last_success", "") if same_source else "",
                "error": previous.get("error", "") if same_source else ""}

    def status(self):
        with self.lock:
            pending = [{"project": hint["project"], "message": hint["message"], "time": hint["time"]}
                       for hint in self.data["hints"].values()
                       if hint["state"] == "pending" and self._active(hint)]
            return {"sources": list(self.statuses.values()), "pending_hints": pending,
                    "config_error": self.config_error, "ready": self.status_ready,
                    "github_interval_seconds": GITHUB_INTERVAL}

    def _fetch_github(self, github):
        snapshots, errors = {}, {}
        active = {(key, repo, kind) for key, (repo, kind, _) in github.items()}
        self.github_due = {key: when for key, when in self.github_due.items() if key in active}
        for key, repo, kind in sorted(active):
            now = time.monotonic()
            source = (key, repo, kind)
            if self.stop_event.is_set():
                break
            if now < self.github_due.get(source, 0):
                continue
            self.github_due[source] = now + GITHUB_INTERVAL
            try:
                snapshots[key] = github_events(repo, kind)
            except (OSError, requests.RequestException, ValueError, TypeError, KeyError) as error:
                errors[key] = str(error)
                self.report("project watch GitHub:", repo, str(error))
        return snapshots, errors

    def _apply_github(self, github, snapshots, sources, seen, hints, notifications):
        for key, (repo, kind, name) in github.items():
            source = json.dumps(["github", repo, kind])
            cursor = sources.get(key)
            baseline = cursor is None or cursor["source"] != source
            if baseline:
                sources.pop(key, None)
            if key not in snapshots:
                continue
            events = snapshots[key]
            latest = max((event[2] for event in events), default="")
            watermark = "" if baseline else cursor["watermark"]
            sources[key] = {"source": source, "watermark": max(watermark, latest)}
            for event in sorted(events, key=lambda event: event[2]):
                event_id, _, date, important = event
                hint_id = hashlib.sha256(json.dumps([key, source, event_id]).encode()).hexdigest()
                if hint_id in seen:
                    continue
                seen[hint_id] = True
                if baseline or date < watermark or not important:
                    continue
                hint = github_hint(repo, kind, name, event)
                hint.update(id=hint_id, event_id=event_id, project_id=key, project=name,
                            source=source, state="pending")
                hints[hint_id] = hint
                notifications.append(hint["message"])

    def _active(self, hint):
        cursor = self.data["sources"].get(hint["project_id"])
        return cursor is not None and cursor["source"] == hint["source"]

    def review_model(self):
        with self.lock:
            return self.data.get("review_model", "")

    def set_review_model(self, model_id):
        with self.lock:
            if not self.ready:
                self._load()
            self._save({**self.data, "review_model": model_id})

    def has_pending(self, hint_id):
        with self.lock:
            hint = self.data["hints"].get(hint_id)
            return hint is not None and hint["state"] == "pending" and self._active(hint)

    def pending(self):
        with self.lock:
            fields = ("id", "event_id", "project", "reason", "message", "time", "state", "draft")
            return [{key: hint[key] for key in fields} for hint in self.data["hints"].values()
                    if hint["state"] == "pending" and self._active(hint)]

    def transition(self, hint_id, state):
        with self.lock:
            hint = self.data["hints"].get(hint_id)
            if hint is None or hint["state"] != "pending" or not self._active(hint):
                return None
            hints = {**self.data["hints"], hint_id: {**hint, "state": state}}
            self._save({**self.data, "hints": hints})
            return hint.copy()

    def clear(self, project_id):
        with self.lock:
            if not self.ready:
                self._load()
            sources = self.data["sources"].copy()
            sources.pop(project_id, None)
            hints = {key: hint for key, hint in self.data["hints"].items()
                     if hint["project_id"] != project_id}
            self._save({**self.data, "sources": sources, "hints": hints})


def review_context(hint):
    """Read the selected event's log only from the explicit chat request."""
    if "github" in hint:
        return github_review(hint)
    try:
        log = hint["log"]
        if not log or Path(log).is_absolute():
            raise ValueError("expected an event-specific relative log path")
        root = Path(hint["root"]).resolve(strict=True)
        target = (root / log).resolve(strict=True)
        if not target.is_relative_to(root):
            raise ValueError("log is outside the configured project")
        excerpt = read_regular(target, 4096, tail=True).decode("utf-8", errors="replace")
        return "Конец лога выбранной сборки (данные для анализа):\n" + excerpt
    except (OSError, ValueError, RuntimeError) as error:
        return f"Лог выбранной сборки недоступен: {error}"
