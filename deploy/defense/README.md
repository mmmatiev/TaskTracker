# Defense · общий запуск

Изолированная копия учебного стенда. Проект Compose — `axis-defense`. Daily остаётся проектом `axis` и портом 443. Этот каталог его не останавливает и не читает `deploy/.local`.

Секреты приложения пишет `deploy/defense/prepare.sh` в `deploy/defense/.local`. Журналы — в `deploy/defense/logs/.local`. Оба каталога в `.gitignore`. Это учебные ключи, не ключи продакшена и не копия Daily.

Общий вход WAF для Web, API и MCP с лимитом 10 запросов в минуту на IP — только `127.0.0.1:19464`. Новые порты хоста тоже только на loopback. Метрики наружу не публикуются.

Статусы [матрицы](../../docs/03-defense-matrix.md) и границы [локальной проверки](../../docs/audit/README.md) ведутся отдельно от готовности конфигурации. Успешные `check.sh` и `run.sh config` подтверждают модель Compose. Для зачёта требуется живой показ каждого сценария.

## Интегратору

Рабочий каталог Compose — `deploy`. Из корня репозитория:

```sh
sh deploy/defense/run.sh config
sh deploy/defense/run.sh up
sh deploy/defense/run.sh owner
sh deploy/defense/run.sh full graylog
sh deploy/defense/run.sh ps
sh deploy/defense/run.sh down
```

`config` проверяет все три профиля и подставляет фиктивные параметры. Секреты не читает. `up` и `full` фиктивные пароли не подставляют: берут свои файлы из `deploy/defense/.local` и не печатают их. `up` — облегчённый стенд: Web, HAProxy, WAF, `--scale core=2`, одна PostgreSQL и один RabbitMQ. `full` добавляет HA, метрики и один профиль журналов: `graylog` (по умолчанию), `elk` или `splunk`.

Первый запуск `up` и `full`: сначала `docker compose build`, затем `docker compose up --wait postgres redis rabbitmq`, и только после этого `alembic upgrade head`. Иначе миграция обгоняет базу. Дальше поднимается остальной стенд.

## Очередность демонстрации

1. `sh deploy/defense/run.sh config` — три профиля, только модель.
2. `sh deploy/defense/run.sh up` — сборка, ожидание PostgreSQL, Redis и RabbitMQ, `alembic upgrade head`, `--scale core=2`.
3. `sh deploy/defense/run.sh owner` — первый владелец в уже работающем core.
4. CA `deploy/defense/.local/ca.crt` и вход Web на `https://localhost:19464`.
5. Два GET `/api/v1/demo/hello`: HTTP 200 и заголовок `X-Axis-Replica`. На этой копии это локальные контейнеры.
6. Дальше этапы по таблице ниже, каждый отдельно. WAF, переключение БД и брокера, мониторинг, журналы и k6 этой пятёркой не закрываются.

На тестовой копии `av-web-cu7z1ywq` отдельные `-f` base, edge и wire уже прошли сборку, три зависимости и `alembic upgrade head`. `curl` с CA открыл `https://localhost:19464/`. Два GET `/api/v1/demo/hello` вернули HTTP 200 и `X-Axis-Replica` `core1` и `core2`. Это локальные контейнеры, не pod и не ВМ. `config` и `check` трёх профилей прошли. До восстановления на `av-web-cu7z1ywq` через `https://localhost:19465/api/v1/demo/hello` за окно 60 сек получены 10 HTTP 200 и один HTTP 429 с `X-WAF-Rule` `rate`. Строка 8.1 отмечена частично. Строки 8.2 и 8.3 открыты. Этап 8 целиком не аттестован. Новый запуск пока не подтверждён. Остальные строки матрицы остаются «Не проверено». Реальный failover не выполнялся. Мониторинг не запускался. В полном профиле на новой базе готовится автоматическая роль `axis_metrics`, ей нужен отдельный контроль.

## Первый вход и CA

`owner` запускают после `up` или `full`, когда core уже работает. Скрипт входит в запущенную реплику (`exec --index 1`) и выполняет только интерактивную команду `python -m axis_core.owner init owner`. Пароль от 12 до 1024 символов вводится дважды в терминале. Скрипт пароль не печатает и не записывает. Повтор оставляет существующего владельца без изменений. `reset` не вызывается, пароль этим шагом не сбрасывается. Без терминала команда останавливается.

Вход: `https://127.0.0.1:19464` и `https://localhost:19464`. Сертификат выпущен локальным CA `deploy/defense/.local/ca.crt`, в именах есть `localhost`. Скрипт не ставит этот CA в доверие системы. Браузер без отдельного доверия покажет предупреждение. Проверка с CA:

```sh
curl --cacert deploy/defense/.local/ca.crt https://localhost:19464/
curl --cacert deploy/defense/.local/ca.crt -D - https://localhost:19464/api/v1/demo/hello -o /dev/null
```

