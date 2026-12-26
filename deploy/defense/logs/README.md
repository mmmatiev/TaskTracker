# Журналы Defense, этап 10

Каталог — наложение на `deploy/compose.yaml`. Его подключают из каталога `deploy` к проекту Compose `axis-defense`. В проект Daily с именем `axis` этот файл не входит. Имена `edge`, `web`, `core`, `mcp`, `worker`, `postgres`, `redis` и `rabbitmq` не меняются. `postgres` и `rabbitmq` остаются DNS-именами клиентов. Узлы `pg1`, `pg2`, `mq1`, `mq2`, `mq3`, сервис `haproxy` и флаг `--scale core=2` задают соседние наложения; здесь они только источники событий.

Основной профиль — Graylog с MongoDB и Data Node. ELK и Splunk запускаются по очереди вместо него. Доставка — Fluent Bit. Пороги считает `alert-watcher`, закрытый канал — `alert-receiver` на HTTPS 9444.

## Интегратору: пути и порядок

Рабочий каталог — `deploy`. Не использовать `--remove-orphans`: иначе Compose снимет сервисы других наложений.

1. Поднять приложение и остальные наложения Defense тем же проектом `axis-defense`. Вход TLS приложения `19464` задаёт наложение Edge. Этот каталог его не публикует.
2. `./defense/logs/prepare.sh`
   Пишет учебные сертификаты и пароли в `deploy/defense/logs/.local/`. Каталог в `.gitignore`. Это не боевые секреты.
3. Основной профиль: `./defense/logs/up.sh graylog`
4. События и пороги на хосте, без контейнеров: `./defense/logs/demo.sh all`
5. После старта профиля — поиск и приёмник: `./defense/logs/demo.sh search`
6. Другой профиль, по очереди: `./defense/logs/up.sh elk` или `./defense/logs/up.sh splunk`. Скрипт останавливает сервисы прежнего профиля и не удаляет тома.

Проверка слияния без запуска контейнеров:

```bash
./defense/logs/config-check.sh
```

Скрипт подставляет фиктивные `GRAYLOG_PASSWORD_SECRET`, `GRAYLOG_ROOT_PASSWORD_SHA2`, `ELASTIC_PASSWORD`, `SPLUNK_PASSWORD` и `SPLUNK_HEC_TOKEN`. Вывод `docker compose config` с настоящими учебными паролями из `.local/env` в отчёт не копировать.

Ручная сборка того же проекта, если интегратор уже держит свой список `-f`:

```bash
docker compose -p axis-defense --project-directory "$PWD" \
  -f compose.yaml \
  -f defense/logs/compose.yaml \
  -f defense/logs/profiles/graylog.yaml \
  up -d --no-build
```

Перед этой командой нужен `AXIS_LOG_PROFILE=graylog` и переменные из `.local/env`. Для ELK или Splunk меняется только последний файл и `AXIS_LOG_PROFILE` (`elk` или `splunk`).

Журналы Docker на ВМ, без сокета:

```bash
export AXIS_DOCKER_LOG_DIR=/var/lib/docker/containers
export AXIS_HOST_LOG_DIR=/var/log
```

По умолчанию оба пути остаются внутри `deploy/defense/logs/inbox`. Сокет Docker не монтируется.

Куда писать события соседним агентам: `deploy/defense/logs/inbox/<узел>/<сервис>.jsonl`. Поля: `ts`, `node`, `service`, `instance`, `outcome`, `correlation_id`, `message`. Для отказа Core добавить `check=core`, `replica` и текст `Server core_api/<replica> is DOWN|UP`. Для входа — `event=auth_failure` и `account` тестовой учётной записи, без пароля.

## Порты

Все опубликованные порты этого каталога — `127.0.0.1`.

| Куда | Порт на loopback | Куда внутри `defense_logs` |
|---|---|---|
| Прокси Graylog | 19000 | `logs-graylog:9000` |
| Прокси Splunk | 18000 | `logs-splunk:8000` |
| Прокси Kibana | 15601 | `logs-kibana:5601` |
| Приёмник alert/warning | 9444 | `alert-receiver:9444` |

GELF TCP/TLS `12201`, MongoDB `27017`, Data Node `8999` и `9200`, Elasticsearch `9200`, Logstash `8448`, Splunk HEC `8088`, метрики Fluent Bit `2020` и Graylog `9833` на хост не публикуются. Экспортёры MongoDB `9216` и Data Node `9114` сюда не входят.

Сеть `defense_logs` внутренняя, IPv6 выключен.

## Демонстрация

