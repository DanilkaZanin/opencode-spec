"""Утренний обход колонки «Ревью СА выполнено»: какие стори новые, какие мои, где неверные метки подзадач. Без LLM.

Ходит в MCP atlassian (тот же клиент, что fetch-task.py), только чтение. Пишет в STATE_DIR:
- STORIES-<дата>.md — все стори колонки: моя/нет, новая/изменилась, подзадачи с метками и компонентами,
  проблемы с метками;
- seen.json — какие стори уже разобраны (ключ -> отпечаток обновления); меняется только через --mark.

Запуск:
  py story-watch.py              обход, отчёт; последние строки: «НОВЫЕ МОИ: <ключи>» и «OK STORIES ...»
  py story-watch.py --mark K...  отметить стори разобранными (после отчёта бота), «OK MARK <N>»
"""

import datetime
import importlib.util
import json
import sys
import urllib.error
from pathlib import Path

STATE_DIR = Path.home() / "story-watch"
SEEN_FILE = STATE_DIR / "seen.json"
JQL_STORIES = ('project = <JIRA_PROJECT> AND status = "Ревью СА выполнено" '
               'AND issuetype not in subTaskIssueTypes() ORDER BY key')
FIELDS = "summary,status,issuetype,labels,components,updated"
PAGE_SIZE = 50

MY_COMPONENTS = {"МДТК", "МАР", "МГД", "МТМ"}
BACKEND_LABELS = ("Backend", "Java")
BE_PREFIX = "[BE]"

_spec = importlib.util.spec_from_file_location("fetch_task", Path(__file__).with_name("fetch-task.py"))
fetch_task = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fetch_task)
name_of = fetch_task.name_of


def search(client, jql):
    """Все задачи по JQL (с постраничной выборкой)."""
    issues, start = [], 0
    while True:
        page = json.loads(client.call_tool("jira_search", {
            "jql": jql, "fields": FIELDS, "limit": PAGE_SIZE, "start_at": start,
        }))
        batch = page.get("issues") or []
        issues += batch
        start += len(batch)
        if not batch or start >= (page.get("total") or 0):
            return issues


def names(values):
    return [name_of(v) for v in values or [] if name_of(v)]


def label_problems(sub):
    """Проблемы меток одной подзадачи: [BE] без Backend/Java или без компонента; Java/Backend не на [BE]."""
    labels = {label.lower() for label in sub.get("labels") or []}
    title = (sub.get("summary") or "").strip()
    problems = []
    if title.upper().startswith(BE_PREFIX):
        missing = [label for label in BACKEND_LABELS if label.lower() not in labels]
        if missing:
            problems.append(f"нет меток {', '.join(missing)}")
        if not names(sub.get("components")):
            problems.append("нет компонента сервиса")
    elif any(label.lower() in labels for label in BACKEND_LABELS):
        problems.append("метка Backend/Java, но в названии нет [BE]")
    return problems


def is_mine(story, subs):
    components = set(names(story.get("components")))
    for sub in subs:
        components |= set(names(sub.get("components")))
    return bool(components & MY_COMPONENTS)


def fingerprint(story, subs):
    """Меняется, когда обновлена стори или любая подзадача, или подзадачи добавлены/удалены."""
    return "|".join([story.get("updated") or ""] + sorted(f"{s.get('key')}={s.get('updated') or ''}" for s in subs))


def load_seen():
    return json.loads(SEEN_FILE.read_text(encoding="utf-8")) if SEEN_FILE.exists() else {}


