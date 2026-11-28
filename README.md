# MovieMatch

MovieMatch — локальное веб-приложение для подбора фильмов. Текущий `MockSearchEngine` ищет совпадения слов в названиях, описаниях и жанрах реальных фильмов. Каталог, избранное и история хранятся в локальной PostgreSQL.

## Первый запуск

Понадобится Docker с Compose v2. Для первого импорта нужны `data/processed/movies_catalog.json` и `data/processed/genres.json`. Если готового каталога ещё нет, соберите его из локального CSV. [Предобработка каталога](docs/data-preprocessing.md)

Из корня проекта в PowerShell выполните команды по порядку.

```powershell
docker compose build
docker compose up -d --wait db
docker compose run --rm --no-deps api alembic upgrade head
docker compose run --rm --no-deps api python -m app.db.seed --catalog full
docker compose up -d --wait --renew-anon-volumes
```

Попробуйте запрос **Interstellar** или **space travel**. По умолчанию поисковый снимок включает записи с `external_id` вида `tmdb:<id>`. Если у результатов есть общий жанр, интерфейс включает его тему. [Интерфейс](http://localhost:5173) · [Swagger](http://localhost:8000/docs)

При последующих запусках достаточно `docker compose up -d --wait`. После обновления каталога повторите импорт и выполните `docker compose restart api`. Команда `docker compose logs --tail=80 api` покажет число фильмов и время построения снимка и индекса. При появлении новой миграции выполните `alembic upgrade head` отдельной командой перед запуском обновлённого backend.

## Деморежим

Установите `$env:CATALOG_MODE = 'demo'` в PowerShell. После применения миграций выполните `docker compose run --rm --no-deps api python -m app.db.seed --catalog demo`, затем `docker compose up -d --wait`. Снимок будет содержать шесть демофильмов. Для возврата установите `$env:CATALOG_MODE = 'full'` и повторите `docker compose up -d --wait`. Избранное и история используют общую базу обоих режимов.

## Ежедневная работа

| Команда | Действие |
|---|---|
| `make start` | Запустить режим разработки |
| `make stop`, `make restart`, `make down` | Остановить, перезапустить или удалить контейнеры без удаления тома PostgreSQL |
| `make build` | Пересобрать образы разработки |
| `make migrate`, `make import` | Применить миграции или применить миграции и загрузить выбранный каталог |
| `make prepare-data`, `make import-data` | Подготовить и импортировать отдельную поставку JSONL |
| `make cache-images` | Предзагрузить ограниченное число изображений из поставки JSONL |
| `make logs`, `make status` | Просмотреть журналы и состояние сервисов |
| `make test` | Выполнить тесты на отдельной PostgreSQL, проверить TypeScript-контракты и собрать frontend |
| `make test-data` | Выполнить только тесты предобработки |

Vite и Uvicorn отслеживают изменения исходников в режиме разработки. Для готового frontend есть отдельный режим запуска. [Локальные режимы запуска](docs/deployment.md)

## Запуск без контейнеров

Используйте Python 3.13, Node.js 20.19+ или 22, npm и локальную PostgreSQL 17. Создайте базу, задайте `DATABASE_URL` в окружении или в `backend/.env` и выполните команды из корня проекта.

```sh
python3 -m venv .venv
cd backend
../.venv/bin/python -m pip install -r requirements-dev.txt
../.venv/bin/python -m alembic upgrade head
../.venv/bin/python -m app.db.seed --catalog full
../.venv/bin/python -m uvicorn app.main:app --reload
```

Из второго терминала выполните `npm ci` и `npm run dev` внутри `frontend`. Для тестов API и предобработки установите `requirements-dev.txt` и `requirements-data.txt`. Для тестов датасета NLP и эмбеддингов добавьте `requirements-ml.txt`, затем выполните `python -m pytest` из `backend`. Для интеграционных тестов задайте `TEST_DATABASE_URL` с отдельной БД, имя которой заканчивается на `_test`. Команда `python -m scripts.generate_types --check` сверяет TypeScript-контракты. `python -m scripts.export_catalog` экспортирует снимок выбранного каталога.

## Стек и структура

```text
backend/
  app/
    contracts.py         Pydantic-модели API и NLP
    api/                 HTTP, cookie, лимиты
    services.py          поиск и согласование каталога
    db/                  SQLAlchemy, репозитории и импорт каталога
    catalog/             Импорт JSONL и кеш изображений
    themes/              Выбор темы по жанрам результатов
    data/                демофикстуры Movie JSON
    search/              интерфейс и поиск по совпадению слов
    nlp/                 пакет для реализаций участника 1
  alembic/               миграции PostgreSQL
  scripts/               предобработка, экспорт снимка и генерация TypeScript
  tests/                 pytest и интеграция с PostgreSQL
frontend/
  src/                   React, TypeScript, Vite, Tailwind CSS, Lucide
docs/                    архитектура, контракты и эксплуатация
```

Участник 1 готовит датасет, индекс, поисковые алгоритмы и оценку качества. Участник 2 ведёт backend, БД, API, интерфейс и локальный запуск. Общие контракты обсуждаются совместно. Токенизация и Skip-gram используют `backend/requirements-ml.txt`. Пакеты для будущих сравнений поиска вынесены в `backend/requirements-search-baselines.txt`.

- [Архитектура](docs/architecture.md)
- [Контракты и API](docs/contracts.md)
- [База данных](docs/database.md)
- [Дизайн-система](docs/design-system.md)
- [Локальные режимы запуска](docs/deployment.md)
- [План разработки](docs/development-plan.md)
- [Как подключить NLP-модуль](docs/nlp-quickstart.md)
- [Предобработка каталога TMDB и IMDb](docs/data-preprocessing.md)
- [Дополнительный импорт и кеш изображений](docs/dataset.md)
- [Жанровые темы](docs/themes.md)
