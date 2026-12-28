# Этапы 6–8 · Edge, HAProxy, k6, ACL, TLS, WAF

Наложение на `deploy/compose.yaml`. Каталог не меняет Daily и не публикует метрики HAProxy на хостовый порт 8404: его занимает прокси БД. Этот текст не фиксирует успешный прогон.

## Интегратору

Стенд поднимает общий запуск, не `deploy/prepare.sh`. Из корня репозитория:

```sh
sh deploy/defense/run.sh up
```

`run.sh up` вызывает `deploy/defense/prepare.sh`. Проект `axis-defense`. Файлы: `compose.yaml`, `defense/base/compose.yaml`, `defense/edge/compose.yaml`, последним `defense/wire.yaml`. `wire.yaml` подменяет тома Daily `./.local` на `./defense/.local`. Вход — `https://localhost:19464`. CA клиента — `deploy/defense/.local/ca.crt`. Core — `--scale core=2`. Сначала здоровые postgres, redis и rabbitmq, затем `alembic upgrade head`.

В Defense MCP обращается к `haproxy:8446` по сети `haproxy_front` с проверкой имени `edge`. Общей сети `mcp_core` у адаптера с Core в этом профиле нет. В Daily остаётся прямой mTLS до Core. Балансировщик проверяет готовность обеих реплик по HTTPS на порту 8445. Для внутреннего backend с другим портом проверки необходимо явно задавать `check-ssl`.

## Сертификаты

`deploy/defense/prepare.sh` выпускает серверный сертификат с `DNS:<сервис>,DNS:localhost,IP:127.0.0.1`. Клиент проверяет `https://localhost:19464` файлом `deploy/defense/.local/ca.crt`. Ключ CA в контейнеры не монтируется.

| Участок | Материал | Имя при проверке |
|---|---|---|
| Вход WAF `https://localhost:19464` | `deploy/defense/.local/edge` | `DNS:localhost`, `IP:127.0.0.1` |
| Caddy → Web и MCP | тот же CA `deploy/defense/.local/ca.crt` | `web`, `mcp` |
| Caddy → HAProxy | сертификат edge | `edge` |
| HAProxy → Core `:8445` | `ca.crt` edge, тот же издатель, что у Core | `core` |
| MCP → HAProxy `:8446` | клиентский сертификат MCP и серверный сертификат edge | `edge` |
| HAProxy → Core `:8446` | клиентский сертификат `deploy/defense/.local/mcp` | издатель `client-ca` |
| WAF → Caddy | `ca.crt`, сертификат и ключ edge | SNI `edge` |
| k6 → `:9443` | сервер — `deploy/defense/.local/ca.crt`, клиент — `deploy/defense/.local/mcp/client.crt` и `client.key` | `https://localhost:9443` |

Отдельный CA в `run/` нужен для ВМ и учебной ротации. Он не подменяет вход Compose.

## Порты

Все опубликованные порты — на `127.0.0.1`.

| Порт хоста | Куда | Назначение |
|---|---|---|
| 19464 | WAF `:8447` | Web, API и MCP с общей квотой 10/мин |
| 2019 | сторож WAF | только `GET /metrics` с сокета администратора Caddy |
| 9443 | HAProxy | закрытый mTLS для k6 |

`8404/metrics` слушает HAProxy внутри контейнера и в сетях Compose. На хост порт не пробрасывается. Вход Caddy доступен только от WAF и локальной проверки здоровья.

## Демонстрация Compose

Стенд уже запущен: `sh deploy/defense/run.sh up`. Текущий каталог — `deploy`. CA: `defense/.local/ca.crt`.

```sh
sh defense/edge/demo.sh
```

Перед показом закройте вкладки Defense и дождитесь чистого окна в 60 секунд. Скрипт проверяет 403 для метода, 413 для размера и общую квоту на 19464. В неё входят Web, отказ MCP без токена и восемь ответов от двух реплик API. Следующий вызов получает 429. У блокировок сверяется заголовок X-WAF-Rule. Отдельные клиенты проверяют ACL через WAF и запрет прямых обращений к Caddy. Любое несовпадение останавливает показ. Для обычной работы используйте Daily.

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

