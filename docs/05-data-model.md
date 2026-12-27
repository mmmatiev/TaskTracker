# Axis Vector · 1.5. Хранение данных

Проектная спецификация MVP с расширениями до Full. Основание — [функциональный объём](02-11-mvp.md), [архитектура](03-architecture.md), [развёртывание](03-operations.md), [надёжность](02-10-nonfunctional-requirements.md) и [общий контракт этапов 1.5–1.6](05-06-contract.md). Схема предназначена для реализации в Core API через Alembic и psycopg. Все численные параметры хранения, лимиты и индексы являются исходными решениями для испытаний. Ревизии 001–006 есть в репозитории. Поручения, попытки и решения миграциями ещё не заведены. Нагрузочные испытания не выполнялись.

## 1. Распределение данных между хранилищами

| Система | Назначение | Владелец и гарантия |
|---|---|---|
| PostgreSQL | Учётные записи, доступ, настройки, проекты, задачи, интервалы, поручения, решения, версии результатов, история, курсор изменений, исходы команд и outbox | Core API. Авторитетное состояние, транзакции и восстановление |
| Redis | Кэш повторных чтений с TTL | Core API. Восстанавливаемый из PostgreSQL, потеря ключей допустима |
| RabbitMQ | Задания `series.expand` и результаты `series.expanded` | Core API и Worker с разными полномочиями. Подтверждаемая доставка с возможными повторами |
| Том PostgreSQL, внешнее хранилище копий | Данные БД, ежедневная базовая копия и архив WAL | Инфраструктура. Порядок восстановления описан в [1.3](03-operations.md) |

Worker не хранит прикладное состояние. MCP Service вызывает Core, Web получает данные по API. Для ежедневной работы и учебного стенда применяется одна схема PostgreSQL. Отказ Redis, Worker или RabbitMQ не отменяет фиксированные изменения PostgreSQL. В MVP тексты, Markdown и ссылки помещаются непосредственно в БД, загрузки вложений появятся в Full.

## 2. Соглашения PostgreSQL

- Идентификаторы объектов — `uuid`, в API сериализуются строкой. Связи — внешние ключи (FK), обязательные атрибуты — `NOT NULL`. В таблицах ниже `?` обозначает допускаемое `NULL`, PK — первичный ключ, UQ — уникальное ограничение. Отметки времени — `timestamptz`, получаемые от Core/БД, с UTC внутри и RFC 3339 со смещением в контракте. Даты — `date`, локальные часы — `time without time zone`, часовой пояс — имя зоны IANA (`text`).
- В MVP развёртывание содержит одно `workspace` и одного Owner. За пространство отвечает `workspace_id`. Во всех предметных таблицах он входит в область объектов, включая дочерние записи. Объекты с UUID получают PK `id` и UQ `(workspace_id, id)` для составного FK. Связи с проектом, задачей, попыткой и редакциями проверяют также их принадлежность пространству и родителю. Дочерние записи не могут ссылаться на чужое пространство. В таблицах с составным PK ниже отдельный UUID не требуется.
- Версионируемые строки имеют `version bigint CHECK (version >= 1)`, начальное значение 1. При правке блокируем строку и увеличиваем версию на единицу. `task.version` относится ко всей карточке, её чек-листу, комментариям, условиям поручения, попыткам, решениям и результатам. Для связанных календарных правок увеличиваются версии задачи и интервала, `interval.version` и `series.version` независимы. Проекты, разделы, пользователи и настройки имеют собственные версии. Номер результата и редакции документа обозначает порядковый номер неизменяемой записи.
- Перечисления MVP — `text` с `CHECK` по допустимым значениям. Значимые отношения храним в отдельных FK. `jsonb` применяем для типизированного снимка условий, структурируемых вариантов решения, параметров серии/события и исторических данных. Для каждого такого поля Core проверяет схему, размер и допустимые ключи. Ключевые предикаты состояния и ограничения уникальности используют типизированные столбцы.
- Обязательные для выхода на MVP размеры текста и списков задаёт [REST-контракт](06-api.md). Хранение учитывает лимиты API. Служебные времена и инициатор устанавливаются сервером. `created_at`, `updated_at` и `created_by` в таблицах ниже указываются для соответствующих бизнес-объектов. Изменяемые объекты отражают последнее время изменения, полная предыдущая информация сохраняется в истории.
- По умолчанию удаление по FK запрещено (`RESTRICT`/`NO ACTION`). `CASCADE` допускается при контролируемой окончательной очистке для собственных технических дочерних строк, например настроек или вариантов расписания. Пользовательские «удалить» и «архивировать» — отдельные логические операции. Принятые результаты, редакции, авторство и факты попыток сохраняются вместе со ссылками.

## 3. ER-модель MVP

Ниже три связанных фрагмента одной реляционной модели. Повторяющиеся `WORKSPACE`, `APP_USER`, `TASK`, `ATTEMPT`, `CALENDAR_INTERVAL` и `RESULT_VERSION` обозначают те же сущности. Полный состав атрибутов и межтабличные ограничения приведены после схем.

### 3.1. Учётные записи, проекты и задачи

```mermaid
erDiagram
    WORKSPACE ||--|{ APP_USER : contains
    WORKSPACE ||--o{ PROJECT : includes
    WORKSPACE ||--o{ TASK : includes
    APP_USER ||--|| USER_SETTINGS : configures
    USER_SETTINGS ||--o{ WORK_HOURS : defines
    APP_USER ||--o| OWNER_CREDENTIAL : authenticates
    APP_USER ||--o{ USER_SESSION : opens
    APP_USER ||--o{ AGENT_TOKEN : owns
    AGENT_TOKEN ||--o{ MCP_AUTH_CONTEXT : authorizes
    APP_USER ||--o{ ACCESS_GRANT : receives
    PROJECT o|--o{ ACCESS_GRANT : scopes
    TASK o|--o{ ACCESS_GRANT : scopes
    APP_USER o|--o{ ACCESS_GRANT : calendar_scope
    PROJECT ||--o{ PROJECT_SECTION : groups
    PROJECT ||--|{ PROJECT_CONTEXT_REVISION : versions
    APP_USER ||--o{ PROJECT_CONTEXT_REVISION : writes
    PROJECT o|--o{ TASK : includes
    PROJECT_SECTION o|--o{ TASK : organizes
    TASK o|--o{ TASK : parent
    APP_USER ||--o{ TASK : creates
    APP_USER o|--o{ TASK : responsible
    TASK ||--o{ CHECKLIST_ITEM : contains
    TASK ||--o{ TASK_COMMENT : discusses
    TASK ||--o{ TASK_LINK : references
    APP_USER ||--o{ TASK_COMMENT : writes

    WORKSPACE {
        uuid id PK
        bigint version
        bigint change_position
        bigint access_revision
        boolean agents_suspended
    }
    APP_USER {
        uuid id PK
        uuid workspace_id FK
        string role
        string state
        bigint version
    }
    PROJECT {
        uuid id PK
        string name
        string status
        bigint version
    }
    PROJECT_CONTEXT_REVISION {
        uuid project_id PK, FK
        bigint revision PK
        uuid author_id FK
        text markdown
    }
    ACCESS_GRANT {
        uuid id PK
        uuid user_id FK
        string permission
        string effect
        string scope_kind
    }
    TASK {
        uuid id PK
        uuid parent_id FK
        uuid project_id FK
        string title
        string status
        bigint version
    }
```

### 3.2. Поручение, календарь и повторение

```mermaid
erDiagram
    TASK ||--o| ASSIGNMENT : delegated
    ASSIGNMENT ||--o{ ATTEMPT : attempted
    APP_USER ||--o{ ATTEMPT : executes
    PROJECT_CONTEXT_REVISION o|--o{ ATTEMPT : accepted_context
    ASSIGNMENT ||--o{ ASSIGNMENT_MATERIAL : allows
    ATTEMPT ||--o{ ATTEMPT_MATERIAL : freezes
    TASK_LINK ||--o{ ASSIGNMENT_MATERIAL : refers
    TASK_LINK ||--o{ ATTEMPT_MATERIAL : refers
    ATTEMPT ||--o{ RESULT_VERSION : submits
    TASK ||--o{ DECISION : requires
    ATTEMPT ||--o{ DECISION : concerns
    RESULT_VERSION o|--o{ DECISION : reviews
    APP_USER ||--o{ DECISION : opens
    APP_USER ||--o{ DECISION : answers_for
    CALENDAR_INTERVAL o|--o{ DECISION : reschedules
    APP_USER ||--o{ CALENDAR_INTERVAL : occupies
    TASK o|--o{ CALENDAR_INTERVAL : plans
    ASSIGNMENT o|--o{ CALENDAR_INTERVAL : reserves
    ATTEMPT o|--o{ CALENDAR_INTERVAL : binds_attempt
    RESULT_VERSION o|--o{ CALENDAR_INTERVAL : binds_result
    WORKSPACE ||--o{ SERIES : schedules
    SERIES ||--|{ SERIES_REVISION : versions
    SERIES ||--o{ SERIES_OCCURRENCE : generates
    TASK o|--o| SERIES_OCCURRENCE : instantiated_as
    SERIES_REVISION ||--o{ SERIES_WINDOW : calculates
    SERIES_REVISION ||--o{ SERIES_OCCURRENCE : originally_generated

    ASSIGNMENT {
        uuid id PK
        uuid task_id FK, UK
        jsonb terms
    }
    ATTEMPT {
        uuid id PK
        uuid assignment_id FK
        int number
        uuid agent_id FK
        string state
        jsonb terms_snapshot
    }
    RESULT_VERSION {
        uuid id PK
        uuid attempt_id FK
        int number
        text markdown
    }
    DECISION {
        uuid id PK
        uuid task_id FK
        uuid attempt_id FK
        uuid result_version_id FK
        string kind
        string status
    }
    CALENDAR_INTERVAL {
        uuid id PK
        uuid participant_id FK
        string kind
        timestamptz starts_at
        timestamptz ends_at
        bigint version
    }
    SERIES {
        uuid id PK
        bigint version
        string state
    }
    SERIES_REVISION {
        uuid series_id PK, FK
        bigint version PK
        string timezone
        string frequency
    }
    SERIES_OCCURRENCE {
        uuid series_id PK, FK
        date occurrence_date PK
        uuid task_id FK, UK
        string state
    }
```

