.DEFAULT_GOAL := help

COMPOSE ?= docker compose
PYTHON ?= python3
IMAGE_LIMIT ?= 30

.PHONY: start stop logs migrate import prepare-data cache-images semantic-index help

start:
	$(COMPOSE) up -d --build --wait

stop:
	$(COMPOSE) stop

logs:
	$(COMPOSE) logs -f $(SERVICE)

migrate:
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --rm --no-deps api alembic upgrade head

import: migrate
	$(COMPOSE) run --rm --no-deps api python -m app.db.seed

prepare-data:
	cd backend && $(PYTHON) -m scripts.preprocess_movies $(if $(CSV_SOURCE),--input "$(CSV_SOURCE)") $(PREPARE_ARGS)

cache-images:
	cd backend && $(PYTHON) -m app.catalog.cache_images --directory ../data/images --limit $(IMAGE_LIMIT)

semantic-index:
	cd backend && $(PYTHON) -m scripts.build_semantic_index $(SEMANTIC_ARGS)

help:
	@printf '%s\n' \
		'make start             Запустить E5, PostgreSQL и встроенный frontend' \
		'make stop              Остановить контейнеры' \
		'make logs [SERVICE=api] Следить за журналом всех сервисов или выбранного сервиса' \
		'make migrate           Применить миграции PostgreSQL' \
		'make import            Применить миграции и импортировать выбранный каталог' \
		'make prepare-data      Подготовить канонический каталог Parquet' \
		'make cache-images      Предзагрузить ограниченное число изображений TMDB' \
		'make semantic-index    Построить индекс E5, параметры через SEMANTIC_ARGS' \
		'make help              Показать эту справку'
