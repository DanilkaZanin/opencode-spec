"""Выборка контракта REST-метода из OpenAPI 3 / Swagger 2.0 сервиса стенда.

Только чтение: скачивает спецификацию (GET, адрес из services.json), кэширует на час и печатает
компактно один метод с раскрытыми DTO запроса и ответа. Описания в Confluence и код не разбирает:
это делает агент.

Команды:
  py api-contract.py list                              сервисы реестра services.json
  py api-contract.py find <МЕТОД|*> <путь>             в каких сервисах реестра есть метод
  py api-contract.py ops <сервис|url> [фрагмент]       методы сервиса (фильтр по пути/описанию)
  py api-contract.py op <сервис|url> <МЕТОД> <путь>    контракт метода
Флаг --fresh: не брать спецификацию из кэша.
Код выхода: 0 найдено, 1 не найдено или неоднозначно, 2 нет OpenAPI или ошибка сети.
"""
import hashlib
import json
import os
import re
import ssl
import sys
import tempfile
import time
import urllib.request

REGISTRY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "services.json")
CACHE_DIR = os.path.join(tempfile.gettempdir(), "opencode-openapi")
CACHE_TTL_SECONDS = 3600
HTTP_TIMEOUT_SECONDS = 20
MAX_DEPTH = 6
HTTP_METHODS = ("get", "post", "put", "patch", "delete")

sys.stdout.reconfigure(encoding="utf-8")


def load_registry():
    with open(REGISTRY, encoding="utf-8") as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}


def spec_urls(info):
    """Адреса спецификаций сервиса: в реестре строка или список (группы springdoc, например public/secured)."""
    value = info.get("openapi")
    return [value] if isinstance(value, str) else list(value or [])


def resolve_service(name):
    """Возвращает (имя, [адреса спецификаций]) по имени, псевдониму или прямому URL."""
    if name.startswith("http://") or name.startswith("https://"):
        url = name if "api-docs" in name or "swagger" in name else name.rstrip("/") + "/v3/api-docs"
        return name, [url]
    registry = load_registry()
    key = name.lower()
    for svc, info in registry.items():
        if key == svc or key in [a.lower() for a in info.get("aliases", [])]:
            if not info.get("openapi"):
                fail(2, f"нет OpenAPI у сервиса {svc} (url {info.get('url')}); источники: Confluence, код repo={info.get('repo')}")
            return svc, spec_urls(info)
    fail(2, f"сервис {name} не найден в реестре {REGISTRY}; передай URL сервиса или спроси разработчика")


def fetch_spec(url, fresh, exit_on_error=True):
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, hashlib.sha1(url.encode()).hexdigest() + ".json")
    if not fresh and os.path.exists(path) and time.time() - os.path.getmtime(path) < CACHE_TTL_SECONDS:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SECONDS, context=ctx) as resp:
            body = resp.read().decode("utf-8")
        spec = json.loads(body)
    except Exception as e:  # noqa: BLE001 — сеть или не JSON одинаково означают «нет спецификации»
        if not exit_on_error:
            raise RuntimeError(f"не удалось получить {url}: {e}") from e
        fail(2, f"не удалось получить {url}: {e}")
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    return spec


def fail(code, message):
    print(f"ERROR: {message}")
    sys.exit(code)


def norm_path(p):
    p = re.sub(r"\{[^}]*\}", "{}", p.strip().split("?")[0]).rstrip("/").lower()
    return p if p.startswith("/") else "/" + p


def operations(spec):
    """Методы спецификации: (МЕТОД, полный путь с basePath Swagger 2.0, операция, общие параметры пути)."""
    base = (spec.get("basePath") or "").rstrip("/")
    for path, item in spec.get("paths", {}).items():
        for method in HTTP_METHODS:
            if method in item:
                yield method.upper(), base + path, item[method], item.get("parameters", [])


def match_operations(spec, method, path):
    """Точное совпадение пути, иначе совпадение по хвосту (путь в постановке часто без /api/v1)."""
    wanted = norm_path(path)
    candidates = [o for o in operations(spec) if method == "*" or o[0] == method]
    exact = [o for o in candidates if norm_path(o[1]) == wanted]
    return exact or [o for o in candidates if norm_path(o[1]).endswith(wanted)]


def ref_name(ref):
    return ref.rsplit("/", 1)[-1]


def get_ref(spec, ref):
    node = spec
    for part in ref.lstrip("#/").split("/"):
        node = node.get(part.replace("~1", "/").replace("~0", "~"), {})
    return node


