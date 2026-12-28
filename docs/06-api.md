# Axis Vector · 1.6. REST API и контракты сервисов

Проектная спецификация первой версии. [Архитектура](03-architecture.md) · [Общий словарь и сообщения](05-06-contract.md) · [MCP и внутренние операции](06-mcp.md) · [Последовательности и приёмка](06-flows.md) · [План MVP](02-11-mvp.md).

Веб-интерфейс использует `/api/v1` на своём HTTPS-домене. Внешний агент использует MCP `/mcp`. Внутренний интерфейс MCP–Core доступен на отдельном доверенном входе. Задание Worker и ответ передаются через RabbitMQ. Все прикладные действия проходят проверки Core. Маршруты ниже задают одну версию контракта. В Core уже есть сессия, агенты, проекты, задачи, календарь, серии, настройки и `GET /events`. В М4 добавлены поручения, попытки и MCP. Действия V/E в таблицах обозначают права в Core при вызове через MCP. Публичный REST календаря принимает только сессию владельца. «Сегодня» использует фильтры `day` и `timezone` в `GET /tasks`. Решения и версии результата доступны с М5.1. С М5.2 Core отдаёт общий снимок `GET /today` и очередь `GET /attention`. Для списка владелец дополнительно получает `title`, `task_version`, `agent_name` и краткий `preview`. Содержимое конкретной сдачи читается по ID версии. Испытания этих маршрутов не закрывают строки матрицы защиты.

## 1. Общие правила MVP

