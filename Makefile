PYTHON ?= python3
RUFF = .venv/bin/ruff
SOURCES = services deploy tests
WEB = npm --prefix services/web
COMPOSE = cd deploy && docker compose

.PHONY: help setup lint format test check integration rehearse up down build logs migrate

help: ## Показать команды
	@awk -F ': ## ' '/^[a-z]+: ## / {printf "  make %-14s %s\n", $$1, $$2}' $(firstword $(MAKEFILE_LIST))

setup: ## Установить инструменты разработки и зависимости Web
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install -r requirements-dev.txt
	$(WEB) ci --no-fund --no-audit

lint: ## Проверить стиль и ошибки Python и Web
	$(RUFF) check $(SOURCES)
	$(RUFF) format --check $(SOURCES)
	$(WEB) run lint
	$(WEB) run format:check

format: ## Отформатировать Python и Web
	$(RUFF) format $(SOURCES)
	$(WEB) run format

build: ## Собрать четыре образа приложения
	$(COMPOSE) build

test: ## Собрать образы и выполнить модульные тесты
test:
	$(COMPOSE) -p axis-unit build
	$(PYTHON) -m unittest discover -s tests
	docker run --rm --network none -v "$$PWD/services/mcp/tests:/tests:ro" axis-unit-mcp python -m unittest discover -s /tests
	docker run --rm --network none -v "$$PWD/services/core/tests:/tests:ro" axis-unit-core python -m unittest discover -s /tests
	docker run --rm --network none -v "$$PWD/services/worker/tests:/tests:ro" axis-unit-worker python -m unittest discover -s /tests

check: ## Проверить код, выполнить тесты и собрать Web
check: lint test
	$(WEB) run build

integration: ## Проверить запущенный локальный стенд
	$(PYTHON) tests/smoke.py

rehearse: ## Полная репетиция на временных томах, нужен свободный порт 443
	cd deploy && $(PYTHON) -u ../tests/rehearse.py

up: ## Подготовить и запустить локальный стенд с проверкой
	./deploy/start.sh

down: ## Остановить локальный стенд с сохранением томов
	$(COMPOSE) down

logs: ## Следить за журналами локального стенда
	$(COMPOSE) logs --tail=100 -f

migrate: ## Применить миграции к запущенной локальной БД
	$(COMPOSE) run --rm --no-deps core alembic upgrade head
