.DEFAULT_GOAL := help

COMPOSE ?= docker compose
PYTHON ?= python3
IMAGE_LIMIT ?= 30

.PHONY: build start stop restart logs migrate import prepare-data cache-images semantic-index help

build:
	$(COMPOSE) build api

start:
	$(COMPOSE) up -d --no-build --wait

stop:
	$(COMPOSE) stop

restart: stop
	@$(MAKE) --no-print-directory start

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
	@echo make build              Собрать Docker-образ с backend и frontend
	@echo make start              Запустить собранный образ и дождаться готовности PostgreSQL и FastAPI
	@echo make stop               Остановить приложение и сохранить данные
	@echo make restart            Остановить и снова запустить приложение с ожиданием готовности
	@echo make logs [SERVICE=api] Следить за журналом всех сервисов или выбранного сервиса
	@echo make migrate            Применить миграции PostgreSQL
	@echo make import             Применить миграции и импортировать выбранный каталог
	@echo make prepare-data       Подготовить канонический каталог Parquet
	@echo make cache-images       Предзагрузить ограниченное число изображений TMDB
	@echo make semantic-index     Построить индекс E5, параметры через SEMANTIC_ARGS
	@echo make help               Показать эту справку