### 3.3. История и инфраструктурные таблицы

```mermaid
erDiagram
    WORKSPACE ||--o{ HISTORY_EVENT : records
    WORKSPACE ||--o{ CHANGE_ENTRY : sequences
    WORKSPACE ||--o{ AUDIT_EVENT : audits
    WORKSPACE ||--o{ COMMAND_RECEIPT : deduplicates
    WORKSPACE ||--o{ OUTBOX_EVENT : publishes
    WORKSPACE ||--o{ INBOX_EVENT : consumes
    APP_USER o|--o{ HISTORY_EVENT : actor
    APP_USER o|--o{ AUDIT_EVENT : actor
    APP_USER ||--o{ COMMAND_RECEIPT : actor
    TASK o|--o{ HISTORY_EVENT : task_history
    SERIES_WINDOW ||--o{ OUTBOX_EVENT : dispatches
    SERIES_WINDOW o|--o{ INBOX_EVENT : applies

    HISTORY_EVENT {
        uuid id PK
        string entity_kind
        uuid entity_id
        string action
        timestamptz occurred_at
    }
    CHANGE_ENTRY {
        uuid workspace_id PK, FK
        bigint position PK
        uuid entity_id
        bigint entity_version
    }
    AUDIT_EVENT {
        uuid id PK
        uuid actor_id FK
        string action
        string outcome
        uuid operation_id
    }
    COMMAND_RECEIPT {
        uuid id PK
        uuid actor_id FK
        uuid idempotency_key
        string operation
        bytea fingerprint
    }
    OUTBOX_EVENT {
        uuid id PK
        uuid window_id FK
        string routing_key
        string status
    }
    INBOX_EVENT {
        uuid workspace_id PK, FK
        string consumer PK
        uuid event_id PK
        string outcome
    }
```

## 4. Состав таблиц и правила предметной области

### 4.1. Пространство, доступ и настройки

| Таблица | Атрибуты сверх общих идентификаторов | Ключи и ограничения |
|---|---|---|
| `workspace` | `owner_id`, `version`, `agents_suspended boolean`, `change_position bigint DEFAULT 0`, `access_revision bigint DEFAULT 1`, `created_at` | Начальная установка в одной транзакции создаёт пространство и его владельца (отложенный FK на `app_user`), ровно один Owner. `change_position >= 0`, `access_revision >= 1`. `workspace.version` проверяется при изменении общего переключателя агентов, отдельно от `user_settings.version` владельца. В MVP запрет второго пространства |
| `app_user` | `display_name`, `role owner/viewer/executor`, `state active/suspended/revoked`, `version`, `update_interval_minutes? int`, `last_contact_at?`, `created_at`, `updated_at` | Один Owner на пространство (частичный UQ). Owner не может быть отозван через обычный CRUD. `agent_id` по всей схеме — ссылка на `app_user.id` с ролью не Owner. Удаление агента логическое. `update_interval_minutes` — положительный ожидаемый интервал обновлений, `NULL` означает отсутствие такого ожидания. Изменение грантов, настроек агента, выдача/отзыв токена увеличивают `app_user.version` |
| `owner_credential` | `user_id PK/FK`, `login`, `password_verifier`, `changed_at` | Нормализованный логин UQ. FK с проверкой роли Owner. Проверочное значение пароля содержит параметры алгоритма и соль, пароль в открытом виде не хранится |
| `user_session` | `user_id`, `secret_verifier`, `csrf_verifier`, `created_at`, `last_seen_at`, `expires_at`, `revoked_at?` | UQ проверки случайного секрета. При повторном чтении сессии Core должен иметь возможность воспроизвести CSRF-токен по предъявленному секрету действующей сессии и серверному ключу. В БД остаётся проверочное значение. Срок позднее создания, абсолютный TTL 24 ч, бездействие 2 ч от `last_seen_at`. При смене/восстановлении пароля отзываются все действующие сессии |
| `agent_token` | `user_id`, `secret_verifier?`, `created_at`, `expires_at?`, `revoked_at?` | Только агент. Проверочное значение обязательно для действующего токена, после отзыва допускается очистка. Секрет показывается однократно при выдаче. Частичный UQ `(user_id) WHERE revoked_at IS NULL` для единственного текущего токена. При замене прежняя запись отзывается, создаётся следующая |
| `mcp_auth_context` | `token_id`, `user_id`, `context_verifier`, `service_identity`, `requested_operation`, `created_at`, `expires_at` | Контекст MCP со сроком до 60 с, UQ `context_verifier`. Ссылка ведёт на токен того же пользователя. При каждом использовании проверять срок, привязку к идентичности сервиса и запрошенной операции, состояние токена, пользователя и пространства |
| `access_grant` | `user_id`, `permission`, `effect allow/deny`, `scope_kind workspace/project/task/participant`, `project_id?`, `task_id?`, `participant_id?`, `created_by`, `created_at` | `CHECK` ровно одного FK для соответствующей области; для workspace все три `NULL`. `UNIQUE NULLS NOT DISTINCT (workspace_id, user_id, permission, scope_kind, project_id, task_id, participant_id)` при PostgreSQL ≥ 15, либо эквивалентные частичные UQ. Эффект обновляется владельцем в одной транзакции |
| `user_settings` | `user_id PK/FK`, `timezone`, `week_start smallint 1..7`, `version`, `updated_at` | Одна запись на пользователя; начальный пояс и начало недели задаются при установке/создании аккаунта. Проверять IANA и ISO дни недели |
| `work_hours` | `settings_user_id FK`, `weekday smallint`, `starts_local time`, `ends_local time` | PK `(settings_user_id, weekday, starts_local)`, `starts_local < ends_local`, граница полуночи представляется двумя интервалами с поддержкой `time '24:00'`. Запрет пересечения интервалов одного дня в Core под блокировкой настроек, изменение повышает `user_settings.version` |

Owner имеет полномочия во всём пространстве. Для Viewer чтение разрешённых записей, для Executor операции над собственным текущим поручением. При изменении разрешений, токена или настроек агента сверяются версии аккаунта и повышается `app_user.version`, для настроек владельца — `user_settings.version`. `last_progress_at` агента вычисляется как максимум `attempt.last_activity_at` по его попыткам. Дополнительные разрешения определены в [1.2.5](02-05-users-and-access.md) и [матрице разрешений](05-06-contract.md). В MVP входят `read_project`, `read_task`, `read_terms`, `create_task`, `read_busy`, `propose_reschedule`, `change_due`, `assign_task`. Явный `deny` выигрывает. Scope `task` позволяет владельцу явно разрешить чтение условий личной задачи, `participant` ограничивает календарные полномочия участником. Доступ `workspace` не открывает чужие приватные входящие автоматически. Перед назначением Core проверяет доступ к условиям, разрешённым материалам и требуемому контексту. Для передачи только условий доступ к проекту целиком не требуется. Публичная ссылка на UUID не даёт разрешения. `assign_task` позволяет уполномоченному агенту назначить ранее не назначенную работу доступному агенту. При первом назначении можно задать условия и доступные материалы с фиксацией автора; при повторном используются исходные условия. Уже активное поручение агент не делегирует. Правила управления доступом и выбора проверяющего остаются у владельца. Для технической истории состояния аккаунта применяется логическое сохранение пользователя, физического удаления агента в MVP нет.

### 4.2. Проекты и контекст

| Таблица | Атрибуты | Ключи и ограничения |
|---|---|---|
| `project` | `name`, `goal?`, `description_md?`, `status active/completed/archived`, `due_date?`, `due_at?`, `due_timezone?`, `current_context_revision bigint`, `version`, `created_by`, `created_at`, `updated_at` | FK `(workspace_id, id, current_context_revision)` на редакцию проекта, проверка формы срока (§4.3). Вычисляемый прогресс не хранится |
| `project_section` | `project_id`, `name`, `sort_order bigint`, `version`, `archived_at?`, `created_at`, `updated_at` | FK на проект, UQ `(workspace_id, project_id, id)` для связи с задачами. Сортировка `(sort_order,id)` даёт устойчивый порядок |
| `project_context_revision` | `project_id`, `revision bigint`, `author_id`, `markdown text`, `sources jsonb`, `created_at` | PK `(workspace_id, project_id, revision)`, `revision >= 1`. Указатель текущей редакции проекта проверять отложенным FK, чтобы начальную редакцию и проект можно было создать в одной транзакции. Новая редакция добавляется неизменяемой строкой, указатель проекта меняется атомарно. Только Owner создаёт редакции. При создании проекта записывается пустая редакция 1 с пустым перечнем источников, указатель и редакция фиксируются совместно |

Смена проекта задачи проверяет область доступа к ней, родителю, всему перемещаемому поддереву, условиям поручений и материалам. Дерево и права остаются согласованными после переноса. Раздел принадлежит только одному проекту. Архивирование или завершение проекта не завершает активные поручения. Старая редакция контекста остаётся доступной лишь по действующим правам на проект и редакцию.

Перед архивированием раздела и при записи шаблона под блокировкой пространства проверить все применимые с сегодняшнего дня редакции, включая отложенные изменения. Если шаблон ещё может создать задачу в разделе, вернуть `SECTION_IN_USE` без переноса задач. Сначала изменить будущий шаблон или остановить серию. Исторические редакции неизменяемы. При расчёте ранее незаполненных прошлых дат, если раздел уже архивирован, оставить `section_id=NULL` в исходном проекте. Ссылка на архивный раздел допустима только в историческом снимке. При создании или правке шаблона запрещать выбор уже архивированного раздела. Границу дня определять в часовом поясе серии.

### 4.3. Задачи

