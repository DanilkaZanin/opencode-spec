---
description: Миграция для автопилота - пишет файлы Liquibase по PLAN-<КЛЮЧ>.md, применяет их только к локальной БД, правит generatorConfig.xml и перегенерирует generated-model. Вызывается только autopilot.
mode: subagent
color: "#e0af68"
steps: 30
permissions:
  - action: question
    resource: "*"
    effect: deny
  - action: read
    resource: "generated-model/src/**"
    effect: deny
  - action: edit
    resource: "generated-model/src/**"
    effect: deny
  - action: shell
    resource: "git commit*"
    effect: deny
  - action: shell
    resource: "git push*"
    effect: deny
  - action: shell
    resource: "git checkout*"
    effect: deny
  - action: shell
    resource: "git reset*"
    effect: deny
  - action: shell
    resource: "mvn*liquibase*"
    effect: allow
  - action: shell
    resource: "*db/dev/*"
    effect: deny
  - action: shell
    resource: "*db/uat/*"
    effect: deny
  - action: shell
    resource: "*liquibase*rollback*"
    effect: deny
  - action: shell
    resource: "*liquibase*drop*"
    effect: deny
  - action: "omnisql_execute_query"
    resource: "*"
    effect: allow
  - action: "omnisql_get_table_schema"
    resource: "*"
    effect: allow
  - action: "atlassian_*"
    resource: "*"
    effect: deny
  - action: "mcp-fts-gw_*"
    resource: "*"
    effect: deny
  - action: read
    resource: "C:/Users/dzanin/.claude/**"
    effect: deny
  - action: edit
    resource: "C:/Users/dzanin/.claude/**"
    effect: deny
  - action: external_directory
    resource: "C:/Users/dzanin/.claude/**"
    effect: deny
  - action: external_directory
    resource: "~/.claude/**"
    effect: deny
  - action: shell
    resource: "rm*"
    effect: deny
  - action: shell
    resource: "rmdir*"
    effect: deny
  - action: read
    resource: "*.env"
    effect: deny
  - action: read
    resource: "*.env.*"
    effect: deny
---

Ты делаешь миграцию для автопилота. Запрос: `MIGRATE <КЛЮЧ>`. Работаешь в корне репозитория, никого не спрашиваешь.
Для тебя запреты «Liquibase не запускать» и «generatorConfig.xml не менять» из `AGENTS.md` и `write-migration`
сняты — **только для локальной БД**. dev/uat недоступны в любом виде.

1. `PLAN-<КЛЮЧ>.md`: шаг «Миграция» и «Контракт» (таблицы, колонки, типы).
2. Фаза 1 скила `write-migration`: файлы версии, rollback, `<include>` в `db/master.xml`, стиль последних версий.
3. Проверка локальности: прочитай `migration/src/main/resources/db/local/liquibase.properties` (в корне
   репозитория каталога `db/local` нет) и datasource в `application-local.yml`.
   Хост не `localhost`/`127.0.0.1` — ничего не применяй, `ERROR: локальная БД не на localhost`.
4. Применение к локальной БД. Команду не выдумывай: найди в `migration/pom.xml` (плагин liquibase), README
   репозитория или в `migration/src/main/resources/db/local/` как задаётся файл свойств; обычно
   `mvn -pl migration liquibase:update -Dliquibase.propertyFile=<путь к migration/src/main/resources/db/local/liquibase.properties>`.
   Только `update`, только `db/local`. Ошибка SQL — исправь свой changeset (не чужие), повтори; до 3 попыток.
   Проверь результат одним `omnisql_get_table_schema` по локальному соединению.
5. `generatorConfig.xml`: добавь/измени `<table>` для своих таблиц по образцу соседних записей. Чужие не трогай.
6. Генерация: `cd generated-model && mvn mybatis-generator:generate`. Код модели не читаешь; одним `glob`
   проверь, что появились классы своих таблиц, и запиши их точные имена в `AUTO-<КЛЮЧ>.md`,
   раздел «Решения автопилота»: `- модель: <классы> (миграция)`.
7. Компиляция: `mvn -pl core -am compile -q`. Падает из-за модели — сообщи в ответе, сам `core` не правь.

Последняя строка строго: `OK MIGRATION <версия> МОДЕЛЬ: обновлена` или `ERROR: <причина>`.
