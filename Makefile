.DEFAULT_GOAL := help

COMPOSE ?= docker compose
PYTHON ?= python3
IMAGE_LIMIT ?= 30
DEV = $(COMPOSE) -f docker-compose.yml -f docker-compose.override.yml

.PHONY: start stop restart build down logs status test prepare-data import-data cache-images help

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

test: start
	@set -eu; \
		test_db=moviematch_$$$$_test; \
		$(DEV) exec -T db sh -ec 'createdb -U "$$POSTGRES_USER" "$$1"' sh "$$test_db"; \
		cleanup() { $(DEV) exec -T db sh -ec 'dropdb -U "$$POSTGRES_USER" --if-exists "$$1"' sh "$$test_db"; }; \
		trap cleanup EXIT; \
		$(DEV) exec -T api sh -ec 'export TEST_DATABASE_URL="$${DATABASE_URL%/*}/$$1"; python -m pytest && python -m scripts.generate_types --check' sh "$$test_db"
	$(DEV) exec -T frontend npm run build -- --outDir /tmp/moviematch-dist --emptyOutDir

prepare-data:
	cd backend && $(PYTHON) -m app.catalog.prepare --input ../data/moviemovie-dataset.csv --output ../data/processed/catalog.jsonl

import-data:
	$(DEV) up -d --wait db
	$(DEV) run --rm --no-deps api sh -ec 'alembic upgrade head && python -m app.catalog.import_db /app/catalogue/processed/catalog.jsonl'

cache-images:
	cd backend && $(PYTHON) -m app.catalog.cache_images ../data/processed/catalog.jsonl --directory ../data/images --limit $(IMAGE_LIMIT)

help:
	@printf '%s\n' \
		'make start             Запустить приложение в режиме разработки' \
		'make stop              Остановить контейнеры' \
		'make restart           Остановить и запустить контейнеры' \
		'make build             Пересобрать образы разработки' \
		'make down              Удалить контейнеры и сеть, сохранив данные PostgreSQL' \
		'make logs [SERVICE=api] Следить за журналом всех сервисов или выбранного сервиса' \
		'make status            Показать состояние контейнеров' \
		'make test              Прогнать тесты с временной БД и собрать frontend' \
		'make prepare-data      Подготовить локальный CSV к импорту' \
		'make import-data       Загрузить подготовленный каталог в PostgreSQL' \
		'make cache-images      Предзагрузить ограниченное число изображений TMDB' \
		'make help              Показать эту справку'
