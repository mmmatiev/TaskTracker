# Этапы 6–8 · Edge, HAProxy, k6, ACL, TLS, WAF

Наложение на `deploy/compose.yaml`. Каталог не меняет Daily и не публикует метрики HAProxy на хостовый порт 8404: его занимает прокси БД. Этот текст не фиксирует успешный прогон.

## Интегратору

Стенд поднимает общий запуск, не `deploy/prepare.sh`. Из корня репозитория:

```sh
sh deploy/defense/run.sh up
```

`run.sh up` вызывает `deploy/defense/prepare.sh`. Проект `axis-defense`. Файлы: `compose.yaml`, `defense/base/compose.yaml`, `defense/edge/compose.yaml`, последним `defense/wire.yaml`. `wire.yaml` подменяет тома Daily `./.local` на `./defense/.local`. Вход — `https://localhost:19464`. CA клиента — `deploy/defense/.local/ca.crt`. Core — `--scale core=2`. Сначала здоровые postgres, redis и rabbitmq, затем `alembic upgrade head`.

Имена сервисов Daily сохранены. Новые сервисы: `haproxy`, `waf`, `edge-dns`. Клиенты по-прежнему ходят в DNS `postgres` и `rabbitmq`. Сети `edge` и `mcp` заданы через `!override` и включают прежние сети плюс сети этого наложения. Если другой файл добавляет сеть в тот же ключ, её нужно вписать сюда при слиянии.

## Сертификаты

`deploy/defense/prepare.sh` выпускает серверный сертификат с `DNS:<сервис>,DNS:localhost,IP:127.0.0.1`. Клиент проверяет `https://localhost:19464` файлом `deploy/defense/.local/ca.crt`. Ключ CA в контейнеры не монтируется.

| Участок | Материал | Имя при проверке |
|---|---|---|
| Вход Caddy `https://localhost:19464` | `deploy/defense/.local/edge` | `DNS:localhost`, `IP:127.0.0.1` |
| Caddy → Web и MCP | тот же CA `deploy/defense/.local/ca.crt` | `web`, `mcp` |
| Caddy → HAProxy | сертификат edge | `edge` |
| HAProxy → Core `:8445` | `ca.crt` edge, тот же издатель, что у Core | `core` |
| HAProxy → Core `:8446` | клиентский сертификат `deploy/defense/.local/mcp` | издатель `client-ca` |
| WAF → Caddy | `ca.crt`, сертификат и ключ edge | SNI `edge` |
| k6 → `:9443` | сервер — `deploy/defense/.local/ca.crt`, клиент — `deploy/defense/.local/mcp/client.crt` и `client.key` | `https://localhost:9443` |

Отдельный CA в `run/` нужен только двум ВМ. Он не подменяет вход Compose.

## Порты

Все опубликованные порты — на `127.0.0.1`.

| Порт хоста | Куда | Назначение |
|---|---|---|
| 19464 | Caddy `:443` | обычный Web, API и MCP, без квоты 10/мин |
| 19465 | WAF `:8447` | демонстрация трёх правил |
| 2019 | сторож WAF | только `GET /metrics` с сокета администратора Caddy |
| 9443 | HAProxy | закрытый mTLS для k6 |

`8404/metrics` слушает HAProxy внутри контейнера и в сетях Compose. На хост порт не пробрасывается. Внутренний ACL Caddy — `:444`, без публикации.

## Демонстрация Compose

Стенд уже запущен: `sh deploy/defense/run.sh up`. Текущий каталог — `deploy`. CA: `defense/.local/ca.crt`.

```sh
sh defense/edge/demo.sh
```

