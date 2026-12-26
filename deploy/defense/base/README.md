# База защиты · этапы 1–4 и 7.1

Этот каталог — наложение на [compose.yaml](../../compose.yaml). Запуск только из `deploy`. Прокси HAProxy и файл Caddy делает каталог edge. Узлы `pg1`, `pg2`, `mq1`, `mq2`, `mq3` делает каталог ha. Здесь нет второго `haproxy` и нет второй пары БД или брокера.

Имена сервисов Daily сохраняются: `edge`, `web`, `core`, `mcp`, `worker`, `postgres`, `redis`, `rabbitmq`. Клиенты Core и Worker по-прежнему используют DNS `postgres`, `redis` и `rabbitmq`. Проект Compose — `axis-defense`. Новый порт один: loopback `127.0.0.1:19464` на уже существующий вход Caddy 443 внутри контейнера. Daily остаётся на проекте `axis` и порте 443. Метрики наружу не публикуются.

Общий указатель стенда, который собирает интегратор: [deploy/defense/README.md](../README.md).

## Границы

Скрипты показа рассчитаны на уже поднятый стенд. Охват локального прогона и открытые проверки приведены в [отчёте 3.9](../../../docs/audit/README.md). Этапы 5, 6, 7.2–7.4, 8, 9 и 10 здесь не реализуются. Общий запуск — [deploy/defense/README.md](../README.md).

Пока каталог edge не подменил маршрут, API идёт из Caddy в `core:8445`, как в Daily. После подключения edge API должен идти в `haproxy`, а сертификат upstream по-прежнему на имя `core`. Масштаб `--scale core=2` показывает две реплики. Сверка серии рассчитана на одну реплику: публикация в `jobs` и чтение `results` живут в процессе Core. Успешный путь не пишет `correlation_id` в журнал процесса. Скрипт серии сверяет `outbox_event.id` с `inbox_event.event_id`: это `causation_id` ответа. Для этой сверки нужен один контейнер `core`.

Контрольная запись CRUD — временная таблица `defense_probe` ролью `axis_core`, вне личных данных. Скрипт удаляет её в конце. Задачи продукта физически не удаляются. Права Viewer и Executor проверяются функцией `can_read_project` внутри Core и отзывом токена через `authenticate`. Публичный REST агенту по-прежнему закрыт.

Firewall создаёт только цепочки `AVD-IN`, `AVD-OUT` и `AVD-FWD`. Политики INPUT, OUTPUT и FORWARD не меняются. Порт 22 в этих цепочках возвращается до любого DROP. DROP ограничен подсетями проекта `axis-defense`, которые не пересекаются с другими сетями Docker. Проект `axis` и его цепочки не используются. Показ F22 на время подключает контейнер `mcp` этого проекта к сети `axis-defense_core_db` и в `finally` отключает его. Снятие F07 действует до конца показа или до прерывания: обработчик возвращает правила F07. После показа цепочки AVD остаются, пока не выполнен `--remove`. Повторное создание контейнеров меняет адреса, правила нужно собрать заново.

## Интегратору

Сценарии этого каталога ходят в стенд `sh deploy/defense/run.sh up` из корня репозитория. Проект `axis-defense`. Файлы: `compose.yaml`, `defense/base/compose.yaml`, `defense/edge/compose.yaml`, последним `defense/wire.yaml`. Вход — `https://localhost:19464`. CA — `deploy/defense/.local/ca.crt`. Core поднимается с `--scale core=2`. Второй сервис `haproxy` не добавлять, `postgres` и `rabbitmq` не переименовывать.

`run.sh up` сам вызывает `deploy/defense/prepare.sh`. Секреты пишутся в `deploy/defense/.local`. Это отдельная учебная копия, не `deploy/.local`. В Git её нет. Команда Compose из каталога `deploy` без `-p axis-defense` и без этих четырёх `-f` читает Daily `compose.yaml`.

Владелец на этом стенде, из каталога `deploy`:

```sh
docker compose -p axis-defense \
  -f compose.yaml \
  -f defense/base/compose.yaml \
  -f defense/edge/compose.yaml \
  -f defense/wire.yaml \
  run --rm --no-deps core python -m axis_core.owner init owner
```

## Показ

Стенд уже поднят: `sh deploy/defense/run.sh up`. Скрипт открывает `https://localhost:19464` и проверяет `deploy/defense/.local/ca.crt`. Для команд с авторизацией пароль вводится в терминале без эха. Для автоматических прогонов можно задать AXIS_OWNER_PASSWORD через защищённое окружение процесса.

```sh
export AXIS_OWNER_LOGIN=owner
python3 defense/base/demo.py hello
python3 defense/base/demo.py crud
python3 defense/base/demo.py sql
python3 defense/base/demo.py redis
python3 defense/base/demo.py rights

# Временное изменение числа реплик только в лёгком Defense на время показа серии.
(
  set -e
  export COMPOSE_PROJECT_NAME=axis-defense
  export COMPOSE_FILE=compose.yaml:defense/base/compose.yaml:defense/edge/compose.yaml:defense/wire.yaml
  trap 'docker compose up -d --no-deps --no-recreate --wait --scale core=2 core' EXIT
  docker compose up -d --no-deps --no-recreate --wait --scale core=1 core
  python3 defense/base/demo.py series
)
```

`series` требует ровно один запущенный `core`. `sql` вызывает существующий `tests/schema.sh` против проекта `axis-defense`: сравнивает миграции 001–006 с чистой временной базой и удаляет её.

Firewall только на Linux, от root, при запущенном проекте `axis-defense`:

```sh
python3 defense/base/firewall.py --sample
python3 defense/base/firewall.py --render
sudo python3 defense/base/firewall.py --demo
sudo python3 defense/base/firewall.py --remove
```

`--sample` печатает фиктивные адреса и ничего не применяет. `--render` читает адреса только контейнеров `axis-defense`. `--demo` показывает счётчики, новое соединение Core к `postgres:5432`, отказ MCP к тому же порту, ошибку после снятия F07 и успешное соединение после автоматического возврата F07. `--remove` удаляет только три цепочки AVD.
