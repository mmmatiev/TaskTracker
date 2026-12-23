# Этап 9. Prometheus и Grafana

Изолированное наложение учебного стенда Defense. Каталог не содержит паролей стенда, ключей и пользовательских данных. Значение `fixture-not-a-secret` фиктивное и нужно только для разбора Compose.

## Цель

Показать системные и прикладные ряды: Linux, PostgreSQL, Redis, RabbitMQ, HAProxy, Caddy, Patroni, etcd и свои метрики Core и Worker. Grafana открывает готовые панели. Один статус `up` приёмку 9.1 не закрывает.

Свои ряды:

| Ряд | Где | Смысл |
|---|---|---|
| `axis_http_request_duration_seconds` | Core, порт 9102 | Гистограмма длительности путей `/api`. Метка `route` — шаблон, не значение |
| `axis_acceptance_conflicts_total` | Core | Ответ `VERSION_CONFLICT`, включая проигравшее одновременное принятие |
| `axis_outbox_oldest_unsent_seconds` | Core | Возраст самого старого события outbox в `pending` или `leased` |
| `axis_worker_retries_total` | Worker, порт 9104 | Повтор задания (`job`) или сессии потребителя (`session`) |
| `axis_worker_errors_total` | Worker | Негодное сообщение (`invalid`) или сбой повторной публикации (`republish`) |

Идентификаторы задач и пользователей в метки не пишутся. Отставание реплики, глубина очередей, DLQ и возраст копии выводятся отдельными панелями платформы, а не метками приложения.

## Проверка каталога

`defense/metrics/check.sh` компилирует Python, гоняет счётчики в памяти, читает JSON панелей и выполняет `docker compose config` с фиктивными параметрами. В этой копии скрипт не запускался. Контейнеры, образы и живые ряды он не проверяет. Файл метрик подключает `../wire.yaml` и поэтому в config нужен файл edge: сервис `haproxy` задаёт он.

```sh
cd deploy
sh defense/metrics/check.sh
```

Факт прогона записать внизу этого файла после выполнения. Пока контейнеры не подняты, строки 9.1 и 9.2 матрицы остаются «Не проверено».

## Порядок запуска для интегратора

Все команды из каталога `deploy`. Daily этот файл не включает:

```sh
docker compose -f compose.yaml up -d
```

Defense, проект `axis-defense`, этот файл последним:

1. Наложения владельцев edge (вход TLS **19464**), HAProxy (`haproxy`), узлов `pg1` `pg2`, `mq1` `mq2` `mq3`, `etcd1` `etcd2` `etcd3`. Этот каталог их не создаёт и порт 19464 не публикует.
2. Подключить перечисленные сервисы к сети `observe`. Файл `defense/metrics/snippets/attach-observe.yaml` добавлять только в ту же команду, где сервисы уже определены. Сам по себе он не разбирается: у сервисов нет `image`.
3. Живые точки уже открыты чужими конфигами. Фрагменты этого каталога их не подменяют и второй порт не добавляют:
   - HAProxy `haproxy` отдаёт `/metrics` на `8404`. dbproxy (сервис `postgres`) тоже на `8404`.
   - Caddy пишет метрики в unix-сокет администратора. Наружу их отдаёт WAF: `GET /metrics` на `2019`.
   - etcd уже слушает `2381`.
   - Patroni отдаёт `/metrics` на `8008` узлов `pg1` и `pg2`.
   - `mq1` `mq2` `mq3` сами включают `rabbitmq_prometheus` в `start.sh`. Сервис `rabbitmq` в полном стенде — HAProxy: этот каталог не меняет его entrypoint.
4. Роль `axis_metrics` создаёт `post_init.sh` на первичном узле. Пароль читается из `defense/.local/metrics/pg.password` (только чтение, на `pg1` и `pg2`) и в вывод не попадает. Права — `pg_monitor` и `CONNECT` на базу `axis`, без чтения таблиц. Текст: `defense/metrics/postgres/monitor.sql`. `pg_hba` пускает эту роль только по `hostssl`.
5. Передать пароли окружением на время запуска, не через Git. Фиктивный файл `defense/metrics/fixtures.env` годится для `config`, к базам стенда он не подходит.
6. При необходимости положить текстовые снимки для node_exporter (каталог примонтирован только на чтение внутри контейнера, писать на хосте):

```sh
printf 'F14 accept 3\nF21 deny 1\n' | python3 defense/metrics/textfile/firewall.py > defense/metrics/textfile/firewall.prom
python3 defense/metrics/textfile/backup-age.py 1700000000 > defense/metrics/textfile/backup.prom
```

Скрипты не вызывают iptables и не читают хранилище копий.

7. Запуск:

Один этот файл без edge не разбирается: `include` тянет `defense/wire.yaml`, а там сервис `haproxy`. Запуск всего стенда:

```sh
sh deploy/defense/run.sh full graylog
```

Ручная сборка из каталога `deploy`, файл метрик последним. `attach-observe.yaml` не нужен: сеть `observe` уже добавляют `defense/ha/compose.yaml` и `defense/wire.yaml`.