| Таблица | Атрибуты | Ключи и ограничения |
|---|---|---|
| `task` | `title`, `description_md?`, `status`, `priority smallint DEFAULT 3`, `project_id?`, `section_id?`, `parent_id?`, `assignee_id?`, `sort_order bigint`, `plan_date?`, `available_from_date?`, `available_from_at?`, `available_from_timezone?`, `due_date?`, `due_at?`, `due_timezone?`, `blocked_reason?`, `completed_at?`, `archived_at?`, `deleted_at?`, `version`, `created_by`, `created_at`, `updated_at` | `title` непустое; P1–P4 отображаются из 1..4. `status` = `planned/working/paused/blocked/review/done/cancelled`. Для раздела обязателен `CHECK (section_id IS NULL OR project_id IS NOT NULL)` и составной FK с проектом и пространством. Родитель принадлежит тому же проекту (две `NULL` также равны), `parent_id != id`. Цикл запретить в Core, рекурсивным запросом под блокировкой изменения дерева. Заблокированная задача содержит причину; `completed_at` фиксируется при завершении, при повторном открытии очищается с сохранением истории |
| `checklist_item` | `task_id`, `title`, `sort_order bigint`, `checked boolean`, `checked_by?`, `checked_at?` | Непустой текст, отметка времени и автора заполнена только для выполненного пункта. Собственная версия отсутствует, проверяется `task.version` |
| `task_comment` | `task_id`, `author_id`, `body_md text`, `links jsonb`, `created_at` | FK задачи и автора. Комментарий — отдельная неизменяемая запись MVP; изменение дополняется новым комментарием и историей. Комментарий не становится инструкцией. Увеличивает версию задачи |
| `task_link` | `task_id`, `author_id`, `url text`, `label?`, `source_kind owner_instruction/user_comment/agent_result/external_link`, `source_id? uuid`, `source_revision? bigint`, `created_at`, `retired_at?` | Ссылка и её источник неизменяемы, изменение создаёт новую ссылку. Список `sources` у редакций и `links` у комментариев и результатов используют формат `Source` (§3 REST-контракта). `source_id` и `source_revision` сопоставляются с полями `Source.source_id` и `Source.revision`, их тип и принадлежность проверяет Core по `source_kind`. Для прямых внешних ссылок эти ссылки на внутренние источники могут отсутствовать. Выведенную из актуального набора запись сохранять, если на неё ссылаются условия, версия результата или история. URL рассматривается как ссылка для чтения пользователем, автоматического скачивания в MVP нет |

Если задача без проекта и создана владельцем, она находится в его приватных входящих. Уполномоченный агент может видеть созданные им личные записи. Явно доступное поручение без проекта открывает лишь разрешённые условия, личные входящие владельца остаются закрытыми. Автор определяется по `created_by`, связь с исполнителем не даёт новых прав. При создании личной задачи ответственный по умолчанию её создатель. Фильтры и переход по прямой ссылке применяют те же ограничения.

План на день хранится в `task.plan_date`. Точная запись в расписании задаётся `calendar_interval` типа `task_plan`. Для одного MVP-дела существует максимум один действующий интервал работы. При размещении точного плана поле `plan_date` очищается атомарно. Для даты доступности и дедлайна используется выбор между локальной датой и моментом (`available_from_date` XOR `available_from_at`, `due_date` XOR `due_at`, либо обе части конкретной характеристики `NULL`). Если выбрана дата, требуется соответствующая IANA-зона. Доступность с даты наступает с её начала, дедлайн с датой — на границе начала следующего дня в заданной зоне. `due_at` может храниться одновременно с `plan_date` или календарным интервалом. Значения сравниваются по их назначению. Размещение после дедлайна допустимо с отображением конфликта владельцу. При смене отображаемой зоны локальные даты остаются неизменными.

Архивация и корзина не маскируют состояния попыток. Для удаления активной задачи требуется явное прекращение поручения в той же транзакции. Корзина хранит `deleted_at` (`trashed_at` в API); восстановление не возобновляет старую попытку. Завершение родителя при открытых подзадачах требует подтверждения и не меняет состояния дочерних задач. Результат и прогресс дочерних задач вычисляются отдельно от последнего процента агента.

### 4.4. Поручения, попытки, результаты и решения

Физическая схема М4 задана [миграцией 008](../services/core/migrations/008_assignments.sql). В ней одна запись assignment на задачу, снимок условий хранится также в каждой attempt. Частичный уникальный индекс ограничивает число одновременно открытых попыток. Таблицы результатов и решений ниже относятся к М5.

| Таблица | Атрибуты | Ключи и ограничения |
|---|---|---|
| `assignment` | `task_id`, `terms jsonb` (`expected_result_md`, `acceptance_criteria`, `restrictions_md`, `review_duration_minutes`, `update_interval_minutes`), `reviewer_id`, `created_by`, `updated_by`, `created_at`, `updated_at` | UQ `task_id`. Для MVP проверяющий — Owner. Ожидаемые результат и критерии обязательны. Владелец может изменить условия при новом назначении; изменение уже согласованных условий требует закрытия активной попытки и повторного назначения. Входные `Terms.materials` хранятся нормализованно в `assignment_material`, `reviewer_id` — отдельным FK |
| `assignment_material` | `assignment_id`, `task_link_id` | PK `(assignment_id, task_link_id)`. Ссылка должна вести к разрешённому материалу из `Source[]`, нормализованному как неизменяемая запись `task_link` с информацией об исходном источнике. Для ссылки на редакцию или комментарий источником считается соответствующая версия/запись, право на неё проверяется при выдаче и чтении. Соответствие полномочиям исполнителя проверяется также при создании попытки |
| `attempt` | `assignment_id`, `number int`, `agent_id`, `reviewer_id`, `terms_snapshot jsonb`, `context_project_id?`, `project_context_revision? bigint`, `state`, `progress? smallint`, `progress_note?`, `assigned_at`, `accepted_at?`, `started_at?`, `last_activity_at?`, `closed_at?`, `close_reason?` | UQ `(assignment_id, number)`, `number >= 1`, progress 0..100. Одна активная попытка на поручение. Снимок условий неизменяем после назначения. При назначении из правил поручения и настроек агента фиксируется итоговый `update_interval_minutes` (или `NULL`), `review_duration_minutes` и проверяющий. FK `(workspace_id, context_project_id, project_context_revision)` фиксирует конкретную редакцию при принятии, оба поля заполнены совместно при наличии контекста. Исполнитель отличен от проверяющего. Допустимые состояния по §5.2 |
| `attempt_material` | `attempt_id`, `task_link_id` | PK `(attempt_id, task_link_id)`. Неизменяемый набор ссылок на момент назначения. Чтение каждой ссылки проверяет действующий доступ |
| `result_version` | `attempt_id`, `number int`, `author_id`, `markdown text`, `links jsonb`, `created_at` | UQ `(attempt_id, number)`, `number >= 1`. Автор — исполнитель попытки, версия неизменяема. Ссылки — валидированный список URL с метаданными, сохранённый целиком на момент сдачи. Сведения о приёмке находятся в решении и истории |
| `decision` | `task_id`, `attempt_id`, `result_version_id?`, `interval_id?`, `kind question/review/reschedule`, `status open/answered/accepted/rework/rejected/cancelled`, `initiator_id`, `recipient_id`, `question_md?`, `options? jsonb`, `blocking boolean`, `due_date?`, `due_at?`, `due_timezone?`, `proposal? jsonb`, `base_task_version? bigint`, `base_interval_version? bigint`, `opened_at`, `closed_at?`, `resolved_by?`, `answer? jsonb`, `resolution_reason?` | Связанная попытка принадлежит указанной задаче, версия принадлежит этой попытке. `review` требует task, attempt и result; `question` — task и attempt; `reschedule` — interval типа `review` текущей попытки и той же задачи, участник Owner, детали переноса. Форма срока (дата с IANA или момент) соответствует §4.3. Только один открытый `review` для попытки. `open` совместим лишь с отсутствием времени и автора завершения. При закрытии сохраняются исход, автор, время и при отмене причина |

Текущая попытка определяется по состоянию (`assigned`, `accepted`, `working`, `waiting`, `paused`, `review`, `rework`), при отсутствии активной попытки история всё равно доступна. Текущая версия результата внутри попытки определяется максимальным номером. Принятая версия — та, на которую ссылается `decision` типа `review` со статусом `accepted`. Для одной попытки допускается одна такая запись. Нумерацию попыток и версий выделяет Core под блокировкой задачи. В `attempt.terms_snapshot` хранится снимок условий на назначении, а в двух FK контекста — редакция, использованная при принятии. При переносе сохранять исходную пару. Сравнивать обе составляющие с текущей парой, даже когда номера редакций совпадают. При недоступности одной из пар не выдавать её или результат сравнения. Видимость исторической редакции проверяется заново.

Для `question` разрешены `open/answered/cancelled`; ответ содержит текст или выбранный вариант. Ответ или отмена последнего блокирующего вопроса переводят попытку в `paused`. Отмена не означает согласия. Перед продолжением агент подтверждает возобновление. Для `review` разрешены `open/accepted/rework/rejected/cancelled`; возврат требует замечания, окончательное отклонение — причины. Для `reschedule` разрешены `open/accepted/rejected/cancelled`; предложение хранит исходный и новый интервалы, базовую версию, параметры пересечений, отдельно адресата и инициатора. Просроченный запрос остаётся открытым до явного решения. Поля `proposal` и версия интервала обязательны для переноса. Агент получает ID, версию и время только явно доступного резерва проверки своей текущей попытки (`get_task_context` и право `propose_reschedule`). Обезличенная выдача `read_busy` не предоставляет ID других интервалов. При создании предложения сохраняются исходные версии; созданный запрос повышает `task.version`, поэтому базовая версия задачи в `proposal` соответствует снимку до открытия. При принятии проверяются ожидаемая текущая версия задачи, исходная версия и состояние резерва, а также занятость. Конфликт с другой встречей оставляет запрос открытым. При отказе или отмене не требуется версия интервала. Если сам резерв изменён, освобождён или перепривязан, отменить устаревшие предложения в той же транзакции с причиной.

### 4.5. Календарь

| Таблица | Атрибуты | Ключи и ограничения |
|---|---|---|
| `calendar_interval` | `participant_id`, `kind event/block/task_plan/review`, `title?`, `description_md?`, `task_id?`, `assignment_id?`, `attempt_id?`, `result_version_id?`, `starts_at`, `ends_at`, `timezone`, `state active/released`, `review_binding? provisional/bound/needs_confirmation/finished`, `pending_attempt_id?`, `pending_result_version_id?`, `version`, `created_by`, `created_at`, `updated_at`, `released_at?` | `starts_at < ends_at`, освобождение не удаляет историю. `task_plan` требует task, а `review` — task, assignment и attempt. `event/block` имеют собственное название и не требуют задачи. Привязка результата проверки ведёт к указанной попытке. Для `needs_confirmation` хранится кандидат новой привязки; старые ссылки сохраняются до явного подтверждения. Резерв проверки в MVP имеет участника Owner |

