"""Public GitHub metadata for the optional project watch sources."""
import json
import re
from urllib.parse import urlencode

import requests

REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
SHA = re.compile(r"[0-9a-f]{40}")
KINDS = {"pulls": ("PR", "pull"), "issues": ("issue", "issues"), "commits": ("коммит", "commit")}
IMPORTANT = re.compile(
    r"^(?:feat|fix|perf|revert|refactor)(?:\([^\r\n)]*\))?!?:"
    r"|^[\w-]+(?:\([^\r\n)]*\))?!:"
    r"|\b(?:breaking change|add(?:s|ed)?|fix(?:es|ed)?|implement(?:s|ed)?"
    r"|support(?:s|ed)?|remove[sd]?|optim[izs]+e[sd]?|introduce[sd]?|prevent[sd]?)\b",
    re.IGNORECASE,
)
NON_FUNCTIONAL = re.compile(r"^(?:docs?|chore|test|ci|style|build)(?:\([^)]*\))?:", re.IGNORECASE)


def github_get(repository, resource, **query):
    url = f"https://api.github.com/repos/{repository}/{resource}"
    if query:
        url += "?" + urlencode(query)
    with requests.get(
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": "JES-BonsaiChat"},
        timeout=(3, 5), allow_redirects=False, stream=True,
    ) as response:
        if response.status_code != 200:
            raise OSError(f"GitHub API {response.status_code}")
        data = response.raw.read(4 * 1024 * 1024 + 1, decode_content=True)
        if len(data) > 4 * 1024 * 1024:
            raise ValueError("GitHub response exceeds size limit")
        return json.loads(data)


def subject(text):
    return " ".join((text or "").partition("\n")[0].split())[:160]


def github_events(repository, kind):
    query = {"per_page": 40}
    if kind != "commits":
        query.update(state="all", sort="created", direction="desc")
    rows = github_get(repository, kind, **query)
    if not isinstance(rows, list):
        raise ValueError("expected a GitHub result list")
    events = []
    for row in rows:
        if kind == "issues" and "pull_request" in row:
            continue
        if kind == "commits":
            event_id = row["sha"]
            if not isinstance(event_id, str) or not SHA.fullmatch(event_id):
                raise ValueError("invalid GitHub commit SHA")
            commit = row["commit"]
            title = subject(commit["message"])
            date = commit["committer"]["date"]
            important = bool(IMPORTANT.search(title) and not NON_FUNCTIONAL.match(title))
        else:
            number = row["number"]
            if type(number) is not int or number < 1:
                raise ValueError("invalid GitHub item number")
            event_id = str(number)
            title, date, important = subject(row["title"]), row["created_at"], True
        if not isinstance(date, str):
            raise ValueError("invalid GitHub event date")
        events.append((event_id, title, date, important))
    return events


def github_hint(repository, kind, label, event):
    event_id, title, date, _ = event
    kind_label, web_path = KINDS[kind]
    ref = event_id[:8] if kind == "commits" else "#" + event_id
    url = f"https://github.com/{repository}/{web_path}/{event_id}"
    return {
        "reason": f"github_{kind}", "time": date, "url": url,
        "message": f"{label}: {kind_label} {ref} · {title}" if title else f"{label}: {kind_label} {ref}",
        "draft": f"Кратко разбери {kind_label} {ref} в проекте «{label}» и объясни, что изменилось и почему это важно.\n{url}",
        "github": {"repository": repository, "kind": kind, "event_id": event_id},
    }


def github_review(hint):
    target = hint["github"]
    try:
        row = github_get(target["repository"], f'{target["kind"]}/{target["event_id"]}')
        if target["kind"] == "commits":
            details = row["commit"]["message"][:3000]
            paths = [item["filename"][:150] for item in row.get("files", [])[:10]]
            details += "\nФайлы: " + ", ".join(paths)
        else:
            details = f'{subject(row["title"])}\n{(row.get("body") or "")[:3500]}'
        return f'Данные выбранного события GitHub для анализа:\n{hint["url"]}\n{details}'
    except (OSError, requests.RequestException, ValueError, TypeError, KeyError) as error:
        return f'Детали GitHub недоступны ({error}). Публичная ссылка: {hint["url"]}'