```sh
docker compose --env-file defense/metrics/fixtures.env -p axis-defense \
  -f compose.yaml \
  -f defense/base/compose.yaml \
  -f defense/ha/compose.yaml \
  -f defense/edge/compose.yaml \
  -f defense/metrics/compose.yaml \
  up -d --build --scale core=2
```

Имена `ПУТЬ-EDGE.yaml` и `ПУТЬ-HA.yaml` задают владельцы тех каталогов. Без них цели `haproxy`, `pg1`, `pg2`, `mq1`, `mq2`, `mq3`, `etcd1`, `etcd2`, `etcd3` остаются DOWN. Это видно на панели и не считается успехом.

Панели: <http://127.0.0.1:3000> (логин `axis`, пароль из `GRAFANA_ADMIN_PASSWORD`). Prometheus: <http://127.0.0.1:9090>. Оба адреса только loopback.

| Панель | uid |
|---|---|
| Инвентарь целей | `axis-inventory` |
| Платформа | `axis-platform` |
| Приложение | `axis-app` |

Демонстрация 9.2: выполнить запросы API, получить `VERSION_CONFLICT` и довести задание Worker до повтора. На панели приложения должны сдвинуться гистограмма, счётчик конфликтов, возраст outbox, повторы и ошибки Worker.

## Порты

На хост публикуются только `127.0.0.1:9090` и `127.0.0.1:3000`. Остальные порты остаются в сетях Compose.

| Цель | DNS | Порт | Кто поднимает |
|---|---|---|---|
| Prometheus | prometheus | 9090 | этот каталог |
| Grafana | grafana | 3000 | этот каталог |
| Linux и текстовые снимки | node-exporter | 9100 | этот каталог |
| PostgreSQL | postgres-exporter → postgres | 9187 | экспортёр здесь, роль создаёт post_init |
| PostgreSQL HA | postgres-exporter-pg1 → pg1, postgres-exporter-pg2 → pg2 | 9187 | узлы — владелец HA |
| Redis | redis-exporter → redis | 9121 | этот каталог |
| RabbitMQ HA | mq1 mq2 mq3 | 15692 | start.sh кластера; прокси `rabbitmq` не опрашивается |
| HAProxy | haproxy | 8404 | уже в edge, сеть `observe` |
| dbproxy | postgres | 8404 | HAProxy базы, сеть `observe` |
| Caddy | waf | 2019 | WAF читает сокет администратора Caddy |
| Core, масштаб `--scale core=2` | core | 9102 | код Core, сбор через DNS |
| Worker | worker | 9104 | код Worker |
| Web / MCP | web, mcp | 9101, 9103 | рядов в этих сервисах нет |
| Patroni | pg1 pg2 | 8008, путь `/metrics` | владелец HA и локальный прокси |
| etcd | etcd1 etcd2 etcd3 | 2381 | владелец HA |

Клиенты по-прежнему ходят в DNS `postgres` и `rabbitmq`. Имена сервисов Daily не переименованы. Вход TLS 19464 принадлежит edge, не этому каталогу.

## Пробелы

Проверка `check.sh` не поднимает стенд. Семейства живых процессов с версиями образов не сверялись. 9.1 поэтому открыта.

- Образы указаны тегами без digest: сеть для фиксации digest не использовалась.
- `node-exporter` видит свой контейнер. Корень хоста и сокет Docker не монтируются, цель 9323 не опрашивается.
- Сеть `observe` не заменяет фильтрацию портов F14–F15. Prometheus не сидит в сетях `core_db` и `core_redis`, но контейнеры, которые сами вошли в `observe` (Core, Worker, edge, RabbitMQ), достижимы и по другим своим портам, пока firewall это не закроет.
- Порты 9102 и 9104 слушают все интерфейсы контейнера и не публикуются на хост. Caddy их не проксирует. Сосед по сети контейнера прочитать `/metrics` может.
- Пароль `fixture-not-a-secret` не открывает базы. `up` и `full` читают `defense/.local/metrics/pg.password` в `AXIS_METRICS_PG_PASSWORD`. PostgreSQL для экспортёра — `sslmode=require`, без проверки имени. CA Redis монтируется в экспортёр, имя `redis` сверяется.
- Плагин `rabbitmq_prometheus` на `mq1`–`mq3` включает их `start.sh`. Entrypoint прокси `rabbitmq` этот каталог не заменяет.
- Web 9101, MCP 9103, Patroni 8008 и etcd 2381 зависят от чужих сервисов. HAProxy `8404`, dbproxy `8404` и Caddy через WAF `2019` уже слушаются в полном стенде. Прямой опрос Patroni отдаёт не только `/metrics`.
- Fluent Bit, Graylog, MongoDB, Data Node и приёмник оповещений — этап 10, целей для них здесь нет.
- Четыре ВМ A–D этим каталогом не создаются. Один `node-exporter` — один хост изолированной копии.
- Дашборды и правила записаны под имена рядов postgres_exporter 0.16, redis_exporter 1.67, RabbitMQ 4 и Caddy 2.10. Если имя ряда у выбранного образа другое, панель пустая; это нужно записать при живом опросе, а не подменять константой.
- Возраст копии и счётчики firewall появляются только из файлов `textfile/*.prom`, которые оператор генерирует сам. Пример `firewall.example` экспортёр не читает.
