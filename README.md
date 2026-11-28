# MovieMatch

MovieMatch — локальное веб-приложение для подбора фильмов по описанию сюжета, жанра или настроения. В прототипе поиск сравнивает слова запроса с демонстрационным каталогом. Данные приложения хранятся в локальной PostgreSQL.

## Первый запуск

Понадобятся Docker с Compose v2 и `make`. В Windows можно использовать терминал WSL2 с интеграцией Docker Desktop. Первый запуск загружает образы и зависимости. Если `make` недоступен, из корня проекта выполните `docker compose up -d --wait --renew-anon-volumes`.

```sh
make start
```

Откройте [интерфейс](http://localhost:5173), [Swagger](http://localhost:8000/docs) или [проверку состояния](http://localhost:8000/health). Попробуйте запрос **космос**. Разделы «Поиск», «Избранное» и «История» доступны из верхней панели. При переходе между ними текущая выдача сохраняется. При необходимости скопируйте `.env.example` в `.env` и задайте локальные параметры до первого запуска. Compose применяет миграции и добавляет демокаталог автоматически.

## Ежедневная работа

| Команда | Действие |
|---|---|
| `make start` | Запустить режим разработки и дождаться готовности сервисов |
| `make stop` | Остановить контейнеры |
| `make restart` | Остановить и снова запустить приложение |
| `make build` | Пересобрать образы после изменения зависимостей или Dockerfile. Затем выполнить `make start` |
| `make down` | Удалить контейнеры и сеть, сохранив данные PostgreSQL |
| `make logs` | Следить за логами. Для одного сервиса — `make logs SERVICE=api` |
| `make status` | Показать состояние контейнеров |
| `make test` | Запустить pytest на временной PostgreSQL-базе, проверить TypeScript-контракты и собрать frontend |
| `make help` | Показать справку |

Правки в `frontend/src` видны через Vite HMR, правки Python в `backend/app` перезапускают worker Uvicorn. Исходники подключены с диска, поэтому пересборка образов для этих правок не нужна. Новая миграция применяется при `make restart`. Данные остаются в именованном томе `postgres_data` после `stop`, `restart` и `down`. Команда `docker compose down -v` удаляет базу.

После первого запуска `make start` и `make test` работают без сети, пока образы сохранены локально и зависимости не изменились. Демо уже включено в проект. Для будущих NLP-адаптеров заранее подготовьте локальные модели и индекс. Стабильная локальная сборка с готовым frontend описана отдельно. [Локальные режимы запуска](docs/deployment.md)

## Запуск без контейнеров

Используйте Python 3.13, Node.js 20.19+ или 22, npm и локальную PostgreSQL 17. Создайте базу и задайте `DATABASE_URL` в окружении или в `backend/.env`. Из корня проекта:

```sh
python3 -m venv .venv
cd backend
../.venv/bin/python -m pip install -r requirements-dev.txt
../.venv/bin/python -m alembic upgrade head
../.venv/bin/python -m app.db.seed
../.venv/bin/python -m uvicorn app.main:app --reload
```

Из второго терминала:

```sh
cd frontend
npm ci
npm run dev
```

Для отдельных проверок из `backend` доступны `python -m pytest`, `python -m scripts.generate_types` и `python -m scripts.export_catalog`. Для интеграционных тестов задайте `TEST_DATABASE_URL` с отдельной БД, имя которой заканчивается на `_test`: тесты применяют и откатывают миграции в этой базе.

## Стек и структура

```text
backend/
  app/
    contracts.py         Pydantic-модели API и NLP
    api/                 HTTP, cookie, лимиты
    services.py          поиск и согласование каталога
    db/                  SQLAlchemy, репозитории, загрузка демоданных
    data/                каталог Movie JSON
    search/              интерфейс и демоадаптер
    nlp/                 пакет для реализаций участника 1
  alembic/               миграции PostgreSQL
  scripts/               экспорт каталога и генерация TypeScript
  tests/                 pytest и интеграция с PostgreSQL
frontend/
  src/                   React, TypeScript, Vite, Tailwind CSS, Lucide
docs/                    архитектура, контракты и эксплуатация
```

Участник 1 готовит датасет, индекс, поисковые алгоритмы и оценку качества. Участник 2 ведёт backend, БД, API, интерфейс и локальный запуск. Общие контракты обсуждаются совместно. ML-зависимости вынесены в `backend/requirements-ml.txt`.

- [Архитектура](docs/architecture.md)
- [Контракты и API](docs/contracts.md)
- [База данных](docs/database.md)
- [Дизайн-система](docs/design-system.md)
- [Локальные режимы запуска](docs/deployment.md)
- [План разработки](docs/development-plan.md)
- [Как подключить NLP-модуль](docs/nlp-quickstart.md)
