# База защиты · этапы 1–4 и 7.1

Этот каталог — наложение на [compose.yaml](../../compose.yaml). Запуск только из `deploy`. Прокси HAProxy и файл Caddy делает каталог edge. Узлы `pg1`, `pg2`, `mq1`, `mq2`, `mq3` делает каталог ha. Здесь нет второго `haproxy` и нет второй пары БД или брокера.

Имена сервисов Daily сохраняются: `edge`, `web`, `core`, `mcp`, `worker`, `postgres`, `redis`, `rabbitmq`. Клиенты Core и Worker по-прежнему используют DNS `postgres`, `redis` и `rabbitmq`. Проект Compose — `axis-defense`. Новый порт один: loopback `127.0.0.1:19464` на уже существующий вход Caddy 443 внутри контейнера. Daily остаётся на проекте `axis` и порте 443. Метрики наружу не публикуются.

Общий указатель стенда, который собирает интегратор: [deploy/defense/README.md](../README.md).

## Границы

Скрипты показа готовы к запуску на поднятом стенде. В этой сессии выполнены разбор Python и `docker compose config` с фиктивными переменными. Живой hello, CRUD, SQL, Redis, серия, права и firewall на Linux не запускались. Строки матрицы 1.1–4.5 и 7.1 остаются непроверенными, пока показ не сохранён. Этапы 5, 6, 7.2–7.4, 8, 9 и 10 здесь не реализуются.

Пока каталог edge не подменил маршрут, API идёт из Caddy в `core:8445`, как в Daily. После подключения edge API должен идти в `haproxy`, а сертификат upstream по-прежнему на имя `core`. Масштаб `--scale core=2` показывает две реплики. Сверка серии рассчитана на одну реплику: публикация в `jobs` и чтение `results` живут в процессе Core. Успешный путь не пишет `correlation_id` в журнал процесса. Скрипт серии сверяет `outbox_event.id` с `inbox_event.event_id`: это `causation_id` ответа. Для этой сверки нужен один контейнер `core`.

Контрольная запись CRUD — таблица `defense_probe` ролью `axis_core`, вне личных данных. Скрипт удаляет её в конце. Задачи продукта физически не удаляются. Права Viewer и Executor проверяются функцией `can_read_project` внутри Core и отзывом токена через `authenticate`. Публичный REST агенту по-прежнему закрыт.

Firewall создаёт только цепочки `AVD-IN`, `AVD-OUT` и `AVD-FWD`. Политики INPUT, OUTPUT и FORWARD не меняются. Порт 22 в этих цепочках возвращается до любого DROP. DROP ограничен подсетями проекта `axis-defense`, которые не пересекаются с другими сетями Docker. Проект `axis` и его цепочки не используются. Показ F22 на время подключает контейнер `mcp` этого проекта к сети `axis-defense_core_db` и в `finally` отключает его. Снятие F07 действует до конца показа или до прерывания: обработчик возвращает правила F07. После показа цепочки AVD остаются, пока не выполнен `--remove`. Повторное создание контейнеров меняет адреса, правила нужно собрать заново.

## Интегратору

Порядок из каталога `deploy`. Сначала база, затем файлы edge, затем файлы ha. Не добавлять второй сервис `haproxy` и не переименовывать `postgres` и `rabbitmq`.

```sh
cd deploy
./prepare.sh
./defense/base/stand.sh config --quiet
./defense/base/stand.sh build
./defense/base/stand.sh up -d --wait --wait-timeout 150 postgres redis rabbitmq
./defense/base/stand.sh run --rm --no-deps core alembic upgrade head
./defense/base/stand.sh up -d --wait --wait-timeout 150
```

Две реплики Core, когда edge уже добавил `haproxy` в свой файл:

```sh
./defense/base/stand.sh -f defense/edge/compose.yaml up -d --scale core=2 --wait --wait-timeout 150
```

Имя файла edge и ha берётся из их каталогов. `stand.sh` всегда задаёт проект `axis-defense` и файлы `compose.yaml` плюс `defense/base/compose.yaml`. Чужой `-f` добавляется аргументом и не заменяет эти два. Обычный `docker compose up` в `deploy` поднимает Daily, для защиты его не использовать.

Владелец на этом стенде:

```sh
./defense/base/stand.sh run --rm --no-deps core python -m axis_core.owner init owner
```

Секреты остаются в `deploy/.local`, который создаёт `./prepare.sh`. В Git их нет. Это синтетический набор локального стенда, не ключи продакшена.

## Показ

Переменные входа задаются в окружении процесса и в README не записываются.

```sh
export AXIS_OWNER_LOGIN=owner
export AXIS_OWNER_PASSWORD='пароль-из-терминала'
python3 defense/base/demo.py hello
python3 defense/base/demo.py crud
python3 defense/base/demo.py sql
python3 defense/base/demo.py redis
python3 defense/base/demo.py series
python3 defense/base/demo.py rights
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