Скрипт по очереди открывает `https://localhost:19464/`, метрики HAProxy по `http://haproxy:8404/metrics` из контейнера `edge` в сети `edge_core` и `http://127.0.0.1:2019/metrics`, заголовок `X-Axis-Replica`, затем на `https://localhost:19465` сравнивает GET и POST `/api/v1/today`, короткое JSON-тело и тело длиннее 1 МиБ из временного файла, перезапускает `waf` и шлёт 11 GET `/api/v1/demo/hello`. Если 11-й ответ не HTTP 429, скрипт завершается с ошибкой. После этого поднимает профиль `demo` и с адресов `10.214.61.10` и `10.214.61.20` открывает Web и MCP на `https://edge:444/`.

Ожидаемые признаки, которые скрипт печатает и не подменяет: у POST на `/api/v1/today` заголовок `X-WAF-Rule: method` и статус 403; у тела больше 1048576 байт — `X-WAF-Rule: size` и 413; первые 10 запросов квоты проходят, 11-й — 429 и `X-WAF-Rule: rate`. В журнале WAF у блокировки `"upstream": false`. Разрешённый адрес на `:444` не получает `X-Edge-ACL: deny`, запрещённый получает 403.

Остановка одной реплики и возврат, из каталога `deploy`, теми же файлами, что `run.sh up`:

```sh
cid=$(docker compose -p axis-defense \
  -f compose.yaml \
  -f defense/base/compose.yaml \
  -f defense/edge/compose.yaml \
  -f defense/wire.yaml \
  ps -q core | head -n 1)
docker stop "$cid"
docker start "$cid"
```

Сравнение k6, одна и две реплики, до 20 VU. Путь только закрытый `https://localhost:9443`; WAF на 19465 не участвует. Прирост заранее не предполагается. Рядом снимите `docker stats --no-stream`.

`compare.js` берёт клиентский сертификат из `K6_CERT` и `K6_KEY`. По умолчанию используется `deploy/defense/.local/mcp`. CA сервера — `defense/.local/ca.crt`. При ошибке доверия на macOS запускайте k6 на Linux с этим CA и доступом к loopback тестового HAProxy. Сохраняйте проверку TLS включённой.

```sh
docker compose -p axis-defense \
  -f compose.yaml \
  -f defense/base/compose.yaml \
  -f defense/edge/compose.yaml \
  -f defense/wire.yaml \
  up -d --scale core=1 --no-recreate --wait
SSL_CERT_FILE="$PWD/defense/.local/ca.crt" \
K6_CERT="$PWD/defense/.local/mcp/client.crt" \
K6_KEY="$PWD/defense/.local/mcp/client.key" \
MODE=one k6 run defense/edge/k6/compare.js
docker compose -p axis-defense \
  -f compose.yaml \
  -f defense/base/compose.yaml \
  -f defense/edge/compose.yaml \
  -f defense/wire.yaml \
  up -d --scale core=2 --no-recreate --wait
SSL_CERT_FILE="$PWD/defense/.local/ca.crt" \
K6_CERT="$PWD/defense/.local/mcp/client.crt" \
K6_KEY="$PWD/defense/.local/mcp/client.key" \
MODE=two k6 run defense/edge/k6/compare.js
```

Отчёт печатает `mode`, `count`, `rps`, `p95_ms`, `error_rate`, `check_rate`. Ошибка HTTP или несовпадение ответа с hello-world приводит к ненулевому коду выхода. Это контроль корректности учебного сценария, не норматив доступности Daily.

Метрики HAProxy из сети контейнера. Хостовый `127.0.0.1:8404` — прокси БД, не этот API.

```sh
docker compose -p axis-defense \
  -f compose.yaml \
  -f defense/base/compose.yaml \
  -f defense/edge/compose.yaml \
  -f defense/wire.yaml \
  exec -T edge wget -q -O - http://haproxy:8404/metrics | head
```

Caddy с хоста, только путь метрик: `curl -fsS http://127.0.0.1:2019/metrics | head`. Другой путь на 2019 отвечает 404.

## Две ВМ

Это не замена контейнерами. На двух машинах — процессы Core, на третьей — HAProxy из `vms/haproxy.cfg`. Имена `core-a` и `core-b` прописываются в `/etc/hosts` узла C. Сертификаты ВМ: `./defense/edge/prepare.sh`, каталог `run/` в git не входит.

