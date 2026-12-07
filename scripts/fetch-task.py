"""Загрузка задач Jira с комментариями и постановкой из Confluence в TASK-<КЛЮЧ>.md без LLM.

Ходит в MCP atlassian (Docker, compose.yml рядом с конфигом opencode) по streamable HTTP
и собирает TASK-<КЛЮЧ>.md по шаблону агента jira-reader. Только чтение трекера и базы знаний.
Имя файла по полному ключу первой задачи (TASK-<JIRA_PROJECT>-2121.md), чтобы файлы разных задач
не перезаписывали друг друга. Несколько задач записываются в этот файл подряд, в порядке аргументов;
страница Confluence, общая для нескольких задач, переносится один раз.

Запуск из корня репозитория: python fetch-task.py <КЛЮЧ или ссылка> [<КЛЮЧ или ссылка> ...]
Последняя строка вывода: «OK TASK-<КЛЮЧ>.md» или «ERROR: <причина>».
"""

import json
import re
import sys
import urllib.error
import urllib.request

MCP_URL = "http://127.0.0.1:9000/mcp"
OUTPUT_FILE_TEMPLATE = "TASK-{key}.md"
CONFLUENCE_HOST = "<CONFLUENCE_HOST>"
ISSUE_FIELDS = "summary,comment,status,issuetype,labels,components,assignee,parent,description,issuelinks,attachment,subtasks"
COMMENT_LIMIT = 100
HTTP_TIMEOUT_SEC = 120
TASK_SEPARATOR = "\n---\n\n"

ISSUE_KEY_RE = re.compile(r"[A-Z][A-Z0-9_]+-\d+")
CONFLUENCE_URL_RE = re.compile(r"https?://" + re.escape(CONFLUENCE_HOST) + r"/[^\s)\]>|\"'`]+")
INTERNAL_URL_RE = re.compile(r"https?://10\.[^\s)\]>|\"'`]+")


class McpError(Exception):
    """Ошибка вызова MCP atlassian."""


class McpClient:
    """Минимальный клиент MCP streamable HTTP: initialize и tools/call."""

    def __init__(self, url):
        self._url = url
        self._session_id = None
        self._next_id = 1

    def connect(self):
        self._send("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "fetch-task", "version": "1"},
        })
        self._send("notifications/initialized", notification=True)

    def call_tool(self, name, arguments):
        """Вызывает инструмент и возвращает текст ответа; ошибка инструмента -> McpError."""
        response = self._send("tools/call", {"name": name, "arguments": arguments})
        result = response.get("result") or {}
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        if result.get("isError") or "error" in response:
            raise McpError(text or json.dumps(response.get("error"), ensure_ascii=False))
        return text

    def _send(self, method, params=None, notification=False):
        body = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notification:
            body["id"] = self._next_id
            self._next_id += 1
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        request = urllib.request.Request(self._url, json.dumps(body).encode("utf-8"), headers)
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SEC) as response:
            self._session_id = response.headers.get("Mcp-Session-Id") or self._session_id
            raw = response.read().decode("utf-8")
            content_type = response.headers.get("Content-Type", "")
        if notification:
            return None
        if content_type.startswith("text/event-stream"):
            raw = _last_sse_data(raw)
        return json.loads(raw)


def _last_sse_data(raw):
    data = [line[len("data:"):].strip() for line in raw.splitlines() if line.startswith("data:")]
    if not data:
        raise McpError("пустой ответ MCP")
    return data[-1]


def parse_issue_keys(args):
    """Ключи задач из аргументов (ключи, ссылки, списки через запятую) без повторов, в исходном порядке."""
    keys = []
    for arg in args:
        found = ISSUE_KEY_RE.findall(arg if "://" in arg else arg.upper())
        if not found:
            raise ValueError(f"не найден ключ задачи в «{arg}»")
        keys += [key for key in found if key not in keys]
    return keys


def name_of(value):
    """Имя из объекта Jira (status, issuetype, assignee) или строки."""
    if isinstance(value, dict):
        return value.get("display_name") or value.get("name") or value.get("summary") or ""
    return str(value) if value else ""


def format_date(value):
    """2026-11-23T18:13:05.679+0300 -> 2026-11-23 18:13."""
    match = re.match(r"(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})", value or "")
    return f"{match.group(1)} {match.group(2)}" if match else (value or "")


def clean_text(text):
    return (text or "").replace("\r\n", "\n").strip()


def browse_url(issue_url, key):
    base = issue_url.split("/browse/")[0] if issue_url and "/browse/" in issue_url else ""
    return f"{base}/browse/{key}" if base else key


def collect_links(texts, pattern):
    """Уникальные ссылки в порядке появления, без хвостовых знаков препинания."""
    links = []
    for text in texts:
        for url in pattern.findall(text or ""):
            url = url.rstrip(".,;:")
            if url not in links:
                links.append(url)
    return links


def related_issues(issue):
    """Подзадачи и связи задачи: строки «КЛЮЧ Название (тип связи)»."""
    lines = []
    for sub in issue.get("subtasks") or []:
        lines.append(f"- {sub.get('key')} {name_of(sub.get('fields', {}).get('summary'))} (подзадача)")
    for link in issue.get("issuelinks") or []:
        link_type = link.get("type") or {}
        for direction, label_key in (("outward_issue", "outward"), ("outwardIssue", "outward"),
                                     ("inward_issue", "inward"), ("inwardIssue", "inward")):
            target = link.get(direction)
            if not target:
                continue
            summary = target.get("summary") or (target.get("fields") or {}).get("summary", "")
            label = link_type.get(label_key) or link_type.get("name", "связь")
            lines.append(f"- {target.get('key')} {summary} ({label})")
    return lines