def type_of(schema):
    """Краткое имя типа схемы: имя DTO, List<...>, Map<...> или string(format)."""
    if "$ref" in schema:
        return ref_name(schema["$ref"])
    for key in ("allOf", "oneOf", "anyOf"):
        if key in schema:
            parts = [type_of(s) for s in schema[key] if s.get("type") != "null"]
            return parts[0] if len(parts) == 1 else f"{key}[{' | '.join(parts)}]"
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if t == "array":
        return f"List<{type_of(schema.get('items', {}))}>"
    if t == "object" and "additionalProperties" in schema and not schema.get("properties"):
        ap = schema["additionalProperties"]
        return f"Map<string, {type_of(ap) if isinstance(ap, dict) else 'object'}>"
    fmt = schema.get("format")
    return f"{t}({fmt})" if fmt else (t or "object")


def details(schema):
    out = []
    for key in ("enum", "pattern", "minLength", "maxLength", "minimum", "maximum", "minItems", "maxItems", "default"):
        if key in schema:
            out.append(f"{key}={json.dumps(schema[key], ensure_ascii=False)}")
    if schema.get("deprecated"):
        out.append("deprecated")
    return out


def nested_schema(spec, schema):
    """Схема, чьи поля нужно раскрыть под текущим полем (DTO, элемент списка, единственный вариант allOf)."""
    if "$ref" in schema:
        return schema["$ref"], get_ref(spec, schema["$ref"])
    if schema.get("type") == "array" or (isinstance(schema.get("type"), list) and "array" in schema["type"]):
        return nested_schema(spec, schema.get("items", {}))
    for key in ("allOf", "oneOf", "anyOf"):
        variants = [s for s in schema.get(key, []) if s.get("type") != "null"]
        if len(variants) == 1:
            return nested_schema(spec, variants[0])
    if schema.get("properties"):
        return None, schema
    return None, None


def merged_properties(spec, schema):
    """Поля и обязательные поля с учётом allOf (наследование DTO)."""
    props, required = dict(schema.get("properties", {})), set(schema.get("required", []))
    for part in schema.get("allOf", []):
        target = get_ref(spec, part["$ref"]) if "$ref" in part else part
        p, r = merged_properties(spec, target)
        props.update(p)
        required |= r
    return props, required


def print_fields(spec, schema, indent, stack):
    props, required = merged_properties(spec, schema)
    for name, prop in props.items():
        line = f"{'  ' * indent}- {name}: {type_of(prop)}"
        if name in required:
            line += " *обяз*"
        extra = details(prop)
        if extra:
            line += f" [{', '.join(extra)}]"
        desc = (prop.get("description") or prop.get("title") or "").strip().replace("\n", " ")
        if desc:
            line += f" — {desc}"
        print(line)
        ref, child = nested_schema(spec, prop)
        if child is None:
            continue
        if ref in stack:
            print(f"{'  ' * (indent + 1)}(рекурсия: {ref_name(ref)})")
        elif len(stack) >= MAX_DEPTH:
            print(f"{'  ' * (indent + 1)}(глубже {MAX_DEPTH} уровней не раскрыто)")
        else:
            print_fields(spec, child, indent + 1, stack + [ref])


def print_schema(spec, printed, title, schema):
    """Печатает DTO; уже выведенный выше DTO (общий Error и т. п.) не повторяет."""
    print(f"{title}: {type_of(schema)}")
    ref, child = nested_schema(spec, schema)
    if ref is not None and ref in printed:
        print("  (см. выше)")
        return
    printed.add(ref)
    if child is not None:
        if child.get("description"):
            print(f"  ({child['description'].strip()})")
        print_fields(spec, child, 1, [ref])


def resolve_param(spec, p):
    return get_ref(spec, p["$ref"]) if "$ref" in p else p


def load_specs(urls, fresh):
    """[(адрес, спецификация)]; недоступные пропускаются с сообщением, ни одной — выход с кодом 2."""
    specs = []
    for url in urls:
        try:
            specs.append((url, fetch_spec(url, fresh, exit_on_error=False)))
        except RuntimeError as e:
            print(f"- {e}")
    if not specs:
        fail(2, "ни одна спецификация сервиса недоступна")
    return specs


def server_base(spec):
    """Базовый адрес сервера из OpenAPI 3 (servers[0].url), например с префиксом /search."""
    servers = spec.get("servers") or []
    return servers[0].get("url", "") if servers else ""


def cmd_find(method, path, fresh):
    found = 0
    for svc, info in load_registry().items():
        if not info.get("openapi"):
            print(f"- {svc}: нет OpenAPI, не проверен")
            continue
        for url in spec_urls(info):
            try:
                spec = fetch_spec(url, fresh, exit_on_error=False)
            except RuntimeError as e:
                print(f"- {svc}: {e}")
                continue
            for m, p, op, _ in match_operations(spec, method.upper(), path):
                summary = (op.get("summary") or op.get("description") or "").strip().replace("\n", " ")
                print(f"{svc}: {m} {p} — {summary}")
                found += 1
    print(f"Итого: {found}")
    sys.exit(0 if found else 1)


