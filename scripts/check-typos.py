"""Поиск опечаток в изменениях ветки с помощью Qwen (OpenAI-совместимый API LiteLLM).

Запускать из корня git-репозитория сервиса:
    python -I check-typos.py [--base origin/develop] [--all-lines]

Берёт только добавленные строки ветки (вместе с незакоммиченными и новыми неотслеживаемыми файлами),
отправляет их модели пачками и отбрасывает замечания, слова которых нет в указанной строке.
Код и файлы не меняет. Выход всегда 0: проверка только советует.

Подключение к модели (по приоритету):
    переменные окружения LLM_BASE_URL, LLM_MODEL, LLM_API_KEY;
    иначе провайдер mylab из ~/.config/opencode/opencode.json.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

# Расширения файлов, в которых ищем опечатки
TEXT_EXTENSIONS = (".java", ".md", ".yml", ".yaml", ".xml", ".properties", ".sql", ".json",
                   ".xslt", ".xsd", ".txt", ".ftl", ".html")
# Не проверять: сгенерированный код, сборка, рабочие файлы агента
EXCLUDE_PATTERNS = (re.compile(r"^generated-model/"), re.compile(r"(^|/)target/"),
                    re.compile(r"^(TASK|PLAN|RELATED|REVIEW|SPEC-REVIEW|SUMMARY)-[A-Z][A-Z0-9_]+-\d+\.md$"))
# Строки Java без слов для проверки: пакеты, импорты, скобки, голые аннотации
JAVA_NOISE = re.compile(r"^\s*(package |import |[{}();]+\s*$|@\w+\s*$)")
MAX_LINE_CHARS = 300
BATCH_CHARS = 8000
REQUEST_TIMEOUT_SECONDS = 180
REQUEST_ATTEMPTS = 3
MIN_WORD_LENGTH = 3

SYSTEM_PROMPT = """Ты корректор. Ищешь только опечатки и орфографические ошибки в строках изменений Java-проекта.
Проверяй: русские и английские слова в комментариях, Javadoc, строковых литералах, сообщениях ошибок,
документации, а также английские слова внутри идентификаторов (camelCase, snake_case), например recieve, adress.
НЕ сообщай: стиль кода, форматирование, пунктуацию, сокращения и аббревиатуры (dto, uuid, sud, dtk, ДТК, ФИО),
имена библиотек и технологий, транслит в устоявшихся терминах проекта, слова, в которых ошибки нет.
Если сомневаешься, не сообщай.
Ответ строго JSON без пояснений: {"issues": [{"id": "L<номер>", "word": "<слово как в строке>",
"fix": "<исправление>", "note": "<кратко, по-русски>"}]}. Нет опечаток: {"issues": []}. /no_think"""


def run_git(args):
    result = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        return None
    return result.stdout


def is_checked(path):
    return path.lower().endswith(TEXT_EXTENSIONS) and not any(p.search(path) for p in EXCLUDE_PATTERNS)


def added_lines(base):
    """Добавленные строки ветки: (путь, номер строки, текст)."""
    lines = []
    diff = run_git(["diff", "-U0", "--no-color", "--no-ext-diff", base]) or ""
    path = None
    line_number = 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            path = raw[6:] if raw.startswith("+++ b/") else None
        elif raw.startswith("@@"):
            match = re.search(r"\+(\d+)", raw)
            line_number = int(match.group(1)) if match else 0
        elif raw.startswith("+") and path:
            lines.append((path, line_number, raw[1:]))
            line_number += 1
    untracked = run_git(["ls-files", "--others", "--exclude-standard"]) or ""
    for path in untracked.splitlines():
        if not is_checked(path):
            continue
        try:
            with open(path, encoding="utf-8") as file:
                for number, text in enumerate(file, start=1):
                    lines.append((path, number, text.rstrip("\n")))
        except (OSError, UnicodeDecodeError):
            continue
    return [item for item in lines if is_checked(item[0]) and worth_checking(item[0], item[2])]


def worth_checking(path, text):
    stripped = text.strip()
    if len(stripped) < MIN_WORD_LENGTH or not re.search(r"[A-Za-zА-Яа-яЁё]{3,}", stripped):
        return False
    return not (path.endswith(".java") and JAVA_NOISE.match(stripped))


def batches(lines):
    batch = []
    size = 0
    for index, (path, number, text) in enumerate(lines, start=1):
        entry = f"L{index}| {text.strip()[:MAX_LINE_CHARS]}"
        if batch and size + len(entry) > BATCH_CHARS:
            yield batch
            batch, size = [], 0
        batch.append((index, entry))
        size += len(entry) + 1
    if batch:
        yield batch


def llm_settings():
    base_url = os.environ.get("LLM_BASE_URL")
    model = os.environ.get("LLM_MODEL")
    api_key = os.environ.get("LLM_API_KEY")
    if not (base_url and model):
        config_path = os.path.join(os.path.expanduser("~"), ".config", "opencode", "opencode.json")
        with open(config_path, encoding="utf-8") as file:
            config = json.load(file)
        provider_id, model_id = config["model"].split("/", 1)
        options = config["provider"][provider_id]["options"]
        base_url = base_url or options["baseURL"]
        model = model or model_id
        api_key = api_key or options.get("apiKey")
    return base_url.rstrip("/"), model, api_key


def ask_model(settings, user_text):
    base_url, model, api_key = settings
    body = json.dumps({
        "model": model,
        "temperature": 0,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_text}],
    }).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    last_error = None
    for attempt in range(1, REQUEST_ATTEMPTS + 1):
        request = urllib.request.Request(f"{base_url}/chat/completions", data=body, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
                payload = json.loads(response.read().decode("utf-8"))
            return payload["choices"][0]["message"]["content"] or ""
        except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as error:
            last_error = error
            time.sleep(attempt * 2)
    raise RuntimeError(f"модель недоступна: {last_error}")


def parse_issues(content):
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL)
    match = re.search(r"\{.*\}", content, flags=re.DOTALL)
    if not match:
        return []
    try:
        return json.loads(match.group(0)).get("issues", [])
    except json.JSONDecodeError:
        return []


def confirmed(issue, lines):
    """Отбросить галлюцинации: слово должно быть в строке, исправление отличаться не только регистром."""
    match = re.fullmatch(r"L(\d+)", str(issue.get("id", "")).strip())
    word = str(issue.get("word", "")).strip()
    fix = str(issue.get("fix", "")).strip()
    if not match or len(word) < MIN_WORD_LENGTH or not fix or fix.lower() == word.lower():
        return None
    index = int(match.group(1))
    if not 1 <= index <= len(lines) or word not in lines[index - 1][2]:
        return None
    path, number, _ = lines[index - 1]
    return path, number, word, fix, str(issue.get("note", "")).strip()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Поиск опечаток в изменениях ветки через Qwen")
    parser.add_argument("--base", default="origin/develop", help="ветка, от которой считать изменения")
    args = parser.parse_args()

    if run_git(["rev-parse", "--show-toplevel"]) is None:
        print("ERROR: текущая папка не в git-репозитории")
        return
    os.chdir(run_git(["rev-parse", "--show-toplevel"]).strip())
    merge_base = (run_git(["merge-base", args.base, "HEAD"]) or "").strip()
    if not merge_base:
        print(f"ERROR: не найдена точка ответвления от {args.base} (сделай git fetch)")
        return

    lines = added_lines(merge_base)
    if not lines:
        print("OK: изменённых текстовых строк нет")
        return
    settings = llm_settings()
    found = []
    failed_batches = 0
    for batch in batches(lines):
        try:
            content = ask_model(settings, "\n".join(entry for _, entry in batch))
        except RuntimeError as error:
            failed_batches += 1
            print(f"Пачка строк L{batch[0][0]}-L{batch[-1][0]} не проверена: {error}")
            continue
        for issue in parse_issues(content):
            result = confirmed(issue, lines)
            if result and result not in found:
                found.append(result)

    print(f"Проверено строк: {len(lines)}; база: {merge_base[:8]}; модель: {settings[1]}")
    for path, number, word, fix, note in sorted(found):
        suffix = f" ({note})" if note else ""
        print(f"- {path}:{number}: «{word}» → «{fix}»{suffix}")
    if failed_batches:
        print(f"ERROR: не проверено пачек: {failed_batches}")
    else:
        print(f"OK: найдено опечаток: {len(found)}")


if __name__ == "__main__":
    main()
