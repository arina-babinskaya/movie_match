.DEFAULT_GOAL := help

COMPOSE ?= docker compose
DEV = $(COMPOSE) -f docker-compose.yml -f docker-compose.override.yml
BACKEND_TEST_IMAGE ?= moviematch-backend-test

.PHONY: start stop restart build down logs status migrate import test test-data help

start:
	$(DEV) up -d --wait --renew-anon-volumes

stop:
	$(DEV) stop

restart: stop
	$(MAKE) start

build:
	$(DEV) build

down:
	$(DEV) down

logs:
	$(DEV) logs -f $(SERVICE)

status:
	$(DEV) ps -a

migrate:
	$(DEV) up -d --wait db
	$(DEV) run --rm --no-deps api alembic upgrade head

import: migrate
	$(DEV) run --rm --no-deps api python -m app.db.seed

test: build
	$(DEV) up -d --wait db
	@set -eu; \
		test_db=moviematch_$$$$_test; \
		$(DEV) exec -T db sh -ec 'createdb -U "$$POSTGRES_USER" "$$1"' sh "$$test_db"; \
		cleanup() { $(DEV) exec -T db sh -ec 'dropdb -U "$$POSTGRES_USER" --if-exists "$$1"' sh "$$test_db"; }; \
		trap cleanup EXIT; \
		$(DEV) run --rm --no-deps -v "$(CURDIR)/frontend:/app/frontend:ro" api sh -ec 'export TEST_DATABASE_URL="$${DATABASE_URL%/*}/$$1"; python -m pytest --ignore=tests/test_preprocess_movies.py && python -m scripts.generate_types --check' sh "$$test_db"
	$(DEV) run --rm --no-deps frontend npm run build -- --outDir /tmp/moviematch-dist --emptyOutDir
	$(MAKE) test-data

test-data:
	docker build --target test -t $(BACKEND_TEST_IMAGE) -f backend/Dockerfile .
	docker run --rm --network none $(BACKEND_TEST_IMAGE) python -m pytest tests/test_preprocess_movies.py

help:
	@printf '%s\n' \
		'make start             Запустить приложение в режиме разработки' \
		'make stop              Остановить контейнеры' \
		'make restart           Остановить и запустить контейнеры' \
		'make build             Пересобрать образы разработки' \
		'make down              Удалить контейнеры и сеть, сохранив данные PostgreSQL' \
		'make logs [SERVICE=api] Следить за журналом всех сервисов или выбранного сервиса' \
		'make status            Показать состояние контейнеров' \
		'make migrate           Применить миграции PostgreSQL' \
		'make import            Применить миграции и импортировать выбранный каталог' \
		'make test-data         Прогнать только тесты предобработки' \
		'make test              Прогнать тесты с временной БД и собрать frontend' \
		'make help              Показать эту справку'