def cmd_list():
    for svc, info in load_registry().items():
        status = ", ".join(spec_urls(info)) or "нет OpenAPI"
        print(f"{svc} — {info.get('description', '')} (aliases: {', '.join(info.get('aliases', [])) or '-'}; "
              f"repo: {info.get('repo') or '-'}): {status}")


def cmd_ops(service, fragment, fresh):
    _, urls = resolve_service(service)
    frag = (fragment or "").lower()
    found = 0
    for _, spec in load_specs(urls, fresh):
        for method, path, op, _ in operations(spec):
            summary = (op.get("summary") or op.get("description") or "").strip().replace("\n", " ")
            if frag and frag not in path.lower() and frag not in summary.lower():
                continue
            print(f"{method} {path} — {summary}")
            found += 1
    print(f"Итого: {found}")
    sys.exit(0 if found else 1)


def cmd_op(service, method, path, fresh):
    svc, urls = resolve_service(service)
    specs = load_specs(urls, fresh)
    method, wanted = method.upper(), norm_path(path)
    matches = [(url, spec, o) for url, spec in specs for o in match_operations(spec, method, path)]
    if len(matches) != 1:
        if not matches:
            print(f"ERROR: {method} {path} не найден в {', '.join(urls)}. Похожие пути:")
            tail = wanted.rsplit("/", 1)[-1]
            for _, spec in specs:
                for m, p, op, _ in operations(spec):
                    if tail and tail in p.lower():
                        print(f"  {m} {p}")
        else:
            print(f"ERROR: {method} {path} неоднозначен, уточни путь:")
            for _, _, (m, p, _, _) in matches:
                print(f"  {m} {p}")
        sys.exit(1)
    url, spec, (method, full_path, op, common_params) = matches[0]
    print(f"# {method} {full_path}  (сервис {svc}, источник {url})")
    if server_base(spec):
        print(f"server: {server_base(spec)} (полный адрес = server + путь)")
    for key in ("summary", "description"):
        if op.get(key):
            print(f"{key}: {op[key].strip()}")
    if op.get("tags"):
        print(f"tags: {', '.join(op['tags'])}")
    if op.get("deprecated"):
        print("DEPRECATED")
    printed = set()
    params = [resolve_param(spec, p) for p in common_params + op.get("parameters", [])]
    body_params = [p for p in params if p.get("in") == "body"]
    params = [p for p in params if p.get("in") != "body"]
    if params:
        print("\nПараметры:")
        for p in params:
            schema = p.get("schema", p)
            line = f"- {p.get('in')} {p.get('name')}: {type_of(schema)}"
            if p.get("required"):
                line += " *обяз*"
            extra = details(schema)
            if extra:
                line += f" [{', '.join(extra)}]"
            if p.get("description"):
                line += f" — {p['description'].strip()}"
            print(line)
            ref, child = nested_schema(spec, schema)
            if child is not None and p.get("in") == "query":
                print_fields(spec, child, 1, [ref])
    body = op.get("requestBody")
    if body:
        body = resolve_param(spec, body)
        for ctype, media in body.get("content", {}).items():
            print()
            print_schema(spec, printed, f"Тело запроса ({ctype}{', обяз' if body.get('required') else ''})", media.get("schema", {}))
    for p in body_params:
        print()
        print_schema(spec, printed, f"Тело запроса{' (обяз)' if p.get('required') else ''}", p.get("schema", {}))
    for code, resp in op.get("responses", {}).items():
        resp = resolve_param(spec, resp)
        content = resp.get("content", {})
        if not content and "schema" in resp:
            content = {"application/json": {"schema": resp["schema"]}}
        print()
        if not content:
            print(f"Ответ {code}: без тела — {resp.get('description', '').strip()}")
            continue
        for ctype, media in content.items():
            print_schema(spec, printed, f"Ответ {code} ({ctype})", media.get("schema", {}))
    sys.exit(0)


def main(argv):
    fresh = "--fresh" in argv
    args = [a for a in argv if a != "--fresh"]
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0)
    cmd = args[0]
    if cmd == "list":
        cmd_list()
    elif cmd == "find" and len(args) == 3:
        cmd_find(args[1], args[2], fresh)
    elif cmd == "ops" and len(args) in (2, 3):
        cmd_ops(args[1], args[2] if len(args) == 3 else None, fresh)
    elif cmd == "op" and len(args) == 4:
        cmd_op(args[1], args[2], args[3], fresh)
    else:
        fail(1, "неверные аргументы, см. py api-contract.py --help")


if __name__ == "__main__":
    main(sys.argv[1:])