k6 ходит на `https://localhost:9443`. Клиентские файлы в `deploy/defense/edge/k6/compare.js` по умолчанию — `deploy/defense/.local/mcp/client.crt` и `client.key` (`K6_CERT` и `K6_KEY` подменяют их). CA сервера k6 берёт из `SSL_CERT_FILE`. Из каталога `deploy`:

```sh
SSL_CERT_FILE="$PWD/defense/.local/ca.crt" k6 run defense/edge/k6/compare.js
```

Порт `9443` публикует Docker Desktop только если у `haproxy` есть сеть `edge_public`. Сети `edge_core` и `haproxy_front` — `internal: true`. Пока контейнер сидит только в них, публикация `9443` не появляется. `edge_public` добавлена только сервису `haproxy`. Сети `waf` этот файл не описывает заново.

`ps` — это `docker compose -p axis-defense ... ps -a`. `down` — `docker compose -p axis-defense ... down --remove-orphans`. Обе команды строго проекта `axis-defense`, без смешивания профилей `graylog`, `elk` и `splunk` и без удаления томов. `down -v` скрипт не передаёт.

Порядок файлов из каталога `deploy`. Поздний файл побеждает. `defense/wire.yaml` всегда последний. `include` в `defense/metrics/compose.yaml` нет: include не слияние.

| Шаг | Файлы | Что появляется |
|---|---|---|
| Облегчённый `up` | `compose.yaml`, `defense/base/compose.yaml`, `defense/edge/compose.yaml`, `defense/wire.yaml` | Имена Daily, порт 19464, `haproxy`, `waf`, `--scale core=2` |
| Полный `full` и `config` | `compose.yaml`, `defense/base/compose.yaml`, `defense/ha/compose.yaml`, `defense/edge/compose.yaml`, `defense/metrics/compose.yaml`, `defense/logs/compose.yaml`, `defense/logs/profiles/<профиль>.yaml`, затем `defense/wire.yaml` | `pg1` `pg2`, `mq1` `mq2` `mq3`, Prometheus, один стек журналов |
| `ps` и `down` | файлы полного стенда без `profiles/*.yaml`, `defense/wire.yaml` последним | контейнеры проекта `axis-defense`, профили журналов вместе не собираются |

Каталог `deploy/defense/edge` файлом `wire.yaml` не правится: его монтирования переписывает последний `-f defense/wire.yaml`, поэтому путь `./defense/.local` стоит вместо Daily `./.local`.

Имена сервисов Daily сохраняются: `edge`, `web`, `core`, `mcp`, `worker`, `postgres`, `redis`, `rabbitmq`. Клиенты по-прежнему ходят в DNS `postgres`, `redis` и `rabbitmq`. В полном стенде `postgres` и `rabbitmq` — TCP-прокси к `pg1`/`pg2` и `mq1`/`mq2`/`mq3`. Отдельный балансировщик HTTP — сервис `haproxy`.

Ручная проверка модели, та же, что у `run.sh config`, из каталога `deploy`:

```sh
docker compose -p axis-defense \
  -f compose.yaml \
  -f defense/base/compose.yaml \
  -f defense/ha/compose.yaml \
  -f defense/edge/compose.yaml \
  -f defense/metrics/compose.yaml \
  -f defense/logs/compose.yaml \
  -f defense/logs/profiles/graylog.yaml \
  -f defense/wire.yaml \
  config --quiet
```

Для `elk` и `splunk` меняется только файл профиля. `defense/wire.yaml` остаётся последним. `run.sh config` прогоняет все три профиля так же.

Перед `up` и `full` скрипт сам вызывает `deploy/defense/prepare.sh`. Уже готовый `defense/.local` с файлом `.complete` не переписывается. Если каталог уже есть, но `.complete` нет, скрипт отказывается и не делает `rm -rf`. Пароль Grafana пишется отдельно в `deploy/defense/.local/grafana/admin.password`. Пароль экспортёра PostgreSQL — в `deploy/defense/.local/metrics/pg.password`. Для Redis экспортёр берёт `deploy/defense/.local/redis/redis.password`. В вывод эти значения не попадают. Журналы `full` читает из `deploy/defense/logs/.local/env`.

## Команды 1–10

Каталог команд — `deploy`, если не сказано иное. Пароли в README не записываются.

