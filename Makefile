.DEFAULT_GOAL := help

COMPOSE ?= docker compose
PYTHON ?= python3
CSV_SOURCE ?= ../data/moviemovie-dataset.csv.csv
IMAGE_LIMIT ?= 30

.PHONY: start dev stop restart build down logs status migrate import prepare-data cache-images test test-data semantic-index semantic-evaluate semantic-test help

start:
	$(COMPOSE) up -d --wait

dev:
	$(COMPOSE) --profile dev up -d --wait

stop:
	$(COMPOSE) --profile dev stop

restart: stop
	$(MAKE) start

build:
	$(COMPOSE) build

down:
	$(COMPOSE) --profile dev down

logs:
	$(COMPOSE) --profile dev logs -f $(SERVICE)

status:
	$(COMPOSE) --profile dev ps -a

migrate:
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --rm --no-deps api alembic upgrade head

import: migrate
	$(COMPOSE) run --rm --no-deps api python -m app.db.seed

prepare-data:
	cd backend && $(PYTHON) -m scripts.preprocess_movies --input "$(CSV_SOURCE)" $(PREPARE_ARGS)

cache-images:
	cd backend && $(PYTHON) -m app.catalog.cache_images --directory ../data/images --limit $(IMAGE_LIMIT)

test:
	$(COMPOSE) up -d --wait db
	$(COMPOSE) --profile test build backend-tests
	@set -eu; \
		test_db=moviematch_$$$$_test; \
		$(COMPOSE) exec -T db sh -ec 'createdb -U "$$POSTGRES_USER" "$$1"' sh "$$test_db"; \
		cleanup() { $(COMPOSE) exec -T db sh -ec 'dropdb -U "$$POSTGRES_USER" --if-exists "$$1"' sh "$$test_db"; }; \
		trap cleanup EXIT; \
		$(COMPOSE) --profile test run --rm --no-deps -T backend-tests sh -ec 'export TEST_DATABASE_URL="$${DATABASE_URL%/*}/$$1"; python -m pytest --ignore=tests/test_transformer.py --ignore=tests/test_semantic_index.py && python -m scripts.generate_types --check' sh "$$test_db"
	docker build --target web -f backend/Dockerfile .

test-data:
	$(COMPOSE) --profile test build backend-tests
	$(COMPOSE) --profile test run --rm --no-deps -T backend-tests python -m pytest tests/test_preprocess_movies.py

semantic-index:
	cd backend && $(PYTHON) -m scripts.build_semantic_index $(SEMANTIC_ARGS)

semantic-evaluate:
	cd backend && $(PYTHON) -m scripts.evaluate_semantic_search $(SEMANTIC_ARGS)

semantic-test:
	cd backend && $(PYTHON) -m pytest tests/test_transformer.py tests/test_semantic_index.py tests/test_semantic_search.py

help:
	@printf '%s\n' \
		'make start             Запустить E5, PostgreSQL и встроенный frontend' \
		'make dev               Запустить Vite вместе с приложением' \
		'make stop              Остановить контейнеры' \
		'make restart           Остановить и запустить контейнеры' \
		'make build             Пересобрать основной образ приложения' \
		'make down              Удалить контейнеры и сеть, сохранив данные PostgreSQL' \
		'make logs [SERVICE=api] Следить за журналом всех сервисов или выбранного сервиса' \
		'make status            Показать состояние контейнеров' \
		'make migrate           Применить миграции PostgreSQL' \
		'make import            Применить миграции и импортировать выбранный каталог' \
		'make prepare-data      Подготовить канонический каталог Parquet' \
		'make cache-images      Предзагрузить ограниченное число изображений TMDB' \
		'make test-data         Прогнать только тесты предобработки' \
		'make test              Прогнать тесты с временной БД и собрать frontend' \
		'make semantic-index    Построить индекс E5, параметры через SEMANTIC_ARGS' \
		'make semantic-evaluate Сравнить E5 и поиск по словам' \
		'make semantic-test     Прогнать тесты E5 и индекса' \
		'make help              Показать эту справку'