Используются полуоткрытые интервалы `[starts_at, ends_at)`. Частичный UQ на `(task_id) WHERE kind='task_plan' AND state='active'` гарантирует один рабочий план в MVP. Для проверки отдельно ограничивается максимум один действующий незакрытый резерв для попытки (`review_binding` не `finished`), прошлые закрытые раунды сохраняют свои временные границы. При автоматической привязке результата Core проверяет версию задачи и блокирует сам резерв без передачи его закрытых данных агенту. Для явного изменения связанного интервала проверяются обе версии. Связанные календарные действия повышают `task.version` и `interval.version` и фиксируют историю. Перенос самостоятельного события или блока с отсутствующим `task_id` проверяет только версию интервала. Область видимости определяется участником, типом доступа и связанной задачей. Режим `read_busy` вычисляет объединение занятости, выводит только границы временных отрезков в разрешённом диапазоне без ID и описаний объектов.

Владелец может подтвердить пересечение событий и блоков вручную. Поэтому общий `EXCLUDE` на пересечение интервалов не применяется. Поиск конфликтов выполняется по участнику и диапазону. Перед применением Core сравнивает ожидаемые версии и актуальный набор пересечений с представленным владельцу. Если конфликт появился или изменился, требуется новое решение. Все записи календаря и часов работы одного пространства сериализуются с применением решения. При смене исполнителя прежний план не переносится новому автоматически. Если остаётся будущий или текущий активный `task_plan`, владелец сначала освобождает его явной командой с обеими версиями. До этого смена исполнителя возвращает 409. Прошедший план при смене переводится в released с сохранением участника, времени и истории. Новый план создаётся отдельно. Резерв проверки владельца имеет собственный жизненный цикл. При отмене/переназначении и замене версии резерв проверки остаётся до выбора владельца (состояние привязки `needs_confirmation` с целевой попыткой/версией при наличии). Для изменения исполнителя при активном плане применяется `409 PLAN_RELEASE_REQUIRED`. После освобождения плана повторять назначение с обновлённой версией задачи и новым ключом. Фактическое время работы учитывать отдельно. Исторический интервал можно завершить по раунду (`finished`) без удаления его из расписания прошлого времени. После ранней приёмки изменение/освобождение оставшегося резерва производится по выбору владельца. Поле `review_binding` отделяет историю привязки от текущей занятости (`state`).

«Сегодня», свободное время и «Требует моего внимания» представляют запросы в БД. Основные правила выборки:

| Выборка | Исходные данные |
|---|---|
| Мой день | Активные интервалы участника, задачи на `plan_date` и открытые задачи с истёкшим дедлайном. Отдельно строятся дорожки других разрешённых участников |
| Свободные интервалы | Локальные `work_hours`, перевод в выбранную IANA-зону, вычитание объединения активной занятости только данного участника |
| Вопросы | Открытые `decision.kind=question` с `recipient_id=owner_id` |
| Результаты | Открытые `decision.kind=review`, текущая попытка и её максимальный номер результата |
| Переносы | Открытые `decision.kind=reschedule`, адресат Owner; отдельно резерв проверки с ожидающим перепривязки состоянием |
| Проблемы | Активная попытка с истёкшим сроком ожидаемого обновления; истёкший дедлайн открытой задачи с активной попыткой без текущей сдачи на проверке (исключить `review` и личные дела); закрытая неуспешная попытка без нового назначения и решения владельца. Каждую причину показывать один раз (ключ `task_id/attempt_id/reason`) |

При смене ответственного на владельца или отмене задачи прежняя неудачная попытка перестаёт требовать его решения. В `overdue` остаётся общий список открытых просроченных дел. Факт поздней сдачи вычисляется по истории, ожидание проверки не продлевает просрочку исполнителя.

Устаревшая активность вычисляется из `attempt.last_activity_at` или момента назначения и зафиксированного интервала обновлений. `app_user.last_contact_at` относится к факту обращения в Core, а не к прогрессу. Последнее изменение этой служебной отметки допускается по возрастающему времени с ограниченной частотой, без изменения версии пользовательских настроек. Фактических затрат из состояний и планов не вычисляем.

### 4.6. Простые серии и экземпляры

| Таблица | Атрибуты | Ключи и ограничения |
|---|---|---|
| `series` | `version bigint`, `state active/stopped`, `stopped_from_date?`, `created_by`, `created_at`, `updated_at` | FK `(workspace_id, id, version)` на текущую редакцию `series_revision` (отложенный). Изменение правила, остановка или правка исключений повышает версию и создаёт редакцию. При остановке скопировать предыдущее правило и сохранить границу в stopped_from_date |
| `series_revision` | `series_id`, `version`, `frequency daily/weekly/monthly`, `weekdays? smallint[]`, `month_day? smallint`, `start_date`, `end_date?`, `timezone`, `skip_dates date[]`, `effective_from_date`, `task_template jsonb`, `created_by`, `created_at` | PK `(workspace_id, series_id, version)`, неизменяемая редакция. `end_date >= start_date` при наличии. `weekdays` уникальные ISO 1..7 и обязательны только для weekly, `month_day` 1..31 обязательна только для monthly. `skip_dates` уникальны. `effective_from_date` ограничивает применение изменений к будущим датам. Шаблон содержит `title`, `description_md`, `project_id`, `section_id`, `priority`, `links`. Повторяется локальный день, без агента и точного интервала, полномочий, истории, поручений и результатов |
| `series_occurrence` | `series_id`, `occurrence_date`, `generated_version`, `task_id?`, `state generated/skipped/superseded`, `override boolean`, `created_at`, `updated_at` | PK `(workspace_id, series_id, occurrence_date)`, UQ `task_id`, FK редакции по `generated_version`. `occurrence_date` — исходная локальная дата, стабильный ключ даже после переноса. `generated` требует задачу. Пропущенная дата может не иметь созданной карточки; если карточка существует, её связь сохраняется |
| `series_window` | `series_id`, `series_version`, `from_date`, `until_date`, `state queued/applied/obsolete/failed`, `created_at`, `applied_at?`, `last_error?` | UQ `(series_id, series_version, from_date, until_date)`. FK `(workspace_id, series_id, series_version)` на редакцию. `[from_date,until_date)` не более 31 дня, `from_date < until_date`. Повтор планирования того же окна использует ту же строку |

При создании серии Core в одной транзакции создаёт редакцию и задание расчёта ближайшего окна. Первая дата закрепляется за исходной задачей с повышением её версии. Для окон до будущей границы изменения применяется прежняя редакция согласно [общему правилу](05-06-contract.md). Worker вычисляет календарные даты на основании переданного правила, без доступа к шаблону и содержимому задачи. Месяц без выбранного числа пропускается. Для недельного правила используются ISO-дни в IANA-зоне серии. Получив ответ, Core сверяет применимость редакции к диапазону и исключения, находит или создаёт `series_occurrence` под уникальным ключом. Экземпляр с ручным изменением, отменой, завершением, историей попыток или пропуском сохраняется. Будущие автоматически созданные нетронутые экземпляры вне новой редакции помечаются `superseded` и снимаются с отображения, их исходный ключ остаётся. Если дата снова включается, Core может восстановить эту же карточку из `superseded`, сохраняя исходный идентификатор. При переносе одного экземпляра меняются план и флаг `override`, а не `occurrence_date`. Остановка прекращает создание экземпляров начиная со `stopped_from_date`. Генерация не открывает попытки и не вызывает агента.

Фоновый цикл Core регулярно планирует окно вперёд и повторно ищет незаполненные диапазоны. Начальный горизонт — ближайшие 30 локальных дней, расширение при открытии дня/недели за горизонтом. `materialized_until` для API — исключающая граница непрерывно рассчитанных окон действующей редакции; локально рассчитанное полное окно тоже учитывается, пробелы не засчитываются. При задержке Worker Core создаёт экземпляры видимого окна тем же алгоритмом с уникальным ключом. Параллельное применение результата Worker и локального расчёта создаёт одну карточку на дату. Устаревший результат не изменяет текущие записи. Одна операция изменения серии затрагивает собственную версию, а для уже существующей карточки изменяемая задача также повышает `task.version`.

## 5. Транзакционная модель PostgreSQL

### 5.1. Ограничения в БД и индексы

Пример ключевых SQL-ограничений и индексов, которые должны войти в миграции. Имена соответствуют таблицам выше. Для ссылок на несколько вложенных объектов применять составные FK (`workspace_id`, идентификатор родителя, идентификатор дочернего объекта) с соответствующими UQ. Там, где необходима проверка перехода состояния или рекурсивного дерева, Core применяет правило внутри транзакции. Ограничения самой БД защищают от дубликатов, неправильной ссылки и значения вне домена.

```sql
CREATE UNIQUE INDEX uq_attempt_active
    ON attempt (workspace_id, assignment_id)
    WHERE state IN ('assigned', 'accepted', 'working', 'waiting',
                    'paused', 'review', 'rework');

CREATE UNIQUE INDEX uq_decision_review_open
    ON decision (workspace_id, attempt_id)
    WHERE kind = 'review' AND status = 'open';

CREATE UNIQUE INDEX uq_decision_review_accepted
    ON decision (workspace_id, attempt_id)
    WHERE kind = 'review' AND status = 'accepted';

CREATE UNIQUE INDEX uq_interval_active_task_plan
    ON calendar_interval (workspace_id, task_id)
    WHERE kind = 'task_plan' AND state = 'active';

CREATE UNIQUE INDEX uq_interval_review_round
    ON calendar_interval (workspace_id, attempt_id)
    WHERE kind = 'review' AND state = 'active'
      AND review_binding IN ('provisional', 'bound', 'needs_confirmation');

CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE INDEX ix_interval_participant_range ON calendar_interval USING gist
    (workspace_id, participant_id, tstzrange(starts_at, ends_at, '[)'))
    WHERE state = 'active';
```

Дополнительно к PK, UQ и индексам внешних ключей следующие составные индексы рассчитаны на обычные чтения MVP. В запросах применять те же предикаты логического удаления, что указаны в частичных индексах.