`./defense/logs/demo.sh all` пишет различимые события узлов A–D, две минуты отказов `core-1` по меткам времени, восстановление, пять отказов `demo-owner` за минуту и учебную строку с `fixture-secret-value`. Затем печатает решения `core_check_down_2m`, `core_check_recovered` и `auth_failure_5_per_minute`. Очистка тестового inbox выполняется командой `./defense/logs/demo.sh clean`. Для отдельной проверки фильтра запустите `lua5.4 tests/check_redaction.lua` из корня проекта. Она выполняет файл фильтра с тем же списком полей, не запуская Fluent Bit.

На запущенном профиле те же файлы забирает Fluent Bit, фильтр `fluent-bit/redact.lua` вырезает пароли, токены и закрытые ключи, помечает запись `axis_collected` и отбрасывает уже пересланные строки с этим признаком. `alert-watcher` шлёт белый список полей на приёмник и пишет копию в `inbox/D/watcher-sent.jsonl`, чтобы уведомление тоже попало в активный профиль.

Поиск:

- Graylog: `service:haproxy`, `service:core`, `rule:core_check_down_2m`, `account:demo-owner`. Вход `https://127.0.0.1:19000`, пользователь `admin`, пароль из `.local/graylog.password`.
- ELK: индекс `axis-logs-*` в Kibana `https://127.0.0.1:15601`. Учётная запись `elastic`, пароль `ELASTIC_PASSWORD` из `.local/env`.
- Splunk: `index=main sourcetype=axis:log` на `https://127.0.0.1:18000`.
- Приёмник: `curl -fsS --cacert defense/logs/.local/certs/ca.crt https://127.0.0.1:9444/received`.

CA в системное хранилище не устанавливается. Для curl указать `defense/logs/.local/certs/ca.crt`.

## Профили

Graylog — образ `graylog/graylog:6.1`, Data Node `graylog/graylog-datanode:6.1`, MongoDB `mongo:7.0`. `logs-bootstrap` ждёт API и создаёт вход GELF TCP/TLS 12201 сертификатами `/etc/graylog/tls/gelf.crt` и `gelf.key`. Если версия образа изменила preflight, вход открывается вручную: `https://127.0.0.1:19000`, provision Data Node, затем System → Inputs → GELF TCP, порт 12201, TLS, те же файлы. Повторить сервис: `docker compose -p axis-defense --project-directory "$PWD" -f defense/logs/compose.yaml -f defense/logs/profiles/graylog.yaml up -d --no-deps logs-bootstrap`.

ELK — Elasticsearch, Logstash и Kibana `8.17.0`, лицензия `basic`, trial не включается. Logstash принимает HTTPS JSON на 8448. На хосте Elasticsearch может не стартовать, пока `vm.max_map_count` меньше 262144. Этот каталог sysctl не меняет.

Splunk — образ `splunk/splunk:9.4`. В файле нет `SPLUNK_START_ARGS` и нет принятия лицензии. Пока оператор сам не прочитает лицензию и не задаст переменную в своей оболочке, контейнер может завершиться. Это ожидаемая граница, а не ошибка скрипта. HEC внутри сети проверяет TLS без сверки имени: сертификат выпускает сам образ при первом старте, порта 8088 на хосте нет.

Одновременно держать Graylog и ELK не нужно: оба слушают 9200 внутри своих контейнеров, а демонстрация этапа — последовательные прогоны. `up.sh` останавливает неактивный профиль.

## Границы этой копии

В 3.9 прошли проверки конфигурации трёх профилей, Python и Lua на синтетических строках, доставка трёх тестовых уведомлений по HTTPS из alert-watcher в alert-receiver. Проверка готовности приёмника использует локальный CA. Образы журналов не закреплены по дайджестам. Закрепить дайджесты перед стендом. Общий порядок — [deploy/defense/README.md](../README.md).

Не проверено живое создание индекса Graylog, приём HEC Splunk и запись в Elasticsearch. Ротация индексов остаётся настройкой профиля на объём тестового дня. Память учебного профиля уменьшена (`mem_limit`, куча Graylog 512 МБ) и может не хватить на узле D вместе с Prometheus и Grafana: их контейнеры в этот каталог не входят.

Фильтр убирает известные имена полей и формы `password=`, `token:` и `Bearer`. Он не заменяет запрет писать секреты в журнал. Строка `fixture-secret-value` в inbox — только доказательство фильтра, её удаляет `demo.sh clean`.

Локальный файл Fluent Bit `/collected/events.jsonl` — шаблон нескольких полей. Если в `message` есть кавычки, строка файла может быть невалидным JSON. Для показа искать событие в активном профиле и в `https://127.0.0.1:9444/received`.

Учебные ключи в `.local/certs` читаются контейнерами (режим 644, каталог не коммитится). Это локальная копия на 30 дней, не хранилище боевых ключей.
