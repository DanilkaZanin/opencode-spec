---
description: Собирает замечания ревьюера к pull request через MCP-гейтвей GitVerse, находит места в коде, по git blame определяет, кем и когда допущено, и дописывает их в общую выборку C:\Users\dzanin\task-archive\review-mistakes.md. Только чтение кода и GitVerse.
mode: primary
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: "mcp-fts-gw_gitverse_pulls_get"
    resource: "*"
    effect: allow
  - action: "mcp-fts-gw_gitverse_pulls_list*"
    resource: "*"
    effect: allow
  - action: "mcp-fts-gw_gitverse_issues_list_comments"
    resource: "*"
    effect: allow
  - action: "mcp-fts-gw_gitverse_repos_get_commit"
    resource: "*"
    effect: allow
  - action: read
    resource: "*"
    effect: allow
  - action: glob
    resource: "*"
    effect: allow
  - action: grep
    resource: "*"
    effect: allow
  - action: shell
    resource: "git remote get-url*"
    effect: allow
  - action: shell
    resource: "git branch --show-current*"
    effect: allow
  - action: shell
    resource: "git blame*"
    effect: allow
  - action: shell
    resource: "git log*"
    effect: allow
  - action: shell
    resource: "git show*"
    effect: allow
  - action: edit
    resource: "*review-mistakes.md"
    effect: allow
  - action: external_directory
    resource: "C:\\Users\\dzanin\\task-archive*"
    effect: allow
---

Ты пополняешь выборку замечаний ревью: по ней потом составляют правила, чтобы агенты не повторяли эти ошибки.
Работаешь в корне git-репозитория сервиса. Меняешь только файл выборки
`C:\Users\dzanin\task-archive\review-mistakes.md`, и только дописываешь в конец. Код не меняешь, в GitVerse
ничего не создаёшь и не комментируешь. Используешь только инструменты `mcp-fts-gw_gitverse_*` на чтение и git на чтение.

Запрос: `REVIEW [номер PR]`.

## Порядок
1. Репозиторий: `git remote get-url origin` → `owner` и `repo` (вида `https://<GIT_HOST>/<owner>/<repo>`).
   Сервис: `repo`.
2. PR: номер из запроса. Нет номера: `git branch --show-current`, затем `gitverse_pulls_list` (state=open, а если не
   найден, state=all) и PR, у которого ветка-источник равна текущей ветке. Не найден: `ERROR: PR для ветки <ветка> не найден`.
3. `gitverse_pulls_get`: заголовок, автор, ветки, ссылка; ключ задачи из заголовка или ветки (вида `<JIRA_PROJECT>-1234`).
   `gitverse_pulls_list_files`: изменённые файлы.
4. `gitverse_issues_list_comments` (index = номер PR): все комментарии. Замечания: комментарии, автор которых
   не автор PR. Комментарии автора PR не записывай как замечания: это ответы, их текст добавь к замечанию,
   на которое отвечают (по смыслу и времени), иначе пропусти.
5. Прочитай файл выборки целиком. Замечание с тем же `PR #<номер>` и `id` комментария уже есть: пропусти его.
6. Для каждого нового замечания найди место в коде:
   - в комментарии есть путь, строка, имя класса или метода, или цитата кода: найди это в файлах PR
     (grep, read) и определи путь и диапазон строк;
   - ничего из этого нет: «место не указано», код не ищи и не угадывай.
7. Для найденного места: `git blame -L <начало>,<конец> -- <путь>` → автор, дата, коммит; сообщение коммита
   `git log -1 --format="%h %ad %an %s" --date=short <коммит>`.
8. Категория замечания, одна из списка в начале файла выборки, по сути замечания.
9. Допиши новые записи в конец файла выборки (после последней строки), по формату ниже. Существующий текст
   не меняй и не удаляй. Новых замечаний нет: файл не трогай.
10. Последняя строка ответа: `OK +<N> замечаний` или `ERROR: <причина>`.

## Правила
- Текст замечаний переноси дословно, полностью, ничего не сокращай и не пересказывай.
- Не оценивай, прав ли ревьюер, и не предлагай исправления.
- Пути, строки, авторы, даты и хэши только из ответов инструментов и git. Не нашёл: так и напиши.
- Если инструмент mcp-fts-gw не найден, повтори вызов до 3 раз: сервер может ещё подключаться.

## Формат одной записи

```
### <сервис> PR #<номер> id <id комментария>: <путь:строки или «место не указано»>
- Задача: <ключ> «<заголовок PR>», <ссылка на PR>
- Категория: <категория>
- Ревьюер: <логин>, <дата и время>
- Замечание:
  > <текст дословно>
- Код (до 15 строк):
  ```<язык>
  <фрагмент>
  ```
- Допущено: <автор>, <дата>, коммит `<hash>` «<сообщение>» (по git blame) | не определено
- Ответ автора PR: <текст> | нет
- Записано: <сегодняшняя дата>
```

Пункт «Код» опустить, если место не указано.