| Таблица | Индекс и условие (B-tree, если не указано иначе) | Запрос |
|---|---|---|
| `task` | `(workspace_id, parent_id, sort_order, id) WHERE deleted_at IS NULL AND archived_at IS NULL`; `(workspace_id, project_id, section_id, status, id)` с тем же условием | Дерево и список проекта |
| `task` | `(workspace_id, created_by, id) WHERE project_id IS NULL AND deleted_at IS NULL`; `(workspace_id, assignee_id, status, id)` по живым задачам | Приватные входящие, мои поручения |
| `task` | `(workspace_id, plan_date, id) WHERE deleted_at IS NULL AND archived_at IS NULL`; два частичных `(workspace_id, due_at, id)` и `(workspace_id, due_date, id)` по живым незавершённым задачам | Сегодня, сроки, просрочки. Для срока с датой финальную проверку выполнять в зоне срока |
| `task`, `project` | GIN `pg_trgm` по нормализованному названию, для `task` также по описанию, по живым записям | MVP-поиск по подстроке. Короткий запрос ограничивается страницей и доступной областью. Без расширения допустима фильтрация доступного набора на целевом объёме. Замерить обе стратегии |
| `checklist_item` | `(workspace_id, task_id, sort_order, id)` | Чек-лист |
| `task_comment`, `task_link` | `(workspace_id, task_id, created_at, id)` | Страницы комментариев и источников |
| `access_grant` | `(workspace_id, user_id, permission, scope_kind)`, индексы по FK областей | Проверка действия и области при чтении |
| `attempt` | `(workspace_id, agent_id, state, last_activity_at, id)`; UQ `(assignment_id, number)` | Действующие и прошлые попытки, давность прогресса |
| `decision` | `(workspace_id, recipient_id, kind, due_at, opened_at, id) WHERE status = 'open'`; `(workspace_id, attempt_id, blocking) WHERE status = 'open'` | Внимание, проверка оставшихся вопросов |
| `calendar_interval` | GiST по участнику и диапазону из примера; `(workspace_id, task_id, starts_at, id)` | Окно расписания и детали планов задачи |
| `history_event` | `(workspace_id, task_id, occurred_at DESC, id)`; `(workspace_id, actor_id, occurred_at DESC, id)` | История карточки и пользователя |
| `change_entry` | PK `(workspace_id, position)`, индекс `(workspace_id, occurred_at)` | Delta и чистка по сроку |
| `audit_event` | `(workspace_id, occurred_at, id)`, `(workspace_id, actor_id, occurred_at)` | Аудит по периоду и участнику |
| `outbox_event` | `(next_attempt_at, occurred_at, id) WHERE status IN ('pending','leased')` | Получение и повтор аренды событий |
| `series_window` | `(workspace_id, state, created_at)`; UQ окна | Дозаполнение горизонта, состояние расчётов |
| `command_receipt`, `inbox_event` | UQ команды и PK входящего события, индексы `(workspace_id, created_at)`/`processed_at` | Дедупликация и срок хранения |

Индексы проверяются на 10 000 задач и 50 аккаунтах с `EXPLAIN (ANALYZE, BUFFERS)` в тестовой БД. Выдача ограничена страницами. FK-индексы создаются явно там, где поиск дочерних записей не покрывает существующий индекс. Использование индекса проверяется после `ANALYZE` на заполненном наборе. Окончательный состав учитывает p95, объём индексов и стоимость записи. Начальный размер подключения пула Core и фоновые циклы подбираются для 2 vCPU/4 ГБ, чтобы запросы разных реплик не исчерпывали подключений.

### Целостность цепочки назначения

Для `decision` и `calendar_interval` раздельных FK недостаточно. В транзакции под блокировкой Core соединяет `attempt.assignment_id → assignment.id` и проверяет `assignment.task_id = task_id`, совпадение пространства и явного `assignment_id` при его наличии. Для ненулевого `result_version_id` дополнительно проверяет `result_version.attempt_id = attempt_id`. Для новой привязки те же проверки применяются к `pending_attempt_id` и `pending_result_version_id`. Кандидат результата без кандидата попытки недопустим. Перед подтверждением проверить, что кандидат по-прежнему актуален. Любое несовпадение отменяет всю команду, включая историю и позицию ленты.

### 5.2. Переходы поручения и инварианты

| Событие | Изменение попытки | Состояние задачи и связанные записи |
|---|---|---|
| Назначить / переназначить | Создать `assigned`. Если была активная попытка, закрыть её `closed` и записать причину | `planned`, назначить ответственного агента, закрыть старые открытые запросы. Будущий резерв проверки требует решения о перепривязке |
| Принять | `assigned → accepted` | `planned`, `accepted_at`, актуальная редакция контекста при принятии |
| Начать | `accepted → working` | `working`, `started_at`, `last_activity_at` |
| Прогресс | Сохранить текущее состояние из `working, waiting, paused, rework, review` | Обновить процент/сообщение/время активности с сохранением факта в истории |
| Явная пауза | `working → paused` | `paused`, сохранить причину и время действия в истории попытки. До возобновления брать `stop_reason` из записи о паузе, даже если позже пришло сообщение о прогрессе. Поле `close_reason` относится к закрытию попытки |
| Блокирующий вопрос | `working → waiting`; следующий вопрос допускается в `waiting` | `blocked`, открыть вопрос и сохранить причину; неблокирующий вопрос не переводит в `waiting` |
| Ответ на последний блокирующий вопрос | `waiting → paused` | `paused`; время ответа в решении, ответ входит в ленту |
| Возобновить | `paused/rework → working` после проверки препятствий | `working`, новая активность |
| Сдать | `working → review` | `review`, создать версию с очередным номером и открыть её проверку |
| Заменить до решения | `review → review` | `review`, отменить прежнюю проверку, создать новую версию и запрос, существующая привязка резерва требует подтверждения |
| Вернуть на доработку | `review → rework` | `paused`, закрыть запрос с `rework`, завершить раунд резерва |
| Принять | `review → done` | `done`, закрыть запрос с `accepted`, записать `completed_at` и `closed_at`, завершить раунд проверки |
| Окончательно отклонить / отказ / ошибка с прекращением | Активная → `closed` | `blocked`, причина сохранена, актуальные открытые запросы закрыты; владелец принимает следующее решение |
| Отменить попытку | Активная → `closed` | `blocked`, закрыть её открытые запросы и сохранить причину. Предложить освободить резерв |
| Владелец продолжает сам | Последняя `closed`, активной нет, задача `blocked` за прежним агентом | Под блокировкой проверить план. При текущем или будущем `task_plan` прежнего участника вернуть `PLAN_RELEASE_REQUIRED` без изменений. Прошедший план перевести в `released`. Установить `assignee_id=workspace.owner_id`, `working`, очистить причину блокировки, повысить версию задачи один раз, записать прежнего и нового ответственного в историю и ленту. Резерв обрабатывается отдельно |
| Отменить задачу | Активная → `closed` при наличии | `cancelled`, закрыть открытые запросы; предложить освободить резерв |

Разрешение на завершение личного дела проверяется отдельно от приёмки. Для активного агентского поручения `task.status='done'` достижим только через принятое решение. В MVP `done` и `closed` терминальны для попытки. `closed_at` обязательно в обоих состояниях и отсутствует в активных. API отображает `number` попытки как `sequence_no`, `last_activity_at` как `last_progress_at` и `closed_at` как `ended_at`. `close_reason` обязателен для `closed`. Переоткрытие задачи сохраняет завершённую попытку. Поздняя команда старой попытки отклоняется даже при совпадении идентификатора задачи или изменившемся исполнителе. Установка времени производится Core, `assigned_at <= accepted_at <= started_at` при наличии отметок. `last_activity_at` обновляется только по значимому отчёту/действию исполнителя, потеря контакта не меняет статус и не создаёт другую попытку.

### 5.3. Общая последовательность команды

MVP обслуживает одно небольшое пространство. Выбран единый короткий порядок блокировки записей пространства. Записи в предметную область сериализуются блокировкой строки `workspace` (`SELECT ... FOR UPDATE`) до завершения транзакции. Это также делает выделение позиций ленты согласованным с порядком фиксации. Чтения используют MVCC. Сетевые вызовы и расчёт будущих серий выполняются вне удержания блокировки. Для роста в Full рассмотреть более мелкие блокировки агрегатов и выделение позиции под блокировкой счётчика непосредственно перед фиксацией, сохраняя инварианты (см. [1.3](03-architecture.md)).

1. Core аутентифицирует действующую сессию или MCP-контекст, определяет инициатора и пространство. Затем начинает короткую транзакцию `READ COMMITTED`, блокирует строку пространства и перечитывает текущую учётную запись, ограничения агента, доступ к объекту и полям. Отзыв и изменение прав проходят через тот же порядок блокировки, поэтому команда и отзыв имеют определённый порядок.
2. Найти `command_receipt` по области, учётной записи, логической операции и ключу. Для того же содержимого повтор возвращает имеющийся исход после проверки действующих прав на него. Несовпадающий отпечаток команды отклоняется. Проверка повтора предшествует повторной проверке ожидаемой версии и повторному переходу. Сессионный секрет или токен не входят в нормализованное содержимое команды.
3. Для новой команды взять блокировку агрегата (`task`, соответствующий `interval` и другие изменяемые объекты) в порядке возрастания идентификаторов внутри типа. Сопоставить `expected_version` с версией агрегата, а для прямой совместной правки задачи и существующего интервала сравнить `expected_interval_version` с `calendar_interval.version`. Проверить действующую попытку и конкретную версию результата для приёмки. Проверить дерево, ссылки, занятость, условия и снимки предпросмотра, если они относятся к операции. Несовпадение возвращает конфликт без изменений предметных строк в БД.
4. Материализовать изменение, обновить версии изменяемых агрегатов ровно один раз за команду. Создать неизменяемые записи истории, доступные записи ленты, сохранить исход повторной операции и новый outbox только для требующей его фоновой операции. Обновить технический аудит. Вся группа успешных записей фиксируется в одной транзакции.
5. После `COMMIT` вернуть результат. При неизвестном результате фиксации клиента информировать об отсутствии подтверждения и повторе прежней команды после сверки. Ошибки проверки и откаты записываются отдельной короткой транзакцией технического аудита, если основная не зафиксирована. При недоступной БД технический лог с ID операции и безопасными метаданными служит диагностикой, но не подтверждает запись. Временная ошибка до фиксации не поглощает ключ повтора.