def save_seen(seen):
    SEEN_FILE.write_text(json.dumps(seen, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def collect(client):
    stories = search(client, JQL_STORIES)
    return [(story, search(client, f"parent = {story.get('key')} ORDER BY key")) for story in stories]


def run_watch():
    client = fetch_task.McpClient(fetch_task.MCP_URL)
    client.connect()
    rows = collect(client)
    seen = load_seen()

    lines = [f"# Стори в «Ревью СА выполнено», {datetime.datetime.now():%Y-%m-%d %H:%M}", "",
             f"JQL: `{JQL_STORIES}`", f"Мои сервисы: {', '.join(sorted(MY_COMPONENTS))}", ""]
    new_mine, label_issues = [], 0
    for story, subs in rows:
        key = story.get("key")
        mine = is_mine(story, subs)
        state = "новая" if key not in seen else ("изменилась" if seen[key] != fingerprint(story, subs) else "разобрана")
        if mine and state != "разобрана":
            new_mine.append(key)
        lines.append(f"## {key} {story.get('summary', '')}")
        lines.append(f"- {'моя' if mine else 'не моя'}, {state}; компоненты стори: "
                     f"{', '.join(names(story.get('components'))) or 'нет'}; метки: "
                     f"{', '.join(story.get('labels') or []) or 'нет'}")
        for sub in subs:
            problems = label_problems(sub)
            label_issues += bool(problems)
            lines.append(f"  - {sub.get('key')} {sub.get('summary', '')} — метки: "
                         f"{', '.join(sub.get('labels') or []) or 'нет'}; компоненты: "
                         f"{', '.join(names(sub.get('components'))) or 'нет'}; {name_of(sub.get('status'))}"
                         + (f" — **{'; '.join(problems)}**" if problems else ""))
        if not subs:
            lines.append("  - подзадач нет")
        lines.append("")

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    report = STATE_DIR / f"STORIES-{datetime.date.today():%Y-%m-%d}.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    # отпечатки для --mark: сохраняем рядом, чтобы отметка не ходила в Jira повторно
    (STATE_DIR / "pending.json").write_text(
        json.dumps({s.get("key"): fingerprint(s, subs) for s, subs in rows}, ensure_ascii=False), encoding="utf-8")

    mine_total = sum(is_mine(s, subs) for s, subs in rows)
    print(f"НОВЫЕ МОИ: {' '.join(new_mine) or 'нет'}")
    print(f"OK STORIES ВСЕГО {len(rows)} МОИХ {mine_total} НОВЫХ МОИХ {len(new_mine)} "
          f"ПОДЗАДАЧ С ПРОБЛЕМАМИ МЕТОК {label_issues} ФАЙЛ {report}")
    return 0


def run_statuses():
    """Диагностика: статусы и типы задач проекта (не подзадач) за 120 дней (если обход нашёл 0 стори)."""
    client = fetch_task.McpClient(fetch_task.MCP_URL)
    client.connect()
    counts = {}
    for issue in search(client, "project = <JIRA_PROJECT> AND issuetype not in subTaskIssueTypes() AND updated >= -120d"):
        status = name_of(issue.get("status"))
        latin = " (есть латиница)" if any("a" <= ch.lower() <= "z" for ch in status) else ""
        pair = f"{status!r}{latin} / {name_of(issue.get('issue_type'))}"
        counts[pair] = counts.get(pair, 0) + 1
    for pair, n in sorted(counts.items(), key=lambda item: -item[1]):
        print(f"{n:4} {pair}")
    print(f"OK STATUSES {len(counts)}")
    return 0


def run_mark(keys):
    pending_file = STATE_DIR / "pending.json"
    if not pending_file.exists():
        print("ERROR: нет pending.json, сначала обход без --mark")
        return 1
    pending = json.loads(pending_file.read_text(encoding="utf-8"))
    unknown = [k for k in keys if k not in pending]
    if unknown:
        print(f"ERROR: нет в последнем обходе: {' '.join(unknown)}")
        return 1
    seen = load_seen()
    seen.update({k: pending[k] for k in keys})
    save_seen(seen)
    print(f"OK MARK {len(keys)}")
    return 0


def main():
    args = sys.argv[1:]
    if args and args[0] == "--statuses":
        return run_statuses()
    if args and args[0] == "--mark":
        keys = fetch_task.parse_issue_keys(args[1:]) if args[1:] else []
        if not keys:
            print("ERROR: укажите ключи стори после --mark")
            return 2
        return run_mark(keys)
    return run_watch()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (fetch_task.McpError, ValueError, urllib.error.URLError, OSError) as error:
        print(f"ERROR: {str(error).strip()[:500]}")
        sys.exit(1)