| Этап | Команда | Куда смотреть |
|---|---|---|
| 1 | После `run.sh up` выполнить `run.sh owner`, затем открыть `https://127.0.0.1:19464` | Смысл продукта — [07-spec](../../docs/07-spec.md). CA — `deploy/defense/.local/ca.crt`. Пароль владельца задаётся в терминале и не сбрасывается |
| 2 | `python3 defense/base/demo.py hello` и `sh defense/run.sh ps` | hello-world и четыре процесса плюс зависимости |
| 3 | `python3 defense/base/demo.py crud`, затем `sql`, `redis`, `series` | `series` ждёт один контейнер `core`, не `--scale core=2` |
| 4 | `python3 defense/base/firewall.py --sample` | `--render` и `--demo` читают живой проект и для `--demo` нужен root. В `check.sh` их нет |
| 5 | `./defense/ha/scripts/demo-pg-failover.sh`, `./defense/ha/scripts/demo-mq-failover.sh`, `./defense/ha/scripts/backup.sh` | На отдельном стенде [HA](ha/README.md). Допуск вручную во втором терминале после сверки прав |
| 6 | `run.sh up` уже передаёт `--scale core=2`. Останов одной реплики — командами edge | [edge/README](edge/README.md) |
| 7 | Сценарии ACL, TLS и ротации — каталог edge | `./defense/edge/demo.sh`, `./defense/edge/tls-rotate.sh` |
| 8 | Тот же показ edge: лимит, метод, размер | Единый вход `127.0.0.1:19464` |
| 9 | После `run.sh full` открыть `http://127.0.0.1:3000` и `http://127.0.0.1:9090` | Логин Grafana `axis`. Пароль — отдельный файл `deploy/defense/.local/grafana/admin.password`, скрипт его не печатает |
| 10 | `sh deploy/defense/run.sh full graylog`, затем отдельно `elk` и `splunk` | Поиск и пороги: `./defense/logs/demo.sh all` |

Профиль журналов в `full` один за запуск. Скрипт не принимает лицензию Splunk и не ставит `SPLUNK_START_ARGS`.

## Ресурсы

Числа ниже — сумма `mem_limit` в Compose, не замер.

| Состав | Сумма лимитов | Что это значит |
|---|---|---|
| `up` | около 3,7 ГиБ | edge 128, web 128, core 512×2, mcp 256, worker 256, postgres 768, redis 192, rabbitmq 768, haproxy 64, waf 64, edge-dns 32. Вместе с ОС на 4 ГиБ тесно |
| `full graylog` | около 10 ГиБ лимитов | Вместо одиноких postgres и rabbitmq — прокси, `pg1`/`pg2` по 512, `mq1`–`mq3` по 512, etcd 128×3, Prometheus и Grafana, Graylog с Data Node 1536 и Mongo 512 |
| `full elk` или `splunk` | тот же порядок | Elasticsearch или Splunk сами по 1,5–3 ГиБ лимита |

План площадки в [эксплуатации](../../docs/03-operations.md): A и B по 2 vCPU / 4 ГиБ, C 2 vCPU / 4 ГиБ, D 4 vCPU / 8 ГиБ. Один хост со всем `full` в эти 8 ГиБ не укладывается, если лимиты заняты одновременно. Это потолок контейнеров, не обещание, что процессы столько съедят.

## Границы

- Один проект Compose на одном хосте. Это не четыре ВМ и не отказ всего приложения. Потеря узла с `edge` и `haproxy` закрывает вход, даже если кворум БД жив.
- etcd и REST Patroni на `8008` — HTTP во внутренней сети. mTLS там нет. Порт `8008` отдаёт весь REST Patroni, не только `/metrics`.
- Метрики etcd слушают `2381` внутри сети `observe`. На хост этот порт не публикуется. `127.0.0.1:8404` — статистика прокси БД. `127.0.0.1:9090` и `127.0.0.1:3000` — Prometheus и Grafana. `127.0.0.1:2019` — метрики WAF, тоже loopback.
- В полном профиле на новой базе готовится автоматическая роль `axis_metrics`. Ей нужен отдельный контроль. Пока его нет, не считать, что экспортёры PostgreSQL снимают ряды. Мониторинг этой копией не запускался. Текст прав — `defense/metrics/postgres/monitor.sql`. Фиктивный пароль остаётся только у `config` и `check.sh`. `up` и `full` передают пароль из `deploy/defense/.local/metrics/pg.password`.
- Плагин Prometheus на `mq1`–`mq3` включается их `start.sh`. Сервис `rabbitmq` в полном стенде остаётся прокси и не становится брокером.
- Реплика `pg2` здорова по Patroni `/health`, а не по файлу первичной инициализации. Прикладной трафик через прокси открывается только после допуска.
- Сертификат входа выпускает `prepare.sh` на имена `edge` и `localhost`. Проверка `verify-full` к DNS `postgres` и `rabbitmq` рассчитана на эти же имена. Прямое имя `pg1` такую проверку не проходит.
- Журналы Graylog, ELK и Splunk не держатся вместе. Elasticsearch может не стартовать, пока `vm.max_map_count` меньше 262144. Этот каталог sysctl не меняет.
- Образы HAProxy, etcd, Prometheus, Grafana и стеков журналов закреплены тегом, не дайджестом. Сборка Patroni и etcd при `up --build` ходит в сеть за пакетами.
- Firewall `--demo` меняет цепочки `AVD-*` на Linux и требует root. `check.sh` этого не делает.
- `series` в показе этапа 3 не доказывает две реплики Core. Для сверки нужен один `core`.