Бизнес-операции с несколькими агрегатами проходят одной транзакцией. Ключевые примеры:

| Команда | Что находится внутри одной фиксации |
|---|---|
| Принять назначение | Проверка `task.version`, активной `attempt_id` и `attempt.state='assigned'`, изменение на `accepted`, ссылка на редакцию контекста, история и лента. При двух клиентах первая фиксация повышает версию, вторая получает текущий конфликт |
| Переназначить | Закрытие прежней попытки с её открытыми запросами, создание очередной попытки со снимком условий, новый исполнитель задачи, резерв в ожидающем перепривязки состоянии, история/лента |
| Сдать или заменить результат | Проверка возможности сдачи и активной попытки, очередной номер версии, отмена предыдущего открытого запроса при замене, новая запись результата и единственный новый запрос, изменение статуса, привязка или предложение перепривязки проверки |
| Принять результат | Проверка текущего задания, открытого запроса и его версии, последнего номера результата, авторизации проверяющего и политики завершения родителя при открытых подзадачах. Закрытие запроса, попытки и задачи. Сохранение неизменяемой версии и факта приёмки. Неблокирующие открытые вопросы закрываются с объяснением завершения попытки |
| Применить перенос | Проверка адресата решения, ожидаемых версий связанной задачи и интервала, базовой версии предложения и актуальной занятости. Сохранение нового диапазона, история, изменение запроса и связанных версий. Прямое редактирование автономного интервала владельцем не требует версии задачи |
| Отозвать доступ | Изменение токена/аккаунта/грантов и версии пользователя либо общего переключателя, увеличение `access_revision`, аудит и лента. Следующая операция со старым контекстом отклоняется |
| Создать/изменить серию | Новая редакция, актуальный указатель, первый допустимый экземпляр или корректировка будущих, уникальное окно и outbox для расчёта |
| Обработать результат серии | Проверка исходного события, текущей редакции и диапазона, вставка необходимых экземпляров, окно обработано, запись дедупликации и истории. Устаревший результат фиксируется с причиной без изменения карточек |

Для переноса дерева сначала подготовить предпросмотр, для удаления раздела получить список затронутых задач с версиями. Фоновый расчёт серий ограничить размером одного окна. Перед записью повторно проверять состав и версии под блокировкой. Если набор превышает допустимый пакет, необходимо уменьшить операцию или выполнить отдельную управляемую миграцию данных. Фоновая работа использует короткие транзакции, чтобы не удерживать блокировку пространства при ожидании брокера.

## 6. История, лента и учёт повторов

### 6.1. Структура служебных записей

| Таблица | Атрибуты | Ключи и ограничения |
|---|---|---|
| `history_event` | `entity_kind`, `entity_id`, `action`, `actor_type user/system`, `actor_id?`, `task_id?`, `task_version?`, `attempt_id?`, `decision_id?`, `result_version_id?`, `operation_id`, `occurred_at`, `data jsonb` | Append-only. Ссылки на известные предметные объекты, часть истории без задачи (проект, доступ, серия, календарное событие). `actor_id` обязателен для пользователя. `data` — типизированный итог и значимые старые/новые значения, без секрета |
| `change_entry` | `position bigint`, `entity_kind`, `entity_id`, `entity_version bigint`, `task_id?`, `action upsert/remove` (изменения решений и редакций контекста — upsert с соответствующим entity_kind), `occurred_at`, `subject_user_id?`, `attempt_id?` (для снятия назначения обязательны оба), `operation_id` | PK `(workspace_id, position)`. Позиция начинается с 1 и возрастает в порядке commit. Индексы по `task_id`/позиции для выборки по карточке при необходимости |
| `audit_event` | `actor_id?`, `actor_type user/system/unknown`, `action`, `target_kind?`, `target_id?`, `outcome success/denied/conflict/error`, `reason_code?`, `operation_id`, `correlation_id?`, `occurred_at` | Append-only. Поля допускают неизвестного инициатора при отказе аутентификации. Технический журнал не содержит полных текстов поручений или тел сообщений, секретов, токенов, паролей, session/context ID в исходном виде |
| `command_receipt` | `actor_id`, `operation`, `idempotency_key uuid`, `fingerprint bytea`, `operation_id`, `response_status?`, `result? jsonb`, `target_kind?`, `target_id?`, `created_at`, `result_expires_at`, `expires_at` | UQ `(workspace_id, actor_id, operation, idempotency_key)`. Отпечаток — от нормализованной операции (цель, данные, ожидаемые версии и прочие значимые поля); без полномочий и транспортных полей. `result` доступен 7 дней, отметка 30 дней. После очистки результата ID и отпечаток позволяют отклонить истёкший повтор |
| `outbox_event` | `window_id`, `routing_key`, `schema_version`, `payload jsonb`, `correlation_id`, `causation_id`, `occurred_at`, `status pending/leased/sent/failed`, `lease_id?`, `lease_until?`, `next_attempt_at`, `delivery_attempts`, `sent_at?`, `last_error_code?` | PK `id` соответствует `event_id` сообщения. `routing_key` соответствует `type`; обязательный `causation_id` указывает на породившую команду Core. UQ `(window_id, routing_key)`. Неизменяемые поля сообщения, изменяемые только метаданные доставки |
| `inbox_event` | `consumer`, `event_id` (ID исходного задания, `causation_id` ответа), `response_event_id`, `window_id?`, `processed_at`, `outcome applied/obsolete/rejected`, `reason_code?` | PK `(workspace_id, consumer, event_id)`. Обработка результата привязана к исходному заданию даже при повторной публикации ответа с другим ID |

Сохранённый исход команды содержит только ограниченный сериализуемый ответ или ссылку на его неизменяемый результат. При повторе Core снова авторизует выдачу, учитывает актуальные разрешения на связанные поля и тип записи. При потере доступа ответ скрывается, повтор не применяется. Выдача нового секрета агента — специальная команда: `command_receipt` сохраняет несекретные метаданные создания токена (`token_id`, время). Повтор выдачи не раскрывает секрет, право Owner позволяет инициировать новую замену. Повтор с тем же ключом в первые 7 суток сохраняет исход; с 8-го по 30-й день компактная запись требует перечитать состояние и запрещает повторное применение. За пределами 30 суток клиент сверяет состояние прежде, чем создавать новую осмысленную команду и новый ключ. Срок покрывает согласованное окно автоматических повторов.

### 6.2. Выдача изменений

Владение курсором у Core. Для каждого пространства `workspace.change_position` — счётчик позиций. В транзакции записи, уже удерживающей блокировку пространства, увеличиваем счётчик на число записей ленты и вставляем `change_entry` с выделенными позициями. Откат не оставляет зарезервированной позиции. Если использовать только `nextval()`, более ранняя позиция может зафиксироваться позднее и пропасть за уже выданным курсором.

Первичная выдача берёт текущую границу ленты `W` и `access_revision` в согласованном снимке. Для страниц списка используется ключевая пагинация по стабильному `(created_at, id)` или другому установленному неизменяемому ключу. Позиция продолжения включает пользователя, вид запроса, фильтр, границу `W` и последнюю позицию страницы. При изменениях между страницами финальная лента после `W` выдаёт накопленные обновления. Клиент применяет более новые версии и убирает снятые назначения. При изменении доступа, истечении курсора, смене фильтра или недействительной области сервер требует новый снимок. В рамках одной страницы чтение использует согласованный снимок прав и данных.

