# Axis Vector · Контракт локального стенда

Из каталога deploy запустить `./prepare.sh`. Переменная AXIS_PROFILE принимает local, daily или defense. Одна сборка использует одинаковые имена Compose и сертификаты тестового стенда. Смена переменной проверяет поведение образа, полное размещение Defense описано отдельно в [эксплуатации](../docs/03-operations.md).

| Сервис Compose | Вход | Разрешённый клиент |
|---|---|---|
| edge | localhost HTTPS 443 | локальный клиент |
| web | HTTPS 8443 | edge |
| mcp | HTTPS 8444 | edge |
| core | HTTPS 8445 | edge |
| core | mTLS 8446 | mcp |
| postgres | TLS 5432, база axis, роль axis_core | core и разовая миграция |
| redis | TLS 6379, пользователь default | core |
| rabbitmq | AMQPS 5671, vhost axis, пользователи axis_core и axis_worker | core, worker |

Каждый сервис получает только свой каталог `.local/<service>` в `/run/axis` для чтения. Файлы `ca.crt`, `tls.crt`, `tls.key`. Worker получает только CA и пароль. Вход 8446 доверяет только отдельному `client-ca.crt`, выдавшему `client.crt` и `client.key` для MCP. Для обычных соединений проверять цепочку и DNS-имя сервера. Вне контейнеров доверять `.local/ca.crt` только в рамках тестового запуска.

Пароли лежат в отдельных файлах с завершающим переводом строки. Core читает `postgres.password`, `redis.password`, `rabbitmq.password`. Worker читает собственный `rabbitmq.password`. PostgreSQL получает `postgres.password` и отдельный `admin.password`. Redis получает `redis.password`. RabbitMQ получает `core.password` и `worker.password`.

Образы собираются из services/<service>. Для Web используем Node 22 и статическую сборку, для остальных сервисов Python 3.12. Зависимости фиксируются в каждом сервисе. Проверки процессов выполняются внутри контейнеров. На Core HTTPS 8445 доступны `/live` и `/ready` только для внутренних проверок. В локальном и учебном режимах `GET /api/v1/demo/hello` возвращает hello-world. Для миграции используется `docker compose run --rm --no-deps core alembic upgrade head` после запуска зависимостей.

Для POST /mcp задавайте AXIS_ORIGIN таким же, как у Core. В Daily адаптер идёт к core:8446 с проверкой имени core. В Defense AXIS_MCP_BALANCED=1 направляет его к haproxy:8446 с проверкой имени edge на сертификате входа балансировщика. Клиентский сертификат обязателен на каждом участке. Ни один внутренний RPC не публикуется через Caddy.
