# Этап 5. Отказоустойчивые PostgreSQL и RabbitMQ

Наложение `deploy/defense/ha/compose.yaml` на `deploy/compose.yaml`. Запуск только из каталога `deploy`, проект Compose **`axis-defense`**. Клиенты Core и Worker не меняются: DNS-имена `postgres` и `rabbitmq`, TLS `verify-full` / проверка имени сервера, пользователи `axis_core` и `axis_worker`.

Сервис `postgres` — это dbproxy HAProxy. Сервис `rabbitmq` — TCP-прокси кворумного кластера. Узлы: `pg1`, `pg2`, `mq1`, `mq2`, `mq3`. Координация PostgreSQL: Patroni и три члена etcd.

## Что получает интегратор

| Путь | Роль |
|---|---|
| `deploy/defense/ha/compose.yaml` | Наложение. Подключать вторым файлом |
| `deploy/defense/ha/postgres/` | Patroni, первичный `axis_core`, допуск |
| `deploy/defense/ha/etcd/` | Три члена etcd только во внутренней сети |
| `deploy/defense/ha/haproxy/` | dbproxy и прокси очереди |
| `deploy/defense/ha/rabbitmq/` | Кворумные очереди с теми же именами, что у Daily |
| `deploy/defense/ha/backup/` | Базовая копия и изолированное восстановление |
| `deploy/defense/ha/scripts/` | Проверка конфигурации, допуск, аварии, копия |

Изолированный прогон хранилищ из каталога `deploy`. Используйте отдельный Docker-хост без другого проекта `axis-defense`. Не запускайте поверх лёгкого или полного стенда. Для приложения с edge и мониторингом используйте общий [сценарий Defense](../README.md).

```sh
sh defense/prepare.sh
export COMPOSE_PROJECT_NAME=axis-defense AXIS_PROFILE=defense
export AXIS_ORIGIN=https://localhost:19464 AXIS_CACHE_GENERATION=stage5-local
export COMPOSE_FILE=compose.yaml:defense/base/compose.yaml:defense/ha/compose.yaml
docker compose config --quiet
docker compose build pg1 pg2 etcd1 etcd2 etcd3 postgres rabbitmq
docker compose up -d --wait --wait-timeout 480 etcd1 etcd2 etcd3 pg1 pg2 postgres mq1 mq2 mq3 rabbitmq redis
docker compose run --build --rm --no-deps core alembic upgrade head
```

Дождитесь `Replica / streaming` в `docker compose exec pg1 patronictl -c /tmp/axis-pg/patroni.yml list`. При первом старте создание реплики может занять несколько минут. Результат `config` сам по себе не подтверждает работоспособность узлов.

Чистый стенд сам выбирает первый primary, создаёт роль `axis_core` и базу `axis`, один раз записывает допуск и на узле `mq1` объявляет кворумные очереди после сбора трёх брокеров. Пока допуск не записан, dbproxy не становится здоровым и Core не стартует.

Узлы RabbitMQ 4 регистрируются короткими именами `rabbit@mq1`, `rabbit@mq2` и `rabbit@mq3`. `RABBITMQ_USE_LONGNAME` выключен. Общий cookie записывается в `/var/lib/rabbitmq/.erlang.cookie`, владелец `rabbitmq`, режим `400`. Healthcheck вызывает `rabbitmq-diagnostics` от этого пользователя, иначе CLI ищет cookie в другом домашнем каталоге и узел не становится готовым. `post_init` и скрипт определений копируются внутрь контейнера с владельцем `postgres` или `rabbitmq` и режимом, который этому пользователю можно прочитать и выполнить. Репликация Patroni ходит с `sslmode: require` и попадает в строки `hostssl` для `replicator`.

Core остаётся в сетях `core_db` и `core_mq`, Worker в `worker_mq`. Прокси `postgres` и `rabbitmq` подключены к тем же сетям и отвечают на DNS-имена `postgres` и `rabbitmq`.

## Порты

Все новые публикации только на `127.0.0.1`.

