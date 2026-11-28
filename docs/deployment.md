# Локальные режимы запуска

MovieMatch работает на одном компьютере. React, FastAPI, PostgreSQL и поисковый адаптер используют локальные ресурсы. Образы Docker, зависимости и веса выбранной модели скачиваются на этапе подготовки.

## Разработка

`make start` объединяет `docker-compose.yml` и `docker-compose.override.yml`. API и Vite доступны через loopback на портах 8000 и 5173. PostgreSQL доступна внутри сети Compose. Миграции и первичный импорт выполняются отдельными командами после запуска PostgreSQL. Vite проксирует `/api` на backend, поэтому браузер отправляет запросы на тот же origin, с которого загрузил страницу. [Первый запуск](../README.md#первый-запуск)

Vite следит за исходниками с polling в контейнере, включая Docker Desktop. Uvicorn использует watchfiles с polling для Python-файлов в `backend/app`. Когда меняются зависимости, выполните `make build`, затем `make start`. Зависимости frontend помещаются в отдельный анонимный том, который Compose обновляет при пересоздании контейнера. PostgreSQL использует именованный том `postgres_data`. У тома отдельного checkout обычно будет другое имя, потому что Compose добавляет префикс проекта.

## Готовая локальная сборка

Чтобы проверить режим production, укажите только базовую конфигурацию. Она использует собранные файлы React и обычный Uvicorn. Node, Vite dev server, watchfiles, pytest и монтирование исходников отсутствуют в запущенном окружении. Оба режима используют одну PostgreSQL. Перед переключением остановите текущий режим.

```sh
docker compose stop api frontend
docker compose -f docker-compose.yml build api
docker compose -f docker-compose.yml up -d --wait db
docker compose -f docker-compose.yml run --rm --no-deps api alembic upgrade head
# Первичный импорт для новой БД
docker compose -f docker-compose.yml run --rm --no-deps api python -m app.db.seed --catalog full
docker compose -f docker-compose.yml up -d --wait
# Интерфейс и API доступны на http://localhost:8000
docker compose -f docker-compose.yml down
```

В этом режиме обращайтесь по `http://localhost:8000`: cookie с флагом `Secure` опирается на исключение современных браузеров для localhost. Образы разработки и готовой сборки используют одну схему БД. Первая сборка для каждого режима может потребовать сеть. Для повторного запуска уже собранного образа используйте `up -d --wait` без `--build`.

## Настройки и работа без сети

| Переменная | Назначение |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Учетные данные и имя локальной БД. Укажите URL-безопасные значения перед первичной инициализацией тома |
| `SEARCH_ENGINE` | `mock` по умолчанию или путь к установленной фабрике в формате `package.module:factory` |
| `CATALOG_MODE` | `full` по умолчанию (`tmdb:*`) или `demo` (`demo:*`) |
| `SEARCH_RATE_LIMIT` | Лимит поиска на клиентский адрес. По умолчанию 30 запросов в минуту |
| `DATABASE_URL` | Подключение при запуске backend напрямую. В Compose собирается из `POSTGRES_*` |
| `FRONTEND_ORIGINS` | При прямом запуске и отдельных origins можно задать точный список через запятую. При Vite proxy не требуется |
| `IMAGE_CACHE_DIR` | Путь к каталогу скачанных изображений. Compose использует `/app/data/images` |

Compose монтирует `data/processed` и `data/images` только для чтения. Основному импортеру нужны два JSON-файла. Обычный запуск строит снимок из PostgreSQL. На Windows остановите API перед повторной предобработкой, если Docker удерживает каталог. После загрузки следующей версии каталога запустите API снова. Docker target `test` содержит инструменты предобработки для `make test-data`. Тесты PyTorch выполняются отдельно в локальном ML-окружении. [Команды NLP](nlp-quickstart.md#запуск-в-powershell)

Для полностью локальной работы NLP-адаптер должен загружать модель и индекс с диска. Для библиотек Hugging Face используйте локальные пути и настройки офлайн-режима, например `HF_HUB_OFFLINE=1` и `local_files_only=True` там, где это поддерживается. Участники заранее скачивают одинаковые версии моделей и зависимостей. Если адаптер запускается в Docker, его зависимости добавляются в образ, а каталог артефактов подключается в контейнер. Основные шрифты входят в frontend-сборку. В офлайн-каталоге отсутствующим постерам соответствует стандартная заглушка.