def fetch_confluence_pages(client, urls, loaded_pages, key):
    """Возвращает (разделы страниц, недоступные ссылки).

    loaded_pages: {url: ключ задачи} уже перенесённых страниц, чтобы не дублировать общую постановку.
    """
    sections, unavailable = [], []
    for url in urls:
        if url in loaded_pages:
            sections.append(f"### {url}\n\nСм. эту страницу в разделе задачи {loaded_pages[url]} выше.")
            continue
        try:
            page = json.loads(client.call_tool("confluence_get_page", {
                "page_id": url, "include_metadata": True, "convert_to_markdown": True,
            }))
        except (McpError, ValueError, urllib.error.URLError) as error:
            unavailable.append(f"- {url}: {str(error).strip()[:200]}")
            continue
        meta = page.get("metadata", page)
        content = (meta.get("content") or {}).get("value") or page.get("content", {}).get("value", "")
        sections.append(
            f"### {meta.get('title', '')} (pageId {meta.get('id', '')}, {meta.get('url', url)})\n\n{clean_text(content)}"
        )
        loaded_pages[url] = key
    return sections, unavailable


def build_task_md(issue, comments_md, pages_md, unavailable):
    key = issue.get("key")
    url = issue.get("browse_url") or key
    parent = issue.get("parent")
    if parent:
        parent_summary = (parent.get("fields") or {}).get("summary") or parent.get("summary", "")
        parent_line = f"{parent.get('key')} {parent_summary} ({browse_url(url, parent.get('key'))})"
    else:
        parent_line = "нет"
    related = related_issues(issue)
    attachments = [f"- {a.get('filename')}: {a.get('url')}" for a in issue.get("attachments") or []]

    parts = [
        f"# {key} {issue.get('summary', '')}",
        "",
        f"- Ссылка: {url}",
        f"- Тип в Jira: {name_of(issue.get('issue_type'))}; метки: {', '.join(issue.get('labels') or []) or 'нет'}; "
        f"компоненты: {', '.join(name_of(c) for c in issue.get('components') or []) or 'нет'}",
        f"- Статус: {name_of(issue.get('status'))}; исполнитель: {name_of(issue.get('assignee')) or 'не назначен'}",
        f"- Родитель: {parent_line}",
        "",
        "## Тип задачи",
        "Определяется на шаге check-spec.",
        "",
        "## Описание",
        clean_text(issue.get("description")) or "нет",
        "",
        "## Критерии приёмки",
        "не указаны отдельным полем (см. описание)",
        "",
        "## Подзадачи и связанные задачи",
        "\n".join(related) or "нет",
        "",
        "## Вложения",
        "\n".join(attachments) or "нет",
        "",
        "## Комментарии",
        "\n\n".join(comments_md) or "нет",
        "",
        "## Постановка в Confluence",
        "\n\n".join(pages_md) or "нет ссылок в описании и комментариях",
        "",
        "## Недоступные ссылки",
        "\n".join(unavailable) or "нет",
        "",
    ]
    return "\n".join(parts)


def main():
    if len(sys.argv) < 2:
        print("ERROR: укажите ключ или ссылку на задачу")
        return 2
    keys = parse_issue_keys(sys.argv[1:])

    client = McpClient(MCP_URL)
    client.connect()
    loaded_pages = {}
    tasks_md = [fetch_task_md(client, key, loaded_pages) for key in keys]

    output_file = OUTPUT_FILE_TEMPLATE.format(key=keys[0])
    with open(output_file, "w", encoding="utf-8", newline="\n") as file:
        file.write(TASK_SEPARATOR.join(tasks_md))

    print(f"OK {output_file}")
    return 0


def fetch_task_md(client, key, loaded_pages):
    """Загружает одну задачу со страницами Confluence и возвращает её раздел TASK-<КЛЮЧ>.md."""
    issue = json.loads(client.call_tool("jira_get_issue", {
        "issue_key": key, "fields": ISSUE_FIELDS, "comment_limit": COMMENT_LIMIT, "update_history": False,
    }))

    comments = issue.get("comments") or []
    comments_md = [
        f"### {name_of(c.get('author'))}, {format_date(c.get('created'))}\n{clean_text(c.get('body'))}" for c in comments
    ]
    texts = [issue.get("description")] + [c.get("body") for c in comments]
    pages_md, unavailable = fetch_confluence_pages(client, collect_links(texts, CONFLUENCE_URL_RE), loaded_pages, key)
    unavailable += [f"- {u}: внутренний адрес, не открывался" for u in collect_links(texts, INTERNAL_URL_RE)]

    task_md = build_task_md(issue, comments_md, pages_md, unavailable)
    print(f"Задача {key}: комментариев {len(comments)}, страниц Confluence {len(pages_md)}, "
          f"недоступных ссылок {len(unavailable)}")
    return task_md


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (McpError, ValueError, urllib.error.URLError, OSError) as error:
        print(f"ERROR: {str(error).strip()[:500]}")
        sys.exit(1)