| Публикация | Куда | Зачем |
|---|---|---|
| `127.0.0.1:19464` | `edge:443` | Чтобы этот проект не занял порт 443 Daily |
| `127.0.0.1:8404` | dbproxy `/metrics` и `/stats` | Метрики HAProxy для PostgreSQL |
| `127.0.0.1:15692` | `mq1:15692` | Prometheus RabbitMQ |
| `127.0.0.1:15693` | `mq2:15692` | Тот же порт контейнера, другой порт хоста |
| `127.0.0.1:15694` | `mq3:15692` | Тот же порт контейнера, другой порт хоста |

Порты `5432`, `5671`, `8008`, `8018`, `2379`, `2380`, `4369` и `25672` наружу не публикуются. `8018` — внутренняя проверка допуска Patroni. Клиенты ходят в `postgres:5432` и `rabbitmq:5671` по сетям Compose. Эти имена резолвятся у Core и Worker, потому что прокси стоят в `core_db`, `core_mq` и `worker_mq`.

## Поведение отказа

Patroni в асинхронном режиме сам повышает standby. `maximum_lag_on_failover` — 10 МиБ. `archive_timeout` — 900 с. Потерять можно транзакции, которые ещё не ушли на standby.

dbproxy открывает прикладной трафик только если у узла одновременно положительный primary и пара `(system id, timeline, имя узла)` совпадает с файлом допуска на томе `pg_admit`. Файл лежит вне каталога PostgreSQL. На пустом томе его пишет сам новый primary после создания `axis_core`. После смены timeline старый допуск не подходит, старые соединения обрываются (`shutdown-sessions`), Core через зависимость видит неготовый `postgres`. Оператор после сверки запускает `./defense/ha/scripts/admit.sh`.

RabbitMQ: три узла, очереди `jobs`, `results`, retry и DLQ — quorum. Клиент по-прежнему подключается к имени `rabbitmq`. Прокси здоров, пока живы минимум два брокера. `pause_minority` не даёт одиночному узлу принимать запись.

Отзыв токенов, новое поколение Redis и проверка прав — шаги приложения из регламента допуска. Этот каталог их не выполняет и клиентов не меняет. Прокси только держит паузу до `admit.sh`.

## Команды демонстрации

Стенд уже поднят командами выше. Каталог — `deploy`. Скрипты отказываются работать, если проект не `axis-defense`, и останавливают только `pg1`/`pg2`/`mq1`/`mq2`/`mq3` этого проекта.

```sh
./defense/ha/scripts/demo-pg-failover.sh
./defense/ha/scripts/demo-mq-failover.sh
```

Авария PostgreSQL: маркер в `ha_marker`, `SIGKILL` текущего primary, ожидание нового primary, отказ чтения через прокси до допуска, `admit.sh`, чтение маркера с `sslmode=verify-full` и именем `postgres`. Скрипт печатает `promotion_seconds` и `access_seconds`. Вернуть убитый узел: команда `start`, которую печатает скрипт. Patroni должен присоединить его как реплику, не как второй кластер.

Авария очереди: найти лидера `jobs`, убить только его контейнер, показать новый лидер и ответ прокси `200` при двух живых узлах. Сообщение приложения скрипт не публикует: очереди `jobs` и `results` заняты Core и Worker.

Копия и изолированное восстановление. Сначала сделайте базовую копию. Создайте точку на текущем primary **после** завершения копирования. Подставьте имя лидера из Patroni, используйте новое имя точки в каждом прогоне. Команды для отдельного стенда выше.

```sh
./defense/ha/scripts/backup.sh
primary=pg2
point="axis_$(date +%s)"
docker compose exec -T "$primary" psql -U axis_admin -d axis -v ON_ERROR_STOP=1 \
  -c "SELECT pg_create_restore_point('$point')" -c "SELECT pg_switch_wal()"
docker compose exec -T "$primary" psql -U axis_admin -d axis -c 'SELECT last_archived_wal, last_archived_time, failed_count FROM pg_stat_archiver'
```

Проверьте, что сегмент с точкой попал в архив. Используйте пустой том восстановления. При запуске `pgrestore` очищает свой каталог данных.

```sh
AXIS_RECOVERY_TARGET_NAME="$point" ./defense/ha/scripts/restore.sh
docker compose --profile restore exec pgrestore psql -U axis_admin -d axis -c 'SELECT pg_is_wal_replay_paused()'
```