- HTTP JSON, UTF-8. Методы `GET` читают, `POST` создают объект или выполняют именованную команду, `PUT` заменяет целый документ, `PATCH` частично изменяет разрешённые поля, `DELETE` удаляет ресурс с предусмотренным сохранением истории. Метод `PUT` заменяет документ контекста целиком. Тело `PATCH` — объект изменяемых полей `patch` с точечным присваиванием. Отсутствие поля сохраняет значение, `null` очищает только явно nullable-поле. Неизвестные и серверные поля отклоняются. Ошибка в одном поле отменяет весь запрос.
- Идентификаторы объектов и операций — UUID в строковом представлении. Имена полей `snake_case`. Моменты времени передаются с часовым смещением RFC 3339, часовой пояс по IANA, даты без времени `YYYY-MM-DD`. Границы интервалов и диапазонов `[start,end)`, окончание серии включительно. Сравнение моментов в UTC. Локальные даты и исходный часовой пояс сохраняются.
- Все команды изменения данных требуют `Idempotency-Key: <UUID>` (кроме входа/выхода из сессии и read-only preview). Повтор после сетевой ошибки передаёт тот же ключ с тем же методом, целью и канонизированным JSON. В рамках учётной записи и операции Core сверяет действующий доступ и сохранённый результат, затем версию и переход. Одновременный повтор ожидает фиксации первой команды или получает временный ответ `OPERATION_IN_PROGRESS`. Срок сохранения результата повтора — 7 суток, затем до 30 суток от фиксации хранится компактная отметка. При повторе в этот период ответ `IDEMPOTENCY_EXPIRED`, после 30 суток гарантии повторного результата нет. Клиент сверяет историю, действующие объекты и обращается за решением пользователя, если после окна исход остаётся неясен.
- Все изменения существующего изменяемого ресурса несут в теле `expected_version` целым числом. Версии начинаются с 1. Для задачи используется одна `task.version`, включая связанные поручение, попытку, запросы, результаты, чек-лист, комментарии. Для отдельных объектов сохраняются их версии. Для смены пароля вместо версии используется проверка текущего пароля под блокировкой. Операция с несколькими агрегатами проверяет все указанные ожидаемые версии в одной транзакции. Для прямой правки существующего связанного интервала используются `expected_version` задачи и `expected_interval_version`. При операции только с отдельным интервалом `expected_version` означает версию интервала. Создание новой сущности без существующего изменяемого родителя требует только ключ повтора. При изменении дочерней сущности проверяется версия её агрегата. Связанный с активной попыткой запрос указывает `attempt_id` и, при работе с результатом, `result_version_id`. Поля автора и времени фиксации определяет сервер. Автоматическое изменение привязки резерва при изменении попытки или сдаче требует только версии задачи. Core проверяет актуальный резерв под блокировкой и повышает его версию вместе с версией задачи, без передачи агенту закрытых данных.
- Авторизация до чтения защищённых полей. Поиск, страницы, вложенные карточки, история и сохранённые результаты повтора проходят актуальную проверку прав. Запрос объекта вне видимости возвращает `404 NOT_FOUND`. Операция над видимым объектом без права изменения возвращает `403 FORBIDDEN`. Ошибки с актуальной версией и конфликтами включают только доступную часть объекта.
- Для списков используются `limit` (по умолчанию 20, максимум 100), `cursor` (непрозрачная строка), допустимые фильтры. Ответ `{items:[...], next_cursor:string|null, truncated:boolean, as_of:datetime}`. Страница упорядочивается устойчиво с UUID как последним ключом. Курсор связан с действующими правами (`workspace.access_revision`), фильтрами и исходной выборкой. При недействительном курсоре перечитать список, изменение фильтра требует нового курсора. Для потоков изменений используются дополнительные маркеры снимка и дельты (раздел 6).
- Для `GET` успех 200 с DTO, для создания нового ресурса 201 с `Location` и DTO в результате команды, для остальных записей 200. Результат команды `{operation_id: UUID, committed_at: datetime, data: DTO, versions: [{resource_type,id,version}]}`. В `versions` включаются изменённые агрегаты, доступные вызывающему. В MCP после проверки прав допускается [компактная форма](06-mcp.md#ограничение-размера-выдачи) того же исхода. Повтор возвращает исходный код ответа и тот же `operation_id` после проверки видимости ответа. Значения из сохранённого ответа могут быть старше текущей версии; для актуального состояния нужен отдельный `GET`.
- На запросе возвращается `X-Request-ID` (UUID корреляции технических журналов). Заголовок `Idempotency-Key` определяет логическую операцию между повторами, `operation_id` присваивается при её фиксации. `Cache-Control: no-store` для персональных данных, SSE и секретов. У клиента ручное обновление и обработка ошибок; если успешность записи не подтверждена, интерфейс показывает, что запись ожидает проверки.

### Ошибки

```json
{
  "error": {
    "code": "VERSION_CONFLICT",
    "message": "Карточка изменилась. Получите текущую версию.",
    "retryable": false,
    "details": {"current_version": 9}
  },
  "request_id": "beae0fe4-492c-415f-9113-b7d61efacc06"
}
```

| HTTP | `error.code` | Действие клиента |
|---|---|---|
| 400 | `INVALID_REQUEST`, `IDEMPOTENCY_KEY_REQUIRED` | Исправить запрос, при изменении команды использовать новый ключ |
| 401 | `UNAUTHENTICATED`, `TOKEN_REVOKED`, `SESSION_EXPIRED` | Повторный вход или получение действующего токена у владельца |
| 403 | `FORBIDDEN`, `ACCOUNT_SUSPENDED`, `CSRF_FAILED` | Уточнить доступ или восстановить сессию |
| 404 | `NOT_FOUND` | Обновить список доступных объектов |
| 405 | `METHOD_NOT_ALLOWED` | Использовать разрешённый метод |
| 409 | `VERSION_CONFLICT`, `ATTEMPT_CLOSED`, `INVALID_TRANSITION`, `STALE_RESULT`, `DECISION_CLOSED`, `DEPENDENTS_OPEN`, `SCHEDULE_CONFLICT`, `MISSING_ACCESS`, `SECTION_IN_USE`, `PLAN_RELEASE_REQUIRED`, `CYCLE_DETECTED`, `IDEMPOTENCY_MISMATCH`, `IDEMPOTENCY_EXPIRED` | Перечитать объект, показать конфликт. Новый ключ только для нового намерения |
| 409 | `OPERATION_IN_PROGRESS` | Повторить исходную команду с прежним ключом после `Retry-After` |
| 410 | `RESET_REQUIRED` | Начать новое чтение снимка и заменить локальную выборку |
| 413 | `PAYLOAD_TOO_LARGE` | Сократить тело в пределах контракта |
| 415 | `UNSUPPORTED_MEDIA_TYPE` | Указать `application/json` |
| 422 | `VALIDATION_ERROR` | Исправить форматы, содержимое, обязательные поля, диапазоны |
| 429 | `RATE_LIMITED` | Выждать `Retry-After`, повторить прежнюю команду |
| 503 | `TEMPORARILY_UNAVAILABLE` | Сверить состояние, повторить прежний ключ с задержкой |

Коды 401, 403, 404, 429 и 503 не раскрывают закрытые объекты или внутренние исключения. `details` для ошибок полей содержит список `{field,reason}`, для `SCHEDULE_CONFLICT` — доступные конфликтующие интервалы либо обезличенные занятые отрезки, для `MISSING_ACCESS` — недостающие разрешения владельцу назначения. WAF может завершить запрос до Core и вернуть статус без JSON. Клиент поддерживает этот случай.

## 2. Сессии, доступ и настройки

Публичный REST в MVP обслуживает сессию Owner. Процедуры начального создания владельца и аварийного восстановления выполняет администратор на сервере. Токен агента допускается только на MCP входе. В таблицах `O` — владелец, `V` — Viewer, `E` — Executor. Обозначение `+permission` означает выданное разрешение с подходящей областью и отсутствие явного запрета. Поля `body` перечислены без стандартных заголовков. Обозначение `?` — необязательное поле, `|null` — разрешённое значение `null`.

Сессия выдаётся через защищённую cookie `__Host-axis_session`, `Secure`, `HttpOnly`, `SameSite=Strict`, `Path=/`, без `Domain`. Сервер хранит срок действия и отзыв. При успешном входе сменить идентификатор сессии. Для изменений REST (и входа) проверять `Origin` с точным совпадением домена. Для авторизованной записи и выхода с действующей сессией требовать `X-CSRF-Token` из ответа сессии, связанный с ней. При перезагрузке страницы `GET /session` возвращает действующий CSRF-токен этой сессии, сохраняя работоспособность других вкладок. CORS для произвольных источников не разрешён. Начальные значения для проверки — абсолютный TTL 24 ч, бездействие 2 ч, после смены пароля завершить все сессии и потребовать новый вход. Невалидный логин и пароль дают единый ответ. Блокировки и лимиты входа учитывают IP и аккаунт без записи пароля в журналы.

| Метод и путь (под `/api/v1`) | Доступ | Тело / параметры | Результат |
|---|---|---|---|
| `POST /session` | Неаутентифицированный клиент | `login`, `password` | `Session`, cookie. 200 |
| `GET /session` | O | — | `Session` |
| `DELETE /session` | O | CSRF | `{signed_out:true}`, удаление cookie. Повтор выхода без живой сессии очищает cookie и возвращает 200 при допустимом Origin |
| `POST /session/password` | O | `current_password`, `new_password`, ключ повтора | `{signed_out:true}` после аннулирования и очистки cookie. При потерянном ответе проверять новый вход |
| `GET /agents` | O | `limit?`, `cursor?`, `state?` | Страница `Agent` |
| `POST /agents` | O | `name`, `role`, `grants?`, `timezone?`, `work_hours?`, `update_interval_minutes?\|null` | `Agent`, без токена |
| `GET /agents/{agent_id}` | O | — | `Agent` |
| `PATCH /agents/{agent_id}` | O | `expected_version`, `patch:{name?,role?,grants?,timezone?,work_hours?,update_interval_minutes?\|null}` | `Agent` с новыми правами и версией |
| `POST /agents/{agent_id}/token` | O | `expected_version` | `{agent_id,token_id,secret,created_at,agent_version}`, прежний токен отозван атомарно |
| `DELETE /agents/{agent_id}/token` | O | `expected_version` | `{agent_id,token_id,revoked_at,agent_version}` |
| `POST /agents/{agent_id}/access` | O | `expected_version`, `state:active\|suspended` | `Agent` |
| `POST /agents/access` | O | `expected_version` пространства (`workspace_version`), `suspended:boolean` | `{suspended,workspace_version}` общий переключатель, индивидуальные ограничения сохраняются |
| `GET /settings` | O | — | `Settings` |
| `PATCH /settings` | O | `expected_version`, `patch:{timezone?,week_start?,work_hours?}` | `Settings` |

`Session = {user_id, name, role, workspace_id, expires_at, csrf_token}`. `Agent = {id, name, role:viewer|executor, state:active|suspended|revoked, grants:Grant[], version, token_id:UUID|null, token_created_at:datetime|null, timezone, work_hours, update_interval_minutes:int|null, last_contact_at:datetime|null, last_progress_at:datetime|null, created_at, updated_at}`. `Agent.id` — идентификатор пользовательской учётной записи агента. Поручения агента фильтруются через `GET /tasks?assignee_id=...`. `Settings = {workspace_id, owner_id, version, workspace_version, timezone, week_start:1..7, work_hours, agents_suspended:boolean}`. Рабочие часы — массив `{weekday:1..7,start_local:'HH:mm',end_local:'HH:mm'}` без пересечений, в пределах суток. Значение `24:00` допустимо только для `end_local`. Для ночной смены использовать два смежных диапазона по дням.

Дополнительный `Grant = {permission, effect:allow|deny, scope:{type:workspace|project|task|participant,id:UUID}}`. [Разрешения и допустимые области MVP](05-06-contract.md) включают `read_project`, `read_task`, `read_terms`, `create_task`, `read_busy`, `propose_reschedule`, `change_due`, `assign_task`. Роли дают базовые операции над видимой областью. Viewer читает, изменения возможны лишь при отдельном явно выданном дополнительном разрешении. Executor читает условия своего назначения и выполняет инструменты попытки. `assign_task` ограничено действующими условиями и доступными исполнителями, не даёт права менять инструкции, приёмку или разрешения. Выдача поручения проверяет нужный доступ получателя. Пространство не открывает чужие личные входящие, а индивидуальное разрешение на поручение ограничено его условиями. `read_busy` применяется к конкретному участнику/области и не разрешает читать его встречи. Более строгий явный запрет действует на всех интерфейсах.

Настройка агента в состоянии `revoked` недоступна через обычное возобновление доступа. Секрет агента возвращается один раз при фиксации выдачи. Повтор ключа выдачи возвращает `{agent_id,token_id,created_at,agent_version,secret_already_issued:true}` без секрета. При потере первого ответа владелец создаёт новую выдачу новым ключом с актуальной версией. Выдача и отзыв токена увеличивают версию агента. Токены и пароли не включаются в `versions`, историю, хранилище повторов или логи. Проверочное значение секрета хранит Core. Общее приостановление закрывает доступ ко всем агентским операциям при каждой проверке, включая уже полученный внутренний контекст.

## 3. Проекты, задачи, материалы

### DTO чтения

| Структура | Поля |
|---|---|
| `Project` | `id`, `name`, `goal`, `description_md`, `status:active\|completed\|archived`, `due:Due\|null`, `version`, `context_version:int`, `task_counts:{total,done,open}`, `created_at`, `updated_at` |
| `ProjectContext` | `project_id`, `version`, `author_id`, `created_at`, `content_md`, `sources:Source[]` |
| `Section` | `id`, `project_id`, `name`, `position`, `version` |
| `TaskSummary` | `id`, `title`, `status`, `priority:P1\|P2\|P3\|P4`, `project_id\|null`, `section_id\|null`, `parent_id\|null`, `assignee_id\|null`, `plan_date:date\|null`, `due:Due\|null`, `version`, `active_attempt_id\|null`, `updated_at` |
| `Task` | Поля `TaskSummary`, `description_md`, `blocked_reason\|null`, `completed_at\|null`, `available_from:Due\|null`, `links:Source[]`, `series_id\|null`, `series_local_date:date\|null`, `archived_at\|null`, `trashed_at\|null`, `created_by`, `created_at`, `children_progress:{done,total}`, `plan_interval:Interval\|null` (если доступен) |
| `ChecklistItem` | `id`, `task_id`, `text`, `checked:boolean`, `position`, `checked_by\|null`, `checked_at\|null` |
| `Comment` | `id`, `task_id`, `author_id`, `created_at`, `body_md`, `links:Source[]` |
| `HistoryItem` | `id`, `kind`, `actor:{type:user\|system,id:UUID\|null}`, `at`, `operation_id`, `task_id`, `task_version`, `attempt_id\|null`, `decision_id\|null`, `result_version_id\|null`, `data` (доступные поля, тип определяется событием) |
| `Source` | `url`, `label?`, `source_kind:owner_instruction\|user_comment\|agent_result\|external_link`, `author_id\|null`, `source_id\|null`, `revision:int\|null` |
| `Due` | Один из `{kind:date,date,timezone}` или `{kind:datetime,at}`. Дата срока истекает в конце указанного локального дня |

При записи новой ссылки клиент передаёт `url`, `label?`. Если ссылка относится к существующей записи, дополнительно передаётся `source_kind`, `source_id` и `revision?`. Core проверяет доступность и принадлежность источника, устанавливает авторство и происхождение по записи. Для непосредственно добавленной внешней ссылки происхождение `external_link`. Поля `author_id` в запросах запрещены.

`status` задачи — `planned`, `working`, `paused`, `blocked`, `review`, `done`, `cancelled`. `description_md`, поля источников и материал проекта — текст с указанием происхождения. Сервер не запрашивает внешние URL произвольно. Вывод в Web экранируется, опасный HTML и ссылки с неподдерживаемой схемой не выполняются. Значения, ограниченные ролью или доступом к связанному объекту, из ответа исключаются. Агрегаты (например `task_counts`) считаются по доступным данным. `Task` и отдельный `GET` по задаче содержат только явно запрошенные связанные разделы. `include=checklist,assignment` поддерживает компактные разделы, большие коллекции выдаются отдельными страницами.

### Маршруты проектов и разделов

| Метод и путь | Доступ | Тело / параметры | Ответ |
|---|---|---|---|
| `GET /projects` | O, V/E+read_project | `status?`, `q?`, `limit?`, `cursor?` | Страница `Project` |
| `POST /projects` | O | `name`, `goal?`, `description_md?`, `due?\|null` | `Project` |
| `GET /projects/{project_id}` | O, V/E+read_project | — | `Project` |
| `PATCH /projects/{project_id}` | O | `expected_version`, `patch:{name?,goal?,description_md?,due?\|null}` | `Project` |
| `POST /projects/{project_id}/lifecycle` | O | `expected_version`, `action:complete\|reopen\|archive\|restore` | `Project`, `active_tasks:TaskSummary[]` в доступном объёме. Активные поручения сохраняются |
| `GET /projects/{project_id}/sections` | O, V/E+read_project | `limit?`, `cursor?` | Страница `Section` |
| `POST /projects/{project_id}/sections` | O | `expected_version` проекта, `name`, `position?` | `Section`, версия проекта |
| `PATCH /projects/{project_id}/sections/{section_id}` | O | `expected_version` раздела, `patch:{name?,position?}`, `swap_with?:{id,expected_version}` | `Section`. Для обмена указать позицию и версию второго раздела того же проекта. Обе позиции меняются атомарно, обе версии есть в `versions`. Занятая позиция без обмена или устаревшая версия дают 409 |
| `DELETE /projects/{project_id}/sections/{section_id}` | O | `expected_version` раздела, `move_tasks_to_section_id:UUID\|null`, `expected_task_versions:[{id,version}]` для затронутых задач | Сводка перемещения, изменённые версии, раздел архивирован. При изменении состава конфликт. Если действующая или будущая редакция серии ещё может создать задачу в разделе, 409 `SECTION_IN_USE` со списком доступных `series_id`. До повтора изменить шаблон через `PATCH /series/{series_id}` или остановить серию. Никаких частичных переносов |
| `GET /projects/{project_id}/context` | O, V/E+read_project | `version?` (по умолчанию текущая) | `ProjectContext` |
| `GET /projects/{project_id}/context/revisions` | O, V/E+read_project | `limit?`, `cursor?` | Страница записей `{version,author_id,created_at}`. Текст читается отдельно по номеру редакции |
| `PUT /projects/{project_id}/context` | O | `expected_version` проекта, `content_md`, `sources?` | `ProjectContext` с новой редакцией, версия проекта |

`PUT` заменяет целый документ контекста с созданием неизменяемой редакции, первоначальная редакция пуста. Удаление раздела с перемещением ограничено 100 задачами за команду. Если больше, сначала переместить задачи подходящими операциями. Подзадача всегда остаётся в проекте родителя, раздел внутри этого проекта свободный. При переносе дерева или изменении видимости проверяется вся затронутая структура, ожидаемые версии и доступ исполнителей к поручениям; результат показывается до подтверждения. Ссылки на старые редакции сохраняются, чтение проверяет текущий доступ.

### Маршруты задач

В 3.3 HTTP-маршруты доступны владельцу. Чтение от имени агента проверяется внутри Core, выдача через MCP и операции поручений отложены. Предпросмотр переноса возвращает DTO напрямую, без записи результата команды. Подтверждение проверяет состав и версии дерева, актуальность прав и срок предпросмотра (15 минут). В пределах одного проекта разделы потомков сохраняются. При переходе между проектами разделы потомков сбрасываются. В ответе 409 `DEPENDENTS_OPEN` открытые подзадачи находятся в `error.details.open_children`. Изменения комментариев и чек-листа возвращают `data.task_version`.

| Метод и путь | Доступ | Тело / параметры | Ответ |
|---|---|---|---|
| `GET /tasks` | O, V/E в области | `project_id?` (UUID или `inbox`), `section_id?`, `parent_id?` (UUID или `root`), `priority?:P1…P4`, `assignee_id?`, `status?`, `q?`, `due_from?`, `due_until?`, `lifecycle:active\|archived\|trash?`, `limit?`, `cursor?` | Страница `TaskSummary`; дерево через `parent_id` |
| `POST /tasks` | O, +create_task | `title`, `description_md?`, `project_id?\|null`, `section_id?\|null`, `parent_id?\|null`, `expected_parent_version?` (при живом родителе), `plan_date?\|null`, `available_from?\|null`, `due?\|null`, `priority?`, `links?` | `Task`, без активной попытки. По умолчанию личные входящие, создатель — ответственный, `planned`, P3 |
| `GET /tasks/{task_id}` | O, V/E в области | `include?` | `Task` |
| `PATCH /tasks/{task_id}` | O, E/V с конкретным правом | `expected_version`, `patch:{title?,description_md?,priority?,due?\|null,available_from?\|null,plan_date?\|null,links?}` | `Task` |
| `POST /tasks/{task_id}/move/preview` | O | `expected_version`, `project_id\|null`, `section_id\|null`, `parent_id\|null` | `{affected_tasks:[{id,version}],warnings,preview_token,expires_at}` без прикладной записи |
| `POST /tasks/{task_id}/move` | O | `expected_version`, `preview_token`, `confirm:true` | `Task`, версии затронутых задач. Новый состав или видимость требуют нового просмотра |
| `POST /tasks/{task_id}/lifecycle` | O | `expected_version`, `action:complete\|reopen\|start\|pause\|block\|cancel\|archive\|restore\|trash`, `reason?`, `active_children_policy?:leave_open\|complete_parent_only`, `cancel_attempt?:boolean` | `Task` и открытые дочерние дела, если требуется выбор |
| `GET /tasks/{task_id}/checklist` | O, V/E в области | `limit?`, `cursor?` | Страница `ChecklistItem` |
| `POST /tasks/{task_id}/checklist` | O | `expected_version`, `text`, `position?` | `ChecklistItem`, версия задачи |
| `PATCH /tasks/{task_id}/checklist/{item_id}` | O, E своего актуального поручения (только `checked`) | `expected_version`, `attempt_id?` (для E обязателен), `patch:{text?,checked?,position?}` | `ChecklistItem`, версия задачи |
| `DELETE /tasks/{task_id}/checklist/{item_id}` | O | `expected_version` | `{id,deleted:true}`, версия задачи |
| `GET /tasks/{task_id}/comments` | O, V/E в области | `limit?`, `cursor?` | Страница `Comment` |
| `POST /tasks/{task_id}/comments` | O, E своего актуального поручения | `expected_version`, `attempt_id?` (для E обязателен), `body_md`, `links?` | `Comment`, версия задачи |
| `GET /tasks/{task_id}/history` | O, V/E в области | `kind?`, `limit?`, `cursor?` | Страница `HistoryItem` |
| `GET /search` | O, V/E в области | `q`, `types?:task,project`, `project_id?`, `assignee_id?`, `status?`, `due_from?`, `due_until?`, `limit?`, `cursor?` | Страница `{type,task?:TaskSummary,project?:Project}` |

O может менять перечисленные поля задачи. Дополнительное `change_due` позволяет агенту менять только `due`. `assign_task` реализуется командой поручения, а комментарий и отметка чек-листа у E требуют актуальной попытки и доступа к карточке. План задачи с интервалом меняется через календарь. Установка `plan_date` при живом `task_plan` отклоняется. Для создания в календаре UI создаёт задачу и размещает её отдельной командой с её новой версией. Потеря второй команды оставляет доступную незапланированную карточку. `start/pause/block/complete/reopen` относятся к личной работе без живой попытки (для `block` обязательна причина). Для закрытия родителя с открытыми подзадачами — `DEPENDENTS_OPEN`, список доступных дочерних задач и выбор `leave_open` (родитель остаётся открытым, команда ничего не меняет) или `complete_parent_only`. Аналогичное правило действует при приёмке результата родителя. Операции над родителем не закрывают активные поручения детей. Перевод в корзину при живой попытке требует `cancel_attempt:true` и причины. Отмена закрывает попытку и запросы, освобождение резерва проверки предлагается отдельно. `restore` восстанавливает запись с сохранённой историей. Возобновление работы требует отдельного решения. Удаление проекта в MVP заменяется архивом. Начальный срок хранения корзины приведён в [разделе 9 модели хранения](05-data-model.md).

### Серии

Пять маршрутов серии ниже есть в Core и Web. Повторная доставка результата сверяется по `causation_id` исходного задания.

`Series = {id, version, template:{title,description_md,project_id,section_id,priority,links}, rule:{frequency:daily|weekly|monthly, weekdays:int[]|null, month_day:int|null, start_date,end_date:date|null, timezone}, skip_dates:date[], materialized_until:date, state:active|stopped}`. Снимок шаблона создаётся из задачи. Применяется [правило первой задачи и смены редакции](05-06-contract.md). Исходная задача становится первым экземпляром с прежним UUID и версией +1. Если в сроке действия правила нет подходящей даты, вернуть 422. Если задача не удовлетворяет условиям создания серии, вернуть 409. `weekdays` обязательны для weekly, `month_day` 1..31 для monthly, несовместимые параметры `null`. Невозможное число месяца пропускается. Экземпляр уникален по `series_id, series_local_date` и имеет собственный `task_id`. Для MVP повторяется день без точного времени, индивидуальный плановый интервал экземпляра изменяется через календарь. Шаблон не переносит действующую попытку, историю, результат или резерв проверки.

| Метод и путь | Доступ | Тело / параметры | Ответ |
|---|---|---|---|
| `POST /tasks/{task_id}/series` | O | `expected_version` задачи, `rule` | `Series` и первый `Task`, первая дата доступна при ответе |
| `GET /series/{series_id}` | O, V/E при видимости шаблона | — | `Series` |
| `PATCH /series/{series_id}` | O | `expected_version` серии, `effective_from:date`, `patch:{rule?,template?}` | `Series`. Меняются будущие допустимые экземпляры |
| `POST /series/{series_id}/skip` | O | `expected_version` серии, `date`, `expected_task_version?` при существующем экземпляре | `Series`, версия экземпляра если изменён |
| `POST /series/{series_id}/stop` | O | `expected_version` серии, `effective_from:date` | `Series`, история не удаляется |

Core сохраняет прошлые, пропущенные, завершённые и имеющие действующее поручение экземпляры. При редактировании будущих повторений уже изменённые отдельно экземпляры остаются исключениями. Перемещение одной задачи меняет только её плановую дату и сохраняет исходный `series_local_date`. Потребитель результатов Worker повторно сверяет редакцию, исключения и уникальность экземпляров, см. [схемы сообщений](05-06-contract.md).

## 4. Поручение, попытка, результат, решение

### DTO

- `Terms = {author_id, expected_result_md, acceptance_criteria:string[], restrictions_md, materials:Source[], reviewer_id, review_duration_minutes:int|null, update_interval_minutes:int|null}`. В MVP `reviewer_id` — владелец, критерии непустые, `review_duration_minutes`, `update_interval_minutes` — положительные целые или null. `author_id` устанавливается Core по инициатору редакции условий. Прежняя редакция остаётся в снимке попытки. `materials` ограничены доступом исполнителя. При выдаче снимок условий прикрепляется к попытке. Условия нового назначения не меняют снимок предыдущей попытки. Для записи ссылок клиент передаёт URL и необязательную подпись, выбор существующего разрешённого материала — по его ID. Core проверяет связь с задачей и выводит поля происхождения Source самостоятельно.
- `Assignment = {id, task_id, terms:Terms, active_attempt_id:UUID|null, created_at, updated_at}`. Одно поручение на задачу, одна активная попытка на поручение.
- `Attempt = {id, assignment_id, task_id, agent_id, state, sequence_no, terms:Terms, used_project_id:UUID|null, project_context_version:int|null, assigned_at, accepted_at:datetime|null, started_at:datetime|null, last_progress_at:datetime|null, ended_at:datetime|null, progress_percent:int|null, progress_md:string|null, stop_reason:string|null, current_result_version_id:UUID|null}`. Пара `used_project_id, project_context_version` фиксируется при принятии, оба поля `null` до принятия или без контекста. В состоянии `paused` после явной паузы поле `stop_reason` содержит её причину. После возобновления причина остаётся в истории. При переносе сохранять исходную пару. Если текущих прав на эту редакцию нет, исключить оба поля.
- `ResultVersion = {id, attempt_id, task_id, number:int, author_id, created_at, body_md, links:Source[]}`. `number` начинается с 1 в каждой попытке. Результат неизменяем, текущая версия определяется попыткой.
- `Decision = {id, task_id:UUID, attempt_id:UUID, kind:question|review|reschedule, status:open|answered|accepted|rework|rejected|cancelled, from_user_id, to_user_id, created_at, due:Due|null, blocking:boolean, text_md:string|null, options:[{id,label}], result_version_id:UUID|null, proposal:RescheduleProposal|null, response:DecisionResponse|null}`. `DecisionResponse = {actor_id, at, outcome, text_md:string|null, option_id:UUID|null, reason:string|null}`. Для всех типов запросов MVP обязательна актуальная попытка и связанная задача.
- `TransitionResult = {task:TaskSummary, attempt:Attempt|null, decision:Decision|null, result:ResultVersion|null}`. Включаются только объекты, относящиеся к переходу и доступные вызывающему. История и `versions` сообщают новые версии агрегатов.

### Маршруты

| Метод и путь | Доступ | Тело / параметры | Результат |
|---|---|---|---|
| `GET /tasks/{task_id}/assignment` | O, V/E при доступе | — | `Assignment` и снимок действующей попытки, если есть. Для владельца также `review_reservations` со всеми занятыми резервами, включая `finished` до явного освобождения |
| `POST /tasks/{task_id}/assign` | O, +assign_task | `expected_version`, `agent_id`, `terms?` (обязательны при первом назначении), `previous_attempt_id?` (обязателен при замене живой попытки), `reason?` (обязательна при замене), `review_reservation?:{start_at,end_at,timezone,allow_overlap:false}` | `TransitionResult`, новый `Attempt`, при наличии резерв проверки |
| `GET /tasks/{task_id}/attempts` | O, V/E при доступе | `limit?`, `cursor?` | Страница `Attempt` |
| `GET /tasks/{task_id}/attempts/{attempt_id}` | O, V/E при доступе | — | `Attempt` |
| `POST /tasks/{task_id}/attempts/{attempt_id}/accept` | E назначенный, через MCP | `expected_version`, `action:accept\|decline`, `reason?` (обязательна при отказе) | `TransitionResult` |
| `POST /tasks/{task_id}/attempts/{attempt_id}/progress` | E назначенный, через MCP | `expected_version`, `action:start\|update\|resume\|pause\|fail`, `progress_percent?`, `progress_md?`, `reason?` (обязательна для pause/fail) | `TransitionResult` |
| `POST /tasks/{task_id}/attempts/{attempt_id}/cancel` | O | `expected_version`, `reason` | `TransitionResult`, попытка закрыта, задача `blocked`. Полная отмена задачи выполняется lifecycle |
| `GET /tasks/{task_id}/attempts/{attempt_id}/results` | O, V/E при доступе | `limit?`, `cursor?` | Страница `ResultVersion` |
| `GET /tasks/{task_id}/attempts/{attempt_id}/results/{result_version_id}` | O, V/E при доступе | — | `ResultVersion` |
| `POST /tasks/{task_id}/attempts/{attempt_id}/results` | E назначенный, через MCP | `expected_version`, `body_md`, `links?`, `replaces_result_version_id?` (обязателен при замене открытой сдачи) | `TransitionResult`, новый результат и запрос проверки |
| `GET /decisions` | O, V/E по доступу | `kind?`, `status?`, `task_id?`, `to_user_id?`, `limit?`, `cursor?` | Страница `Decision` |
| `GET /decisions/{decision_id}` | O, адресат/инициатор при доступе | — | `Decision` |
| `POST /decisions` | E своего поручения через MCP, для переноса также +propose_reschedule | Для вопроса исполнителя владельцу `kind:question`, `task_id`, `attempt_id`, `expected_version`, `to_user_id`, `text_md`, `options?`, `due?`, `blocking`. Для `reschedule` см. раздел 5 | `Decision`, изменённая версия задачи при наличии |
| `POST /decisions/{decision_id}/resolve` | O, адресат по праву | `expected_version`, `attempt_id`, `result_version_id` для проверки результата, `outcome:answer\|accept\|rework\|reject\|cancel`, `text_md?`, `option_id?`, `reason?`, `active_children_policy?`, `expected_interval_version?` (при принятии переноса) | `TransitionResult` либо `Decision`, изменённые версии |

Агент с `assign_task` может подготовить условия первого назначения и выбрать доступного исполнителя либо повторить назначение после закрытия прежней попытки с уже заданными условиями. Агент не заменяет живую попытку, не назначает собственную активную работу другому участнику и не бронирует время владельца. В новом назначении проверяющий всегда Owner. Права на чтение условий также проверяются у нового исполнителя. При передаче `terms` в теле поле `author_id` запрещено, его заполняет Core.

Эти строки служат для сопоставления с обработчиками Core. В MVP маршруты, помеченные «через MCP», закрыты на публичном REST. На остальных маршрутах роли E и V описывают ограничения соответствующего действия через MCP. Вход через браузер доступен владельцу. MCP вызывает соответствующий обработчик Core через закрытый интерфейс, используя те же поля. Для чтения вкладок карточки Owner использует REST, агент получает разрешённую проекцию через MCP. Полный протокол внутреннего вызова описан в [06-mcp](06-mcp.md).

Правила переходов и проверки:

| Команда | Допустимое состояние | Изменение |
|---|---|---|
| `assign` | Задача открыта и не в корзине | Активная старая попытка закрывается; новая `assigned`, задача `planned`. Старые открытые запросы отменяются. Резерв новой попытки — отдельный интервал |
| `accept(accept)` | `assigned` | `accepted`, задача `planned`. Записать время и использованную редакцию контекста, сохранить снимок условий, созданный при назначении |
| `accept(decline)` | `assigned` | `closed`, задача `blocked`, причина |
| `progress(start)` | `accepted` | `working`, задача `working`, время начала |
| `progress(update)` | `working`, `waiting`, `paused`, `rework`, `review` | Сведения о ходе, статус сохраняется. Процент 0..100. Значение 100 не завершает работу. Последняя активность фиксируется сервером |
| `progress(pause)` | `working` | `paused`, задача `paused`, причина |
| `progress(resume)` | `paused`, `rework` | `working`, задача `working`; открытых блокирующих вопросов быть не должно |
| `progress(fail)` | `accepted`, `working`, `waiting`, `paused`, `rework`, `review` | `closed`, задача `blocked`, причина; открытые запросы закрыты |
| Блокирующий вопрос | `working`, `waiting` | `waiting`, задача `blocked`; второй вопрос не создаёт вторую попытку |
| Неблокирующий вопрос | `accepted`, `working`, `waiting`, `paused`, `rework` | Запрос `open`, состояние сохраняется |
| Вопрос `answer/cancel` | Запрос `open` адресата, при отмене также Owner | `answered/cancelled`; если закрыт последний блокирующий вопрос, `waiting` → `paused`, задача `paused` |
| `submit_result` | `working`, либо `review` с явной ссылкой на заменяемую версию | Новая неизменяемая версия и одна открытая проверка. Предыдущий открытый запрос отменяется с причиной. `review`, задача `review` |
| Проверка `accept` | `review`, запрос `review/open` и точная текущая версия | `done`, задача `done`, запрос `accepted`, оставшиеся открытые запросы отменены. При открытых подзадачах требуется выбор владельца |
| Проверка `rework` | Те же условия | `rework`, задача `paused`, запрос `rework`, обязателен текст замечания. Следующая сдача в этой попытке после `resume` |
| Проверка `reject` | Те же условия | `closed`, задача `blocked`, запрос `rejected`, обязателен мотив, остальные запросы закрыты |
| `cancel` | Любая активная попытка | `closed`, запросы отменены. Владелец решает переназначить, отменить задачу или продолжить сам |

При выборе «Продолжить самому» Owner вызывает `POST /tasks/{task_id}/lifecycle` с `action:start` и свежей `expected_version` после закрытия попытки. Задача открыта, в состоянии `blocked`, закреплена за прежним агентом, последняя попытка `closed`, активных нет. Применяется правило `PLAN_RELEASE_REQUIRED` из §5. При конфликте ничего не менять, после явного освобождения плана повторить `start` с новой версией и новым ключом. В одной транзакции назначить владельца, очистить блокировку, перейти в `working`, увеличить версию один раз, записать историю и изменение. Попытка остаётся закрытой, её резерв не превращается в рабочий интервал. При живой попытке личный `start` отклоняется.

`assign` не изменяет ранее выделенный резерв прежней попытки автоматически. Для сохранения или перепривязки нужен отдельный осознанный выбор владельца. Сдача впервые после создания резерва связывает его с полученной версией. Если заменена версия, предыдущая ссылка сохраняется в истории, владелец видит требование подтверждения новой привязки. Окончание раунда проверки привязано к точному запросу и результату. Для действующего назначения считываются актуальные права и условия; `previous_attempt_id` защищает от закрытия новой попытки устаревшей командой.

Если адресат выбрал ответ из вариантов, требуется `option_id` из исходного списка. Можно добавить `text_md`. Для вопроса без вариантов обязателен непустой текст ответа. Для отмены указывается причина. Просроченный запрос остаётся открытым, пока адресат или владелец не решит вопрос. Для проверки поддерживаются `accept`, `rework`, `reject`. Запрос проверки отменяет Core при отмене или переназначении попытки либо при замене результата. Итоговый результат нельзя подтвердить обычным `PATCH` задачи. Для владельца, выбравшего `leave_open` при приёмке родителя, проверка и результат остаются ожидающими решения.

## 5. Календарь, занятость, «Сегодня»

В ответе владельцу на `GET /calendar` интервал `task_plan` со связанной задачей также содержит `task_status` и `task_version`. Для завершения или возврата задачи клиент передаёт показанную версию задачи. При конфликте версии нужно перечитать расписание. В `/calendar/busy` этих полей нет.

В коде есть чтение календаря, занятости и свободных окон, а также создание, чтение, правка и освобождение интервала. Для резерва проверки доступны создание, явная привязка, перенос и освобождение. Решения по предложениям принимает владелец через `/decisions/{decision_id}/resolve`.

`Interval = {id, version, participant_id, kind:event|block|task_plan|review, state:active|released, title:string|null, description_md:string|null, start_at,end_at,timezone, task_id:UUID|null, assignment_id:UUID|null, attempt_id:UUID|null, result_version_id:UUID|null, review_binding_state:provisional|bound|needs_confirmation|finished|null, pending_attempt_id:UUID|null, pending_result_version_id:UUID|null, released_at:datetime|null, created_at, updated_at}`.

- В MVP допускается один активный `task_plan` на задачу. При создании и перепланировании `participant_id` соответствует исполнителю. Если при смене ответственного текущий или будущий план закреплён за прежним участником, вернуть 409 `PLAN_RELEASE_REQUIRED`. Владелец явно освобождает план через `release`, повторяет назначение с новой версией и новым ключом, затем выбирает время нового участника. Прошедший план переводится в released с сохранением истории. Резерв проверки владельца остаётся отдельным интервалом. Интервал `review` принадлежит проверяющему, в MVP Owner. При нескольких раундах проверки у каждого раунда своя историческая привязка. Задание агента на его дорожке не занимает расписание Owner.
- Отдельные дата доступности и срок задачи влияют на предупреждения о времени. При конфликте размещения или выходе за ограничения владелец видит актуальные причины и явно подтверждает пересечение только для ручного размещения. Команда с `allow_overlap:true` дополнительно указывает `conflict_token` от предыдущего ответа `SCHEDULE_CONFLICT`. Токен привязан к предложенному диапазону и текущему набору конфликтов. Новое пересечение требует нового подтверждения. Core проверяет занятость конкретного участника под общей блокировкой записи пространства MVP.
- Даты свободного времени рассчитываются по рабочим часам и объединению активных интервалов участника. Для `read_busy` ответ `BusySchedule = {timezone,from_at,until_at,busy:[{start_at,end_at}],next_cursor,truncated,as_of}` без идентификаторов, заголовков, участников встреч и причин занятости. Дорожки не объединяются при расчёте.
- `RescheduleProposal = {interval_id, interval_version, original:{start_at,end_at}, proposed:{start_at,end_at,timezone}, task_version:int, reason}`. Исходные время и версии Core фиксирует непосредственно до создания предложения. Само создание повышает `task.version`, поэтому для последующего решения передаётся актуальная версия задачи, а версия и состояние интервала сверяются с исходным снимком. В MVP агент с `propose_reschedule` получает в контексте поручения идентификатор и время только резерва проверки своей текущей попытки. Предложение относится к этому резерву. Обезличенная занятость позволяет подобрать новое время и не предоставляет идентификаторов других интервалов. Владелец вручную переносит свои встречи через `PATCH /calendar/intervals/{interval_id}`. Для принятия сравнить сохранённую версию интервала с текущей и переданной владельцем. Сверить версию задачи с командой владельца и повторно проверить занятость. Версия задачи на момент создания предложения сохраняется для истории, ведь создание запроса само меняет версию задачи. Если свободное время заняла другая встреча, вернуть `SCHEDULE_CONFLICT` и оставить предложение открытым. При изменении, освобождении или перепривязке самого резерва закрыть устаревшие предложения с причиной. Для отклонения и отмены ещё открытого предложения достаточно версии задачи и ID попытки.

| Метод и путь | Доступ | Тело / параметры | Ответ |
|---|---|---|---|
| `GET /calendar` | O, V/E только собственная дорожка разрешённых задач | `participant_id`, `from_at`, `until_at`, `timezone?`, `limit?`, `cursor?` | `{participant_id, timezone, intervals:Interval[], day_tasks:TaskSummary[], next_cursor, truncated, as_of}` при доступе к деталям |
| `GET /calendar/busy` | O, +read_busy | `participant_id`, `from_at`, `until_at`, `timezone?`, `limit?`, `cursor?` | `BusySchedule` |
| `GET /calendar/free` | O, +read_busy (или разрешение на детали) | `participant_id`, `from_at`, `until_at`, `duration_minutes`, `timezone?`, `limit?`, `cursor?` | `{timezone, slots:[{start_at,end_at}], next_cursor, truncated, as_of}` интервалы достаточной длительности |
| `POST /calendar/intervals` | O | `participant_id`, `kind`, `title?`, `description_md?`, `start_at`, `end_at`, `timezone`, `task_id?`, `attempt_id?`, `result_version_id?`, `expected_version?` (задачи), `allow_overlap?:boolean`, `conflict_token?` | `Interval`, версии задачи при наличии |
| `GET /calendar/intervals/{interval_id}` | O, V/E только собственный интервал доступной задачи | — | `Interval` |
| `PATCH /calendar/intervals/{interval_id}` | O | `expected_version`, `expected_interval_version?` (при связи с задачей), `patch:{title?,description_md?,start_at?,end_at?,timezone?}`, `allow_overlap?`, `conflict_token?` | `Interval`, изменённые версии |
| `POST /calendar/intervals/{interval_id}/release` | O | `expected_version`, `expected_interval_version?`, `plan_date?\|null`, `reason?` | `Interval` с состоянием `released`; `plan_date` возвращает связанную задачу в список дня |
| `POST /calendar/intervals/{interval_id}/bind_review` | O | `expected_version`, `expected_interval_version`, `attempt_id`, `result_version_id?\|null` | `Interval`, версия задачи. При новой попытке или версии привязка меняется явно |
| `POST /decisions` | E своего поручения через MCP с +propose_reschedule | `kind:reschedule`, `task_id`, `attempt_id`, `interval_id`, `expected_interval_version`, `expected_version` задачи, `proposed:{start_at,end_at,timezone}`, `reason`, `due?` | `Decision` с `proposal`, адресат — владелец интервала, `blocking:false` |
| `POST /decisions/{decision_id}/resolve` | O/адресат | `expected_version` задачи, `attempt_id`, `expected_interval_version` только при принятии, `outcome:accept\|reject\|cancel`, `reason?` | `Decision`, при принятии обновлённый `Interval`, версии задачи и интервала |
| `GET /today` | O | `date?`, `timezone?`, `agent_ids?` (ограниченный список), `limit?`, `section?`, `cursor?`, `agent_id?` для выбранной дорожки | `Today` или одна страница запрошенного раздела |
| `GET /attention` | O | `kind?:question\|result\|problem\|reschedule`, `limit?`, `cursor?` | Страница `AttentionItem` |

`Today = {date, timezone, as_of, change_cursor, schedule:Page<Interval>, day_tasks:Page<TaskSummary>, overdue:Page<TaskSummary>, free_slots:Page<TimeRange>, agent_lanes:[{agent_id,schedule:Page<Interval>}], attention:Page<AttentionItem>}`. `Page<T>` имеет поля `items, next_cursor, truncated, as_of` из §1. `TimeRange` содержит `start_at, end_at`. Для `GET /tasks` фильтры `due_from`, `due_until` относятся к дедлайну. Для дочитывания плановых дел использовать `GET /today?section=day_tasks` с курсором. Личные просрочки входят в `overdue`. Причина `problem` по дедлайну требует действующей попытки без текущего результата на проверке. После сдачи показывать `result`, после перехода к личной работе закрытая попытка больше не требует решения. `AttentionItem = {kind:question|result|problem|reschedule, subject_id, task_id:UUID|null, decision_id:UUID|null, attempt_id:UUID|null, project_id:UUID|null, agent_id:UUID|null, reason_code, waiting_since, due:Due|null, blocking:boolean}`. Открытые запросы и проблемы вычисляются по состоянию, дедлайну и времени последней активности. Одна строка на основание, сортировка сначала по блокирующему вопросу, затем по ближайшему сроку, затем по возрасту и UUID. Если до ожидаемого обновления была активность, показывается её время. Отсутствие свежих данных не меняет состояние попытки. Появление задачи в просрочке или списке проблем зависит от времени, поэтому UI периодически перечитывает «Сегодня» даже без изменений в БД.

Детали приёмки календаря. Первую сдачу до времени ревью привязывать к предварительному резерву. При поздней сдаче ранее освобождённый резерв остаётся `released`. При замене версии, отмене или переназначении активный резерв получает `needs_confirmation` с идентификатором новой попытки/версии при наличии. При завершении раунда проверки резерв получает `finished`; фактическое прошлое время остаётся в истории. Открытие нового запроса проверки само по себе не создаёт новый интервал. Моменты времени пользователь вводит явно со смещением; при несовпадении указанного смещения с IANA-поясом и выбранной локальной датой запрос отклоняется. Несуществующее локальное время требует выбора другого момента, неоднозначное — явного смещения.

### Страницы календаря

- Для `busy` объединить пересечения по всему диапазону участника. Для `free` вычесть это объединение из рабочих часов и применить порог длительности до разбиения. Сортировать по началу и концу. Диапазон не разрезать на границе страницы. В `GET /calendar` сначала идут интервалы по началу и ID, затем задачи по дате и ID. Общий курсор содержит вид и последний ключ, лимит общий на оба массива.
- Первый `GET /today` возвращает первые страницы всех блоков в одном снимке. Для продолжения использовать тот же путь, дату, зону, список агентов и `section=day_tasks|overdue|schedule|free_slots|attention|agent_lanes` с курсором именно этой страницы. Для `agent_lanes` также указать выбранный `agent_id`. В ответе одна `Page<T>`. Дела дня упорядочены по приоритету и ID, просроченные по сроку и ID, внимание по правилам выше. Первые страницы делят общий бюджет 100 элементов и 256 КиБ. Если блок не поместился, вернуть пустую страницу с начальным курсором.
- Курсор фиксирует пользователя, область прав, фильтры, участника, раздел, позицию ленты, параметры рабочего времени, момент `as_of` и последний ключ. При изменении данных, влияющих на выборку, вернуть 410 `RESET_REQUIRED` и начать новый снимок. Время оценивать на исходный `as_of`. Для обычного календаря использовать `GET /calendar` с исходными параметрами и `cursor`, для занятости и свободных окон — соответствующие `/calendar/busy` и `/calendar/free`. Запрос с курсором и другими фильтрами или разделом отклонять с 410 `RESET_REQUIRED`. Для отдельной страницы разрешено до 100 элементов с учётом ограничения в байтах. При наличии продолжения обязательны `truncated:true` и непустой `next_cursor`, в конце — `false` и `null`. Для вычисленных отрезков ключом служит пара границ без ID встречи.

## 6. Изменения, SSE и восстановление экрана

`GET /api/v1/events` открывает `text/event-stream` после проверки сессии. Параметр `cursor?` — значение `change_cursor` из актуального `Today`. При автоматическом переподключении использовать `Last-Event-ID`. Событие `invalidate` не содержит закрытых данных, `id` — непрозрачная позиция ленты, `data` — только сигнал обновления. Перед отправкой снова проверить сессию и доступ. Соединение закрывается при отзыве сессии; сервер отправляет комментарий heartbeat раз в 15 с и отключает буферизацию на прокси. `reset` требует нового снимка (например истёкший курсор 30 дней или изменённая область прав). Переподключение без курсора начинает новый снимок.

```text
id: eJw3V...dQ
event: invalidate
data: {"views":["today","tasks","calendar","attention"]}

: heartbeat

```

Снимок `Today` включает согласованный watermark. Если после снимка появилась запись, `events?cursor=...` выдаёт сигнал по более поздней позиции. Если запрос завершён до изменения позиции, следующая проверка ленты его увидит. Веб-клиент объединяет близкие invalidation, перечитывает нужные представления и не считает сигнал подтверждением своей команды. При разрыве показывает статус подключения и время последнего успешного обновления, опрашивает `GET /today` раз в 15 с с увеличением паузы при ошибках, а после восстановления начинает с нового снимка и SSE. Просрочка и устаревшая активность проверяются также периодическим чтением, без личных уведомлений.

Позиция постоянной ленты, правила её выдачи по `get_my_tasks` и схема восстановления агента описаны в [06-mcp](06-mcp.md). Лента не зависит от Redis и RabbitMQ.

## 7. Стартовые лимиты перед замерами

Лимиты совместимы с проектным порогом 1 МиБ тела на WAF Defense. Общий учебный IP-лимит 10 обращений за минуту на Edge описан в [03-operations](03-operations.md). Для Daily использовать следующие параметры как исходную гипотезу, проверить на базовом VPS.

| Что ограничивается | Начальное значение |
|---|---|
| REST/MCP JSON тела | 256 КиБ после декодирования (WAF дополнительно ограничивает исходный HTTP body до 1 МиБ в Defense) |
| Размер одной выдачи списка и одного результата MCP | До 256 КиБ и 100 элементов; уменьшать страницу, возвращать продолжение, никогда не обрезать JSON незаметно |
| Название, описание или Markdown документа/результата | Название до 200 символов, текст до 64 КиБ UTF-8. История и контекст — отдельные чтения |
| Ссылки, варианты ответа, активные дорожки агентов | 50, 20 и 10 соответственно |
| Диапазон календаря/свободного времени | 31 день, положительная длительность поиска до 1440 минут |
| Поиск | Строка до 200 символов, базовый поиск по названию и описанию |
| Daily на агента | 60 запросов в минуту, до 10 изменяющих команд и 5 созданий задач за минуту, 2 одновременных команды |
| Daily публичный IP и Owner | 240 запросов в минуту с общего IP, 120 запросов в минуту на Owner, лимит входов 5 неуспешных за 5 минут с IP/логина |
| Лента изменений | 30 суток; выдача изменений агенту до 100 элементов и 256 КиБ |
| Повтор записи | Полный исход 7 суток, компактная отметка ключа до 30 суток. В интервале 7–30 суток отказ `IDEMPOTENCY_EXPIRED` при действующих правах |

При [аварийной смене БД](03-operations.md#допуск-после-смены-основной-бд) до допуска Core возвращать 503, после допуска требовать новый вход и новый снимок. Исход команды, которую могла потерять реплика, сначала сверить. При исчерпании лимита 429 и `Retry-After`, при невозможности проверить актуальное право 503 или 403 в зависимости от известности причины. Запрещённые и невалидные обращения тоже учитываются в лимитах. Ограничители Edge и Core действуют независимо. При сбое внешнего кэша Core использует ограниченные пулы и общие данные для критичных ограничителей либо консервативно сокращает пропускную способность. Перед вводом личных данных проверить сроки хранения истории, корзины, журналов и копий из [раздела 9 модели хранения](05-data-model.md).

## 8. Расширения полной версии

MVP-контракты сохраняются для старых клиентов. Добавление необязательных полей и новых операций совместимо с V1. Несовместимые значения и обязательные поля требуют новой версии метода/DTO. Таблица фиксирует направления и границы расширения, детальная схема полей каждой интеграции уточняется при её разработке.

| Направление | REST / изменение контракта | Ограничение |
|---|---|---|
| Организация и зависимости | `/folders`, `/templates`, `/tags`, `/tasks/{id}/dependencies`, `/bulk/preview`, `/bulk/apply`, `/saved-views` | Preview изменения видимости, цикл запрещён, права до подсчётов. Версии всех затронутых агрегатов |
| Развитие задач | `/tasks/{id}/time-entries`, `/timers`, расширения `Series`, `Comment`, `Project` и `Task` | План и факт отдельно, завершение серий сохраняет экземпляры, лимиты пакетной команды |
| Вложения и Диск | `/attachments`, `/attachments/{id}/versions`, `/attachments/{id}/download`, `/integrations/yandex-disk` | Проверять права файла и связи, доступ к текущей редакции. Лимит загрузки 20 МиБ на файл, 512 МиБ на пространство для начала замеров, явная недоступность оригинала |
| Google Calendar | `/integrations/google-calendar`, `POST .../sync`, `GET .../status` | Read-only OAuth к Calendar, первоначальный импорт 90 дней вперёд и 30 дней назад, до 5 000 событий за синхронизацию, затем каждые 15 мин и ручной повтор. Внешний ключ события и экземпляра, отмены, checkpoint успешной синхронизации, состояние ошибки |
| Импорт/экспорт | `POST /imports/preview`, `POST /imports/{id}/apply`, `GET /exports?format=csv\|json\|markdown` | Начальный лимит 10 МиБ и 5 000 строк/объектов. Проверка прав при просмотре и применении, версия, срок preview и дедупликация, секреты и полномочия не импортируются |
| Планирование | `POST /calendar/plans/preview`, `POST /calendar/plans/{id}/apply` | Несколько интервалов задачи, сохранение фиксированных встреч и дедлайнов, учёт фактических ограничений, дефицит времени, повторная проверка версий и занятости |
| Несколько агентов | `POST /tasks/{id}/delegate`, рассмотрение чужой версии в `/decisions/{id}/resolve`, расширения `Grant`, `Terms` | Manager, делегирование ограничено глубиной (стартовый лимит 3), циклы и самопроверка запрещены, независимый проверяющий, политика приёмки фиксируется при назначении |
| Вебхуки | `/webhooks`, `/webhooks/{id}/deliveries`, входящие `/webhooks/inbound/{source_id}` | Минимальные данные, текущая область доступа перед каждой доставкой, проверенная подпись, начальный максимум 5 попыток за сутки, подряд не больше 60 исходящих событий в минуту на получателя |
| Аналитика и UI | `GET /analytics?metric=...&from_at=...&until_at=...&project_id=...&assignee_id=...`, `/analytics/export`, расширения `/settings` | Семь показателей из [1.2.7](02-07-analytics.md), ограничения до подсчёта, CSV соответствует API и MCP, неизвестный факт обозначается отдельно |
| OAuth MCP | Авторизация совместимого клиента и проверка audience MCP | Отзыв и финальная проверка прав в Core идентичны MVP, внешние токены не пересылаются Core как полномочия |

При отправке вебхука выбранному получателю конверт `{event_id,type,occurred_at,recipient_id,resource:{type,id,version}}`, подписанный на HTTPS с проверкой срока и уникальности события у получателя. Входящая интеграция может вызывать только заранее настроенную операцию с текущей проверкой прав и ключом повтора. Сбои синхронизации не удаляют ранее загруженные события, источник и время последней успешной операции отображаются пользователю. Исходящие подключения и изменение границы Worker требуют проектного расширения из [03-operations](03-operations.md).

### Уточнение поведения дерева при стабилизации

Перенос с изменением родителя затрагивает версии прежнего и нового родителей. При конфликте повторите предварительный просмотр. Архивация и перенос в корзину применяются ко всему поддереву. Восстановление возвращает одну запись при активном родителе. Сначала восстановите родителя, затем нужные дочерние записи. Отмена завершения и восстановление из архива остаются разными командами.

### Выборка «Сегодня»

GET /tasks принимает day (локальная дата YYYY-MM-DD) и timezone (имя IANA, по умолчанию UTC). В выборку входят дата плана или срока на выбранный день. Для текущего дня добавляются незакрытые задачи с прошедшим планом или сроком. Параметры входят в подпись курсора. GET /settings владельца содержит inbox_open_count, число активных незавершённых задач без проекта.