```sh
cd deploy && ./defense/edge/prepare.sh
# на первой ВМ
sh deploy/defense/edge/vms/start.sh core-a
# на второй ВМ
sh deploy/defense/edge/vms/start.sh core-b
# на узле C, после /etc/hosts
sh deploy/defense/edge/vms/start.sh haproxy
```

Пароли `postgres.password`, `redis.password` и `rabbitmq.password` кладут в `/run/axis` на ВМ отдельно. В репозиторий их не помещают. Пока их нет, процесс может слушать порт и не быть готовым.

Учебный отзыв ключа ВМ, не вход Daily:

```sh
cd deploy && ./defense/edge/tls-rotate.sh server
./defense/edge/tls-rotate.sh client
```

Команда считает отзыв состоявшимся только если старый сертификат не проходит `openssl verify -crl_check`, а новый проходит. Замена файла без этой проверки отзывом не является. Живой вход `https://localhost:19464` после этого не меняется: ключ издателя Daily уже удалён установщиком.

## Два pod

```sh
sh deploy/defense/edge/pods/apply.sh
```

Это `kubectl apply -f deploy/defense/edge/pods/core.yaml` и `kubectl -n axis-defense get pods -o wide`. В манифесте две реплики и обязательный anti-affinity по `kubernetes.io/hostname`. Сдача 6.1 — два разных узла в колонке NODE. Один узел условие не закрывает. Secret `axis-core-run` и `axis-haproxy-run` создают на кластере, не в git. DNS HAProxy в манифесте — `10.96.0.10`; перед запуском сверьте ClusterIP `kube-dns`.

## Правила WAF

Прокси `waf.py` стоит перед Caddy на порту демонстрации. Модуль caddy-waf не собирался. Обычная работа идёт на `https://localhost:19464` и эту квоту не тратит.

1. Квота: 10 запросов за 60 секунд с прямого TCP-адреса, одно окно на все пути порта 19465. 11-й — 429.
2. Метод: на `/api/v1/today` разрешены GET и HEAD. POST останавливается до upstream.
3. Размер: JSON-команда на `/api/v1` и `/mcp` с `Content-Length` больше 1048576 отклоняется до upstream. Тело без длины читается не дальше этого порога. `Transfer-Encoding: chunked` получает 411.

Заголовки `X-Actor`, `X-Role`, `X-User-Id` снимаются. Адрес берётся с сокета, не из `X-Forwarded-For`.

IP ACL на `:443` пропускает loopback и частные сети, кроме явного запрета `10.214.61.20`, чтобы браузер через опубликованный loopback открывал приложение. Строгая пара адресов — внутренний `:444`: разрешён `10.214.61.10`, остальные, включая `10.214.61.20`, получают 403. Списки лежат в `policy/allow-ips.txt` и `policy/deny-ips.txt`.

## Границы

- `sh deploy/defense/edge/check.sh` из корня репозитория проверяет синтаксис сценариев, самопроверки правил WAF и DNS-пакета и `docker compose config`. Контейнеры эта команда не запускает.
- Локальные результаты 11 запросов и k6 с двумя контейнерами приведены в [журнале](../../../docs/progress.md). Сравнение одной и двух ВМ, исключение и возврат реплики остаются открытыми.
- Перехват имени `core` для MCP сделан сервисом `edge-dns`. На живом DNS Docker это не смотрели. Если MCP не резолвит имена, наложение MCP в `compose.yaml` — ключи `mcp.dns`, `mcp.networks`, `edge-dns`.
- Образы `haproxy:2.8-alpine` и `python:3.12-alpine` без digest: digest в этой сессии не запрашивался.
- Отзыв сертификата входа Daily этим каталогом не выполняется.
- Порт 8404 на хосте — статистика прокси БД, не API HAProxy. Метрики HAProxy читает контейнер `edge` в сети `edge_core`: `http://haproxy:8404/metrics`.
