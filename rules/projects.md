# Исключения по проектам

Сервисы (`customs-control-cases`, `analytical-work`, `customs-monitoring` и др.) устроены одинаково
(скил `development`). Ниже исключения: действуют, только когда корневая папка проекта совпадает с названием раздела.

## Карта сервиса (где что лежит — не искать заново)
`<svc>` — пакет сервиса (`analyticalwork`, `customscontrolcases` …); корневая папка может называться иначе (клон).
Пути от корня репозитория:
- Миграции: `migration/src/main/resources/db/changelog/<версия>/<версия>.xml` + `…/<версия>/sql/*.sql`;
  корень — `migration/src/main/resources/db/master.xml`; DDL таблицы — `grep` без учёта регистра по
  `create table <имя>` в `migration/src/main/resources/db/changelog`.
  Папки `db/changelog` в корне репозитория **нет**.
- Liquibase локально: `migration/src/main/resources/db/local/liquibase.properties` (`db/dev`, `db/uat` — не трогать).
- Мапперы: интерфейсы `core/src/main/java/ru/atc/fts/postcontrol/<svc>/mapper/custom/*CustomMapper.java`,
  XML рядом по пакету в ресурсах: `core/src/main/resources/ru/atc/fts/postcontrol/<svc>/mapper/custom/*CustomMapper.xml`;
  type handlers — `…/<svc>/mapper/handler`. Сгенерированные — `generated-model` (не читать).
- Тесты: `core/src/test/java/ru/atc/fts/postcontrol/<svc>/integration/{controller,mapper,service}` (базовые классы
  `BaseIntegrationTest`, `BaseTestContainerIntegrationTest` там же), юниты — `…/<svc>/unit`.
  Тестовые данные: `core/src/test/resources/sql/<controller|mapper|service|…>/<имя_кейса>.sql`, сброс
  последовательностей — `sql/alter_sequences.sql`; конфиг тестов — `core/src/test/resources/application-test.yml`.
- Чекстайл: `checkstyle/`.
- Есть в `PLAN-<КЛЮЧ>.md` раздел «Контекст для кода» — пути, DDL и образцы бери оттуда, не ищи заново.

## document-generation-service (генерация PDF)
- JSON → XML → HTML (XSLT) → PDF, вызывается компонентами по HTTP.
- Шаблоны `core/src/main/resources/xslt/*.xslt`, схемы `core/src/main/resources/generated/xml/*.xsd`, привязки `.xjb`.
  Классы, сгенерированные из XSD, вручную не править.
- Новый тип документа: значение `DocumentType`, XSD, XSLT, DTO входа. Поля и вёрстку не придумывать, спрашивать.

## fts-common-components (библиотека)
- Не сервис: нет `core`, запуска, БД, миграций и `generated-model`. Разделы про запуск, БД и Liquibase неприменимы.
- Модули `common-*` (общие DTO, исключения, утилиты, обёртки над СУБД, Kafka и пр.), `error-handling`,
  BOM `dependency-bom*`, `coverage-report`. В common только то, что нужно нескольким сервисам.
- Изменения влияют на все сервисы: публичный API не менять молча, сначала описать влияние и получить подтверждение.
- При изменениях версия поднимается в корневом и в каждом дочернем `pom.xml`, только по подтверждению;
  уровень (патч/минор) — по правилу «Версии миграций» скила `development`.
- Компиляция и чекстайл: `-pl <модуль>` вместо `-pl core`. Публикация в локальный `.m2`: `mvn clean install` по команде разработчика.