`pgrestore` сидит в сети `restore_net`, слушает только `127.0.0.1` внутри контейнера и выходит, если резолвятся `etcd1` или `pg1`. В кластер его не добавлять. Для точки по времени вместо имени: `AXIS_RECOVERY_TARGET_TIME='2026-12-21 10:00:00+00'`.

Повторная базовая копия не ждёт 15 минут: скрипт вызывает `pg_switch_wal()`. Непрерывный архив WAL всё равно идёт в том `pg_backup` с таймаутом 900 с.

## Цели и формулы

Это цели продукта, не замеры данного стенда.

| Показатель | Цель | Что означает на этом стенде |
|---|---|---|
| SLO | 99,5 % за 30 суток | Бюджет простоя 216 минут. Учебное переключение в него не подставлять |
| RPO | не больше 1 часа | Для ручного восстановления VPS: базовая копия и WAL. Шаг архива до 15 минут задаёт промежуток архива, а не потерю при повышении standby |
| RTO | не больше 24 часов | До чтения и записи задач и календаря, включая сверку прав. Время `promotion_seconds` сюда не подставлять |
| Потеря при failover | не нулевая | Асинхронная репликация. Кандидат старше 10 МиБ не выбирается |
| MTTR | нет выборки | Сумма времени восстановления / число инцидентов |
| MTBF | нет выборки | Сумма времени между отказами / число отказов |

Пока нет журнала инцидентов, MTTR и MTBF не вычислены. `promotion_seconds` — время до нового primary. `access_seconds` — время до чтения через допущенный прокси. Оба числа относятся только к учебному стенду.

## Границы этой поставки

В 3.9 в отдельном проекте Docker проверены оба переключения и восстановление PostgreSQL на именованную точку. Проверка проводилась с тестовыми записями и ручным допуском. См. [журнал](../../../docs/progress.md). Секреты узлов — `deploy/defense/.local`, не Daily `deploy/.local`. Общий порядок — [deploy/defense/README.md](../README.md).

- Один хост и один проект Compose. Это не три ВМ A/B/C и не отказ всего приложения.
- etcd и REST Patroni на `8008` работают по HTTP во внутренней сети `pg_cluster`. mTLS нет: `prepare.sh` не сохраняет ключ CA, выпустить сертификаты `etcd1` и `pg1` тем же CA нельзя. Порты наружу не опубликованы.
- Узлы предъявляют уже выпущенные сертификаты имён `postgres` и `rabbitmq`. Поэтому TCP-прокси сохраняет `verify-full` без правки клиентов. Прямое подключение к имени `pg1` проверку имени не проходит.
- Удалённый `axis_admin` нужен Patroni для `pg_rewind` и открыт только в `pg_cluster`.
- Образы HAProxy и etcd не закреплены дайджестом. Entrypoint прокси — `/usr/local/bin/docker-entrypoint.sh`, как в `haproxy:alpine`; если скрипта в теге нет, образ собирает прямой запуск `haproxy -W -db`. В Alpine нет пакета `etcd`, поэтому образ ставит статический бинарник upstream `v3.5.17`. Patroni ставится при сборке `patroni[etcd3]==4.0.6`, для сборки нужен выход в сеть. Базовые образы PostgreSQL и RabbitMQ — те же дайджесты, что у Daily.
- Метрики dbproxy на `8404` без пароля и только на loopback хоста. Из контейнеров сетей `core_db` и `pg_cluster` порт тоже виден. В интернет он не публикуется.
- На хосте у `mq2` и `mq3` порты `15693` и `15694`: три раза занять `15692` на одном адресе нельзя. Внутри контейнера порт везде `15692`.
- Допуск после аварии ручной. Автоматически он пишется только на пустой том `pg_admit`.
- Смена generation Redis, отзыв токенов и готовность Core остаются интегратору.
- Демонстрация очереди не доказывает отсутствие двойного прикладного эффекта. Это проверка Core и Worker.
- Восстановление не является замером RPO, если цель — именованная точка до отзыва, а не последний WAL.
- Каталог `edge` этот файл не правит. Сдвинут только опубликованный порт, чтобы не занять 443.
- `down -v` без `-p axis-defense` не запускать. Тома etcd стирать только все три вместе с данными `pg1`, `pg2` и томом `pg_admit`.

Daily остаётся проектом `axis` и своим томом. Этот стенд его контейнеры не останавливает.