Для вычисляемых списков календаря [правила страниц](06-api.md#страницы-календаря) дополнительно фиксируют границу `as_of`, версию настроек и позицию изменений. При устаревании снимка требуется повторное чтение. Сначала построить объединение по всему диапазону, затем выделять страницу. Для длинных полей MCP курсор привязан к версии и разрешённой проекции, см. [выдачу частями](06-mcp.md#ограничение-размера-выдачи).

Изменения от `W` читаются из PostgreSQL с ограничением количества просмотренных позиций и размера ответа. Core проверяет доступ к соответствующим объектам и их актуальным версиям. Для снятого назначения допускается выдать только запись `remove` с известными получателю ID прежних задачи и попытки. Удалять только совпадающую попытку. При сохраняющемся доступе сначала отдать итоговое решение. Если доступ в целом к прежнему набору изменился, отправляется команда обновить снимок без карточки. Изменение разрешений, приостановки или видимости повышает `workspace.access_revision`. Новое назначение в уже разрешённой области попадает в delta без общего сброса. Курсор продвигается по просмотренной позиции, включая невидимые получателю записи, но непрозрачен и не раскрывает счётчик. Если сохранённая граница ниже самой ранней доступной, ответ содержит признак необходимой полной синхронизации. Клиент не интерпретирует пропущенное событие как назначение или решение.

Для `review` инициатором служит автор сданной версии, адресатом — проверяющий. При `RESET_REQUIRED` итог своей попытки можно прочитать независимо от срока жизни ленты. Выбирать `decision` по связанной задаче и попытке, где `attempt.agent_id` совпадает с текущим агентом, а агент выступал инициатором или адресатом. Требуется текущее право чтения условий. Даже с известным UUID не показывать чужие попытки. Для исторического чтения только по условиям возвращать ограниченную проекцию из [MCP](06-mcp.md#решение-после-закрытия-попытки).

SSE выдаёт сигнал о наличии изменений без закрытого содержимого и требует перепрочитать представление. При разрыве браузер восстанавливает снимок и подписку; периодический опрос данных также возможен без RabbitMQ и Redis. Личные push-уведомления, таблица уведомлений и рассылки в MVP отсутствуют.

Исторические значения и авторство выдаются по текущим правам на объект и связанные данные. У агента нет доступа к техническому аудиту всего пространства. Прикладная история и аудит различаются по назначению: история помогает восстановить содержательные решения, а технический аудит фиксирует успешные и отклонённые операции. Для будущей аналитики остаются отметки назначения, принятия, начала, блокировки, ответов, возобновления и завершения. Изменения срока и интервала содержат предыдущее/новое значение, фактическое время не выводится из этих отметок.

## 7. Redis

MVP применяет Redis для кэширования повторного чтения карточек и небольшой справочной информации. Кэш отбрасываемый, persistence для кэша не является условием запуска или восстановления. Не хранить в Redis авторитетный счётчик версий, ключи повторов, назначение, актуальную роль, сессии, историю, очередь решений и секреты. При потере Redis восстановление состоит в чтении из PostgreSQL и постепенном заполнении.

`generation` — общая для обеих реплик Core случайная метка допущенной истории БД из конфигурации запуска. Менять при смене primary и восстановлении копии до допуска трафика. Старые ключи остаются недоступными даже при совпадении версии задачи, затем истекают по TTL. При обычном перезапуске с той же историей метку сохранять.

| Ключ (пример логического формата) | Значение | Начальный TTL |
|---|---|---|
| `axis:v1:{generation}:{workspace_id}:task:{task_id}:v{version}` | Структурированная краткая запись карточки без секретов, подготавливаемая к выдаче с учётом запрошенных полей | 60 с |
| `axis:v1:{generation}:{workspace_id}:project:{project_id}:v{version}` | Справочные поля проекта | 60 с |
| `axis:v1:{generation}:{workspace_id}:project:{project_id}:context:{revision}` | Неизменяемая редакция текста и источников | 120 с |

Cache-aside. Core при чтении использует один согласованный снимок PostgreSQL для проверки прав на объект, актуальной версии, допустимых полей и существования записи. Затем выбирает соответствующий версионированный ключ. При совпадении версии применяет проекцию разрешённых полей к DTO или читает необходимые некэшируемые связанные объекты. При несовпадении версии или отсутствии ключа получает данные из БД и заполняет ключ с TTL. После фиксации правки ключ старой версии можно удалить, но корректность обеспечивается выбором текущей версии из БД. Кэш чужой карточки не является полномочием. При сложной проекции, ACL или связанных данных, версия которых не входит в ключ, читаем соответствующие данные напрямую. Для `Сегодня`, истории, статистики и занятости MVP использует PostgreSQL, чтобы не хранить лишние варианты правочувствительной выдачи.

Начальный лимит памяти Redis — 64 МиБ с политикой удаления ключей кэша при исчерпании (`allkeys-lru`), параметры затем уточняются нагрузкой. При недоступности Redis переходить на чтение из БД с ограничением параллелизма и ограниченным временем ожидания. При недоступности PostgreSQL отказать в закрытой операции и не выдавать сохранённые значения из кэша. Наблюдать попадания, ошибки и вытеснение, память, объём прямых чтений и p95. Кэш доступен только Core по отдельной закрытой сети и TLS.

## 8. RabbitMQ и хранение асинхронных событий

Точный конверт, схема JSON и примеры сообщений заданы в [общем контракте](05-06-contract.md). В MVP две основные очереди `jobs` и `results`, routing keys `series.expand` и `series.expanded`. Worker подписан на `jobs`, публикует только результаты вычисления в `results`; Core публикует задания и потребляет результаты. Для Defense — постоянные quorum queues с тремя членами, для Daily — постоянные очереди одного узла. Использовать постоянные сообщения, manual ACK и подтверждение публикации с проверкой маршрутизации.

```mermaid
sequenceDiagram
    participant C as Core
    participant DB as PostgreSQL
    participant R as Relay Core
    participant Q as RabbitMQ
    participant W as Worker
    C->>DB: COMMIT series_revision, series_window, outbox_event
    R->>DB: Взять аренду очередной записи
    R->>Q: series.expand со стабильным event_id
    Q-->>R: Подтверждение маршрутизации
    R->>DB: Отметить отправку
    Q->>W: Задание (возможен повтор)
    W->>W: Рассчитать локальные даты
    W->>Q: series.expanded с causation_id задания
    Q-->>W: Подтверждение маршрутизации результата
    W-->>Q: ACK задания
    Q->>C: Результат (возможен повтор)
    C->>DB: COMMIT экземпляры, статус окна, inbox_event
    C-->>Q: ACK результата
```

1. Outbox создаётся вместе с редакцией серии и уникальным окном. Фоновые relay-циклы Core арендуют строки с `FOR UPDATE SKIP LOCKED`: часть с `pending` и `next_attempt_at <= now()` или просроченными арендами. В короткой транзакции установить `leased`, новый `lease_id`, срок (начально 30 с), увеличить счётчик попыток. Публикация выполняется после выхода из транзакции, только по сохранённому содержимому. При получении confirm и отсутствии возврата `mandatory` отметить `sent` с проверкой текущей аренды. Потеря подтверждения или сбой между confirm и отметкой могут дать повтор задания с тем же `event_id`.
2. Worker проверяет версию схемы, тип, правило и полуоткрытый диапазон до 31 даты. Рассчитывает только даты, публикует устойчиво связанный ответ (`causation_id` равен `event_id` задания), ждёт подтверждения маршрутизации и даёт ACK входного сообщения. При повторе исходного задания результат может быть опубликован повторно. Его воздействие на БД определяется исходным ID. Worker не изменяет `series_window` или карточки.
3. Consumer Core идентифицирует исходное задание в `outbox_event` по `causation_id`, проверяет серию, применимую ко всему окну редакцию и содержимое результата. Проверяет, что вывод относится к запрошенному диапазону и соответствует текущим правилам/исключениям. Неизвестный ответ отклоняется без эффекта. `inbox_event` вставляется по исходному ID и применяется в той же транзакции, что вставки экземпляров, изменения окна и при необходимости история. Повторный ответ не создаёт вторую запись или экземпляр. Устаревший расчёт сохраняет `obsolete`, устаревшее окно закрывается. Только после фиксации Core даёт ACK.
4. Временная ошибка маршрутизации переводит outbox на следующий момент повтора (начально 5, 15, 60 с, далее до 5 минут с разбросом). Для ошибок потребления предусмотрены отложенные повторы и DLQ брокера, проектно три повторные доставки через 15, 60 и 300 с. Применённые сообщения ACK независимо от доступности кэша. Некорректная схема или исчерпанные временные повторы приводят в DLQ с безопасным кодом причины. При длительном простое брокера pending-строки не удаляются, интервал повторов ограничен сверху. Оператор восстанавливает подключение и повторяет доставку исходного события после устранения причины. Проблемные окна имеют наблюдаемый статус и остаются доступны для локального расчёта Core.
5. При сбое после применения результата, но до ACK, повторный consumer найдёт `inbox_event`. Даже после чистки служебных записей уникальность `series_occurrence` ограничивает прикладной эффект. После восстановления копии Core сверяет актуальные окна, пересчитывает невосполненные диапазоны и повторно отправляет исходные записи из сохранённого outbox. Ответ владельцу, сдача результата и приёмка происходят в PostgreSQL и доступны независимо от очереди повторов.

Контроль — число сообщений по статусам, возраст старейшего pending outbox, число просроченных аренд, lag потребителей, число повторов и DLQ, время заполнения окна и доля устаревших расчётов. Для демонстрации отключения брокера проверить сохранность новых серий и экземпляров после восстановления, а также доступность «Сегодня» из БД независимо от него.

## 9. Сроки и резервное копирование

Стартовые сроки для личного инстанса и тестового стенда. Чистка выполняется фоновым Core малыми пакетами, с учётом ссылок, результатов операций и непереданных событий. Обязательные исторические записи не удаляются автоматически, если на них ссылается действующее поручение, версия результата или итог решения.

| Содержимое | Срок / условие очистки |
|---|---|
| Корзина задач | 30 суток с `deleted_at`. После — скрытая задача может быть физически удалена только при отсутствии зависимых активных объектов, истории результата и экземпляра серии. В остальных случаях остаётся компактная закрытая карточка со связанными данными. Физическую очистку проводить в одной транзакции по зависимостям |
| Проекты, задачи, комментарии, попытки, версии, решения, редакции контекста и исторические интервалы | До явного контролируемого удаления владельцем. Ссылочные результаты и исторические версии защищены FK. Автоматического удаления принятых результатов нет |
| Прикладная история и маркеры пропущенных дат | Вместе с объектом. Ключ (`series_id`, `occurrence_date`) сохраняется, пока серия может породить ту же дату |
| `command_receipt` | Исход 7 суток, компактная отметка до 30 суток с момента команды. При сокращении сохранять отпечаток, инициатора и метаданные операции, удалить тело ответа |
| `change_entry` | 30 суток. После очистки курсор, уходящий за сохранённый диапазон, требует новый снимок |
| `audit_event` | 180 суток в БД для технического аудита; целевой объём проверить на стенде. Ссылочная техническая метаинформация без тела запроса |
| Истёкшие/отозванные сессии и MCP-контексты | Сессии максимум 24 ч и 2 ч бездействия, контексты максимум 60 с; служебные строки чистить после истечения или отзыва, факт сохраняется в аудите. Отозванную запись токена с метаданными хранить 180 суток, верификатор допускается очистить после отзыва |
| Токены/пароль владельца | До отзыва/смены. Секреты в открытом виде отсутствуют в БД и журналах |
| Отправленный outbox, успешно обработанный inbox | Не менее 30 суток после применения/окончательного закрытия окна и дольше при неразрешённом повторе или DLQ, с соблюдением FK. События без конечного статуса не удалять автоматически |
| DLQ | Начально 30 суток после разбирательства. Неочищенные ошибки отслеживать, для события с открытым окном сохранить пометку в БД и возможность повторной обработки |
| Redis | 60–120 секунд, см. §7 |
| Технические файлы журналов | Начально 14 суток с ограничением диска; в Defense централизованные журналы — 30 суток в пределах испытанного бюджета. Аудит БД хранится отдельно |
| Базовые копии и WAL | Ежедневная копия, непрерывное архивирование, окно восстановления 14 суток с полным набором WAL для сохраняемых базовых копий. Срок зависит от фактического размера и внешнего хранилища |

PostgreSQL резервируется с текущего primary, WAL архивируется за пределы узла; начальный `archive_timeout` 15 минут из [1.3](03-operations.md). Внешне и отдельно сохраняются конфигурация и защищённые секреты запуска. Проверять возраст последней доступной точки восстановления, целевые RPO ≤ 1 часа и RTO ≤ 24 часов. Redis и RabbitMQ не являются единственными владельцами значимых данных. Durable-очереди обеспечивают штатное переживание отдельных остановок; после аварии всего брокера невосполненные окна восстанавливаются из БД. В Defense асинхронная репликация PostgreSQL допускает потерю не переданных транзакций при смене лидера. При смене primary и восстановлении из копии применить [единый порядок допуска](03-operations.md#допуск-после-смены-основной-бд). Под блокировкой пространства остановить доступ агентов, повысить `version` и `access_revision`, отозвать все токены с обновлением версий аккаунтов, аннулировать сессии и MCP-контексты. Записать событие восстановления и сбросить кэш до возобновления чтения. Старые разрешения сверять с владельцем перед повторной выдачей. Проверить состояние outbox, `inbox_event`, ленты и ссылочной целостности, затем контрольные значения задач и принятого результата. Курсоры старого экземпляра после восстановления инвалидируются изменением поколения/секрета курсора и начальным снимком клиента.

## 10. Изменения модели до Full

Расширения добавляются в те же транзакционные границы. Существующие ID, история, попытки и принятые версии сохраняются. Дополнительные поля вводятся с обратной совместимостью и заполнением существующих строк.

| Область | Новое хранение и ключевые правила |
|---|---|
| Папки и наследование | `project_folder(id,parent_id,name,sort_order,version)` с рекурсивным запретом циклов, `project.folder_id`; разрешение с областью folder. Проверка эффективного доступа, `access_revision` при изменении видимости. Перед переносом сравнить доступ по всем затронутым записям |
| Теги, шаблоны и представления | `tag(id,name,color)`, `task_tag(task_id,tag_id)` с составным PK, `task_template` и `project_template` с редакциями структуры и относительных сроков; `saved_view(user_id,query,sort,grouping,version)`. Личное избранное и закрепление через `user_task_preference(user_id,task_id,...)`; простые `custom_field` и `task_field_value` с типизированным значением. Шаблон не копирует полномочия, результаты и активные попытки |
| Зависимости и внутренние правила | `task_dependency(predecessor_id,successor_id)`, уникальная пара, запрет самоссылки и циклов. Информационные ссылки хранятся отдельно. `blocking_reason(task_id,kind,source_id)` с уникальностью причины различает зависимости и вопросы. `rule_execution` связывает действие с инициатором и правилом, фиксируется в истории |
| Серии и время | `series_revision` расширяется типами повторов и правилами от завершения, рабочими днями, годовым циклом, паузами; устойчивый `series_occurrence` сохраняется. Снять ограничение одного `task_plan` после миграции поддержки нескольких интервалов. `work_time_entry(id,user_id,task_id,attempt_id?,starts_at,ends_at,source,version)`, отдельные фактические отрезки; один активный секундомер участника с UQ. Не подменять зарегистрированные затраты оценкой по статусу |
| Обсуждения и история | Родитель комментария, упоминания, статус разрешения, `comment_read(user_id,comment_id)`; проверка FK к той же задаче. Продолжить хранить значимые прежние и новые значения. Индексация доступного Markdown через tsvector/GIN при замере |
| Вложения | `file(id,author_id,storage_key,media_type,size_bytes,digest,state,created_at)`, `file_revision(file_id,number,storage_key,digest,size_bytes)`, типизированные связи с задачей, комментарием или `result_version`. Для каждой ссылки на принятую версию конкретная неизменяемая редакция файла. Файловое хранилище с закрытыми ключами доступа, в БД — метаданные. Загрузка через временный объект и подтверждение состояния, уборка незавершённых объектов по сроку. Восстановление файлов сверять с БД |
| Агентская работа и безопасность | Добавить роль Manager, проверяющего агента, настройку приёмки в пользователе/проекте/поручении со снимком в попытке. `attempt.parent_attempt_id` для делегирования, запрет самоссылки/циклов, ограничение глубины и сохранение действующих полномочий. Для OAuth отдельные `oauth_client`, `oauth_token` с проверочными значениями, аудит и отзыв |
| Вебхуки | `webhook_endpoint(id,user_id,url,secret_ref,state,version)`, `webhook_delivery(endpoint_id,event_id,attempt_count,status,next_attempt_at,last_error)`, UQ `(endpoint_id,event_id)`. Надёжный outbox, проверки прав перед каждой отправкой, ограниченные повторы и безопасные метаданные. Новые очередные маршруты проектируются вместе с расширенным контрактом |
| Google Calendar, Яндекс Диск, импорт/экспорт | `integration_connection(id,user_id,provider,credential_ref,state,last_success_at,last_error)`, `external_event` UQ `(connection_id,external_calendar_id,external_id,instance_key)` с FK на календарный интервал, версия синхронизации, исходный пояс и статус отмены; импортированное содержимое не меняет внешний источник. `import_batch` хранит предпросмотр, соответствия и результат, внешние ссылки — дескриптор доступности. Полученные данные и секреты подключения разделены |
| Аналитика и персонализация | Запросы по `task`, `attempt`, `decision`, `history_event` и `work_time_entry`, агрегирование после ACL-фильтра. При необходимости материализуемые агрегаты по ограниченной области с пересчётом из источника, версии отчётов и дата актуальности. `user_settings` дополняется темой, языком, настройкой вида, форматов и представлений |

Семь показателей аналитики из [1.2.7](02-07-analytics.md) используют существующие даты, интервалы и решения. Для фактического времени, времени по проектам и план/факт требуется `work_time_entry`. Для нагрузки владельца объединяется только его фактическая календарная занятость в рабочих часах. Для ожидания суммируются продолжительности отвеченных запросов, открытые показываются отдельно, отменённые исключаются. Приёмка и доработки считаются по конкретным версиям решений, завершённые задачи — однократно по ID. Изменяемая статистика может пересчитываться из сохранённой истории и фактов. Сведения закрытых объектов не попадают даже в агрегированное количество.

## 11. Миграции и проверка модели

Использовать Alembic с единственной цепочкой ревизий в репозитории. Стартовый образ PostgreSQL (версию закрепить в составе развёртывания) поддерживает все согласованные типы и ограничения. Ревизии 001–006 существуют в репозитории. Строки «План» номера не занимают.

| Ревизия | Содержание и контрольная проверка |
|---|---|
| 001 | Workspace, владелец, агенты, секреты проверки, разрешения, настройки. Начальный владелец создаётся процедурой установки с вводом секрета, вне открытого SQL-файла. Проверить отзыв, приватные входящие, FK чужого пространства |
| 002 | Вход и доступ, попытки входа, аудит и результаты команд. Проверить смену пароля и отзыв доступа |
| 003 | Проекты, разделы, неизменяемые редакции и лента изменений. Проверить связь редакции и проектного разрешения с проектом в том же пространстве. Поле `status_before_archive` хранит прежнее состояние до восстановления |
| 004 | Задачи, чек-листы, комментарии, история, ссылки и привязка индивидуальных прав к задачам. Проверить циклы и перенос родителя с потомками, целостность разделов, логическое удаление |
| 005 | Интервалы календаря. Откат удаляет `calendar_interval`. Проверить один активный план задачи, занятость и конфликт |
| 006 | Серии, редакции, экземпляры, окна, outbox и inbox. Проверить короткие месяцы, пояс, исключения и уникальность исходной даты. Повтор окна не создаёт вторую карточку |
| План | Поручения, попытки, версии результатов и решения. Проверить частичные уникальности, принадлежность результата попытке, приёмку и отмену |

Из миграций подготовить воспроизводимый SQL начальной схемы для защиты, включая расширения и индексы, без секретов владельца и тестовых персональных данных. Перед обновлением остановить новые записи при несовместимом изменении, получить копию и проверить миграцию на восстановленном экземпляре. Запускать миграции одним процессом до старта новых реплик. Согласовать поколение схемы и версию контракта, для совместимого rolling update применять добавление nullable-полей/таблиц, обратимое заполнение и затем усиление ограничений. Изменение, теряющее данные, требует отдельного экспортированного состояния и проверенного восстановления предыдущей версии. Для Full по каждому этапу сохранять переход с базы MVP и возможность возврата в испытанном диапазоне схем. При прерывании миграции перепроверить номер ревизии и откатить либо закончить корректно, до допуска запроса новых версий API.

План приёмки модели. Локальные результаты по ревизиям приведены в [журнале](progress.md).

| Проверка | Требуемый результат |
|---|---|
| Создать задачу без даты → проект → интервал; восстановить из корзины | T1, P1. Один ID карточки в списке/календаре и истории, личные данные ограничены |
| Назначить агенту, принять одновременно из двух клиентов | A1, N1. Одна активная и принятая попытка, один commit, повтор команды возвращает исход, другая команда получает конфликт |
| Вопрос → ответ → сдача v1 → замечание → сдача v2 → приёмка | A2, A4, H1, I2. Одна попытка и две неизменяемые версии, ровно одна итоговая приёмка, нужные факты истории |
| Сдать по закрытой попытке; отозвать токен с активным MCP-контекстом и прогретым кэшем | A3, R2. Нет изменения карточки, ни одной новой версии; доступ закрыт после отзыва |
| План агентской работы, резерв владельца, конфликт нового интервала с ожидающим переносом | C1–C3. Занятость отдельно по участнику; изменённый резерв или новая конфликтующая запись требуют повторного просмотра |
| Пропустить дату и перенести отдельный экземпляр серии; изменить будущие даты | T2. Пропущенная дата не возвращается, исходная дата/ID уникальны; прежние завершённые результаты остаются |
| Остановить RabbitMQ, создать серию, восстановить брокер и повторить результат Worker | N2. Outbox сохранён, восстановленное окно имеет один экземпляр на дату, курсор и личные функции продолжают работать |
| Между страницами delta записать изменения через две реплики, сменить права и разорвать SSE | E1–E2, I1. Позиции не пропадают; недействительная область приводит к новому снимку, закрытые карточки отсутствуют |
| Восстановить базовую копию и WAL на чистом стенде, прогнать те же инварианты | N3. Сохранены очередность, история, связи результатов, отозванный доступ, согласованность серий и обработки брокера. Измерить RPO/RTO, число записей и реальные времена ответа |

Схема и ограничения заданы проектно. Ревизии 001–006 и маршруты календаря, серий и настроек есть в коде. Локальные границы проверок записаны в [журнале](progress.md). Поручения, полный прогон и нагрузочные испытания остаются открытыми.