Сравнение k6, одна и две реплики, до 20 VU. Путь только закрытый `https://localhost:9443`; WAF на 19464 не участвует. Прирост заранее не предполагается. Рядом снимите `docker stats --no-stream`.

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

## Отзыв и замена на учебном входе

`prepare.sh` из этого каталога создаёт отдельного учебного издателя в `run/`. Секреты остаются на стенде. Профиль `rotation.yaml` нужен только для демонстрации на отдельном экземпляре Defense. Он подключает к WAF каталог с парой входного сертификата и меняет CA локальной проверки готовности. Доверие WAF к Caddy остаётся прежним. Ключи издателей в контейнеры не попадают.

Запустите стандартный Defense. В отдельном терминале из каталога `deploy` выполните команды ниже. Во время показа у этого стенда другой CA. Завершив показ, верните стандартный вход последними тремя командами.

```sh
sh defense/edge/prepare.sh
export COMPOSE_PROJECT_NAME=axis-defense AXIS_PROFILE=defense AXIS_ORIGIN=https://localhost:19464
standard=compose.yaml:defense/base/compose.yaml:defense/edge/compose.yaml:defense/wire.yaml
export COMPOSE_FILE=$standard:defense/edge/rotation.yaml
docker compose up -d --wait --no-deps --force-recreate waf
check_ingress() {
  ca=defense/edge/run/ca/ca.crt
  curl -fsS --cacert "$ca" https://localhost:19464/ -o /dev/null || return 1
  openssl s_client -connect 127.0.0.1:19464 -servername localhost -CAfile "$ca" \
    -verify_return_error </dev/null 2>/dev/null | openssl x509 -noout -serial
}
check_ingress
sh defense/edge/tls-rotate.sh server
docker compose restart waf
docker compose up -d --wait --no-deps waf
check_ingress
cat defense/edge/run/edge/tls.serial
export COMPOSE_FILE=$standard
docker compose up -d --wait --no-deps --force-recreate waf
curl -fsS --cacert defense/.local/ca.crt https://localhost:19464/ -o /dev/null
```

Сверьте новый серийный номер с `tls.serial`. Для отзыва клиента выполните `sh defense/edge/tls-rotate.sh client`. Перенесите новую пару из `run/k6` на учебный генератор. Обновите `/etc/axis/client.crl` на узле C из `run/vm/haproxy/client.crl`, проверьте конфигурацию и перезагрузите HAProxy. На новом соединении старый клиент должен получить отказ TLS, новый — 200 на GET hello и 403 на GET today. Правило CRL задано в `vms/haproxy.cfg`. Для обоих типов сертификатов скрипт сверяет старый и новый сертификат через `openssl verify -crl_check`. Обычная проверка цепочки клиентом сама по себе не подтверждает отзыв. Этот сценарий не меняет Daily.

## Два пода Core

Для локального Kubernetes нужны два рабочих узла и образ `axis-core:defense` на обоих. Убедитесь, что выбран **тестовый** контекст kubectl. Сверьте адрес DNS в манифесте с ClusterIP `kube-system/kube-dns`. В пространстве `axis-defense` нужны доступные из подов сервисы `postgres`, `redis`, `rabbitmq` с TLS и применённые миграции Core. Допустимо соединить тестовые узлы с изолированными сетями сервисов и указать адреса через `hostAliases`. Рабочий запуск Compose на хосте сам по себе этих имён внутри кластера не создаёт.

Создайте два Secret в `axis-defense` из тестовых материалов вне Git. Для `axis-core-run` нужны файлы из `deploy/defense/.local/core` (два CA, серверная пара и три файла паролей). Для `axis-haproxy-run` нужны `tls.pem` (сертификат с SAN localhost и ключ), `ca.crt` издателя Core с SAN core и `client-ca.crt` издателя нагрузочного клиента. Не включайте закрытые ключи CA.

