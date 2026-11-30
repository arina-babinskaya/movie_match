# MovieMatch

MovieMatch — локальное приложение для подбора фильмов по смыслу запроса на русском и английском. Полный каталог использует предобученную модель `intfloat/multilingual-e5-small` и готовый E5-индекс. PostgreSQL хранит фильмы, историю и избранное. React отображает выдачу, карточки и жанровые темы на английском. Названия и описания берутся из каталога.

## Запуск

Понадобится Docker с Compose v2. Из корня проекта в PowerShell выполните:

```powershell
docker compose up -d --wait
```

Откройте [MovieMatch](http://localhost:8000) или [Swagger](http://localhost:8000/docs). Для проверки поиска попробуйте `Interstellar` или `a story about space exploration`.

### Обновление существующей базы

Для существующего полного каталога пересоберите API и заполните подробности из актуального Parquet:

```powershell
docker compose build api
docker compose stop api
docker compose up -d --wait db
docker compose run --rm --no-deps api alembic upgrade head
docker compose run --rm --no-deps api python -m app.db.seed --catalog full --details-only
docker compose up -d --wait api
```

`alembic upgrade head` применит `0003`, если база ещё на `0002`. Movie Details использует существующий JSONB `movies.details`. Команда `--details-only` обновляет этот JSONB у уже импортированных фильмов и сохраняет UUID, связи и ревизию NLP. E5-индекс на той же ревизии подходит для обновления. Для новой базы нужен полный импорт по инструкции ниже. [Схема БД](docs/database.md) · [Подробности импорта](docs/data-preprocessing.md#импорт-в-postgresql)

Поиск ставит точные совпадения по названию первыми и сохраняет остальных уникальных кандидатов адаптера. Большую выдачу можно просматривать по страницам. Миграция `0003` добавляет ключи и индексы для точных совпадений. Если E5 недоступен, поиск по индексам PostgreSQL продолжает работать. Для E5 параметр `SEARCH_TOP_K` в `.env` задаёт число ближайших кандидатов, по умолчанию 25. E5 может вернуть меньше при строгих фильтрах. Правило отбора по релевантности для E5 требует согласования с автором NLP-модуля. [Порядок выдачи](docs/contracts.md#точное-название-и-размер-http-выдачи)

### Первый запуск с новой базой

Для полного режима нужны `data/processed/movies_cleaned.parquet`, `data/nlp/e5/` и локальный кеш модели `data/huggingface/`. Подготовьте их один раз, если в рабочей копии их ещё нет. [Предобработка каталога](docs/data-preprocessing.md) · [Модель и индекс E5](docs/nlp-quickstart.md)

```powershell
docker compose build api
docker compose up -d --wait db
docker compose run --rm --no-deps api alembic upgrade head
docker compose run --rm --no-deps api python -m app.db.seed --catalog full
docker compose up -d --wait
```

Для обновления каталога выполните повторный импорт и подготовьте индекс на той же ревизии. Перезапустите API после публикации нового индекса. [Обновление индекса](docs/nlp-quickstart.md#обновление-индекса)

### Деморежим

```powershell
$env:CATALOG_MODE = 'demo'
docker compose up -d --wait db
docker compose run --rm --no-deps api alembic upgrade head
docker compose run --rm --no-deps api python -m app.db.seed --catalog demo
docker compose up -d --wait
```

Деморежим использует шесть встроенных фильмов и поиск по словам. Для возврата выполните `Remove-Item Env:CATALOG_MODE` и `docker compose up -d --wait`. При явном `SEARCH_ENGINE` используется настроенный адаптер. История и избранное хранятся в общей базе.

## Разработка и тесты

| Команда | Действие |
|---|---|
| `docker compose --profile dev up -d --wait` | Запустить приложение и [Vite](http://localhost:5173) с обновлением браузера при правке frontend |
| `docker compose up -d --build --wait api` | Пересобрать API после изменения Python-кода |
| `docker compose logs --tail 80 api` | Посмотреть состояние загрузки каталога и модели E5 |
| `docker compose stop` | Остановить штатные сервисы с сохранением данных |
| `make migrate`, `make import` | Применить миграции или применить миграции и импортировать каталог |
| `make prepare-data`, `make cache-images` | Подготовить Parquet или заранее скачать изображения |
| `make test`, `make test-data`, `make semantic-test` | Проверить API, TypeScript и сборку, предобработку или E5 |

Команды PowerShell для тестов и параметры окружения описаны в разделе [локального запуска](docs/deployment.md). Команды для построения и оценки E5 приведены в [инструкции по NLP](docs/nlp-quickstart.md).

## Структура

- `backend/app` содержит HTTP API, контракты, импорт каталога, слой PostgreSQL, поиск и E5.
- `backend/alembic` содержит миграции, `backend/scripts` — предобработку, индексацию, оценку и диагностические команды.
- `frontend/src` содержит React-интерфейс, английские тексты в `locale.ts`, полную карточку `MovieDetails`, темы и сгенерированные типы API.
- `data` содержит локальный каталог, индекс и кеши.
- `docs` содержит [архитектуру](docs/architecture.md), [контракты](docs/contracts.md), [схему БД](docs/database.md), [дизайн-систему](docs/design-system.md), [темы](docs/themes.md) и [план разработки](docs/development-plan.md).