```sh
sh deploy/defense/edge/pods/apply.sh
kubectl -n axis-defense get pods -l app=axis-core -o wide
kubectl -n axis-defense port-forward --address 127.0.0.1 deployment/axis-haproxy 9443:9443
```

Проверьте разные NODE и готовность обоих подов. Если порт 9443 на хосте занят, запустите k6 в отдельном контейнере того же пода HAProxy с клиентской парой и CA. Доступ извне к порту нагрузки не нужен. При обновлении ConfigMap, смонтированной через subPath, выполните `kubectl -n axis-defense rollout restart deployment/axis-haproxy` до port-forward.

Во втором терминале задайте `K6_CERT`, `K6_KEY` и `SSL_CERT_FILE` как в сравнении Compose. Сначала проверьте два разных значения X-Axis-Replica. Затем сравните одну и две реплики, дождавшись обновления DNS и успешных проверок после каждого изменения.

```sh
for count in 1 2; do
  kubectl -n axis-defense scale deployment/axis-core --replicas="$count"
  kubectl -n axis-defense rollout status deployment/axis-core --timeout=180s
  for request in 1 2 3 4 5 6 7 8; do
    curl -fsS --cacert "$SSL_CERT_FILE" --cert "$K6_CERT" --key "$K6_KEY" \
      -D - -o /dev/null https://localhost:9443/api/v1/demo/hello | grep -i '^x-axis-replica:'
  done
  MODE="$count" k6 run deploy/defense/edge/k6/compare.js
done
```

Если набор ответов ещё не совпадает с числом готовых реплик, повторите выборку и замер после стабилизации. Снимайте CPU и память каждого контейнера через kubelet stats либо `kubectl top pod --containers` при установленном metrics-server. В конце проверьте возврат двух подов. При прерывании верните `--replicas=2` вручную.

## Правила WAF

Прокси `waf.py` стоит перед Caddy на единственном входе Defense. Модуль caddy-waf не собирался. В квоту входят статика и SSE.

1. Квота: 10 запросов за 60 секунд с прямого TCP-адреса, одно окно на все пути порта 19464. 11-й — 429.
2. Метод: на `/api/v1/today` разрешены GET и HEAD. POST останавливается до upstream.
3. Размер: JSON-команда на `/api/v1` и `/mcp` с `Content-Length` больше 1048576 отклоняется до upstream. Для POST, PATCH и PUT требуем длину. `Transfer-Encoding: chunked` получает 411.

Заголовки `X-Actor`, `X-Role`, `X-User-Id` снимаются. Адрес берётся с сокета, не из `X-Forwarded-For`.

ACL WAF пропускает loopback и частные сети с приоритетом запрета. Файлы правил лежат в `policy/`. Caddy принимает запросы от WAF по 10.214.61.4 и с loopback для healthcheck. Внешний доступ к 9443 закрыт, для k6 по mTLS разрешён только GET hello.

## Границы

- `sh deploy/defense/edge/check.sh` из корня репозитория проверяет синтаксис сценариев, самопроверки правил WAF и DNS-пакета и `docker compose config`. Контейнеры эта команда не запускает.
- Локальные результаты 11 запросов и k6 с двумя контейнерами приведены в [журнале](../../../docs/progress.md). Локальный прогон с двумя подами в kind описан в [отчёте М5](../../../docs/audit/m5.md). Вариант на отдельных ВМ не проверяли.
- Образы `haproxy:2.8-alpine` и `python:3.12-alpine` без digest: digest в этой сессии не запрашивался.
- Отзыв сертификата входа Daily этим каталогом не выполняется.
- Порт 8404 на хосте — статистика прокси БД, не API HAProxy. Метрики HAProxy читает контейнер `edge` в сети `edge_core`: `http://haproxy:8404/metrics`.
