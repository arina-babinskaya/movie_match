# Локальный запуск MovieMatch

Основная конфигурация Compose запускает PostgreSQL и FastAPI с собранным React-интерфейсом на [localhost:8000](http://localhost:8000). FastAPI использует CPU и локальный индекс E5. Постоянная база хранится в томе `postgres_data`. Штатные `stop`, `restart` и `down` сохраняют этот том. [Первый запуск](../README.md#первый-запуск-с-новой-базой)

Профиль `dev` добавляет Vite на [localhost:5173](http://localhost:5173). Vite проксирует `/api` на backend, отслеживает изменение исходников с polling и использует отдельный том для `node_modules`. Для Python-изменений пересоберите API командой `docker compose up -d --build --wait api`. Для проверки production-cookie используйте адрес `http://localhost:8000`.

## Настройки

| Переменная | Назначение |
|---|---|
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | Данные локальной базы. Укажите URL-безопасные значения до первого создания тома |
| `CATALOG_MODE` | `full` для `tmdb:*` по умолчанию. Для демофикстур укажите `demo` |
| `SEARCH_ENGINE` | При пустом значении полный режим выбирает E5, а деморежим — поиск по словам. Поддерживаются явные `semantic`, `mock` и `package.module:factory` |
| `SEARCH_TOP_K` | Число ближайших кандидатов по умолчанию для адаптера E5, 25. Положительное целое число |
| `SEARCH_RATE_LIMIT` | Лимит поиска на клиентский адрес. По умолчанию 30 запросов в минуту |
| `E5_INDEX_PATH`, `E5_HF_CACHE` | Пути на хосте к индексу и кешу модели. По умолчанию `./data/nlp/e5` и `./data/huggingface` |
| `DATABASE_URL`, `FRONTEND_ORIGINS`, `IMAGE_CACHE_DIR` | Подключение, допустимые origins и кеш изображений для прямого запуска backend |

Compose подключает Parquet, индекс и кеши только для чтения и устанавливает `HF_HUB_OFFLINE=1`. Для офлайн-запуска заранее соберите образы и подготовьте модель. При отсутствующих постерах frontend отображает стандартную заглушку. [Управление индексом и кешем E5](nlp-quickstart.md)

## Тесты в PowerShell

В корне проекта поднимите PostgreSQL и создайте временную базу с уникальным именем. В примере используется сервис `backend-tests` из профиля `test`.

```powershell
docker compose up -d --wait db
docker compose --profile test build backend-tests
$testDb = "moviematch_$([guid]::NewGuid().ToString('N').Substring(0,8))_test"
docker compose exec -T db sh -ec 'createdb -U "$POSTGRES_USER" "$1"' sh $testDb
try {
    docker compose --profile test run --rm --no-deps -T backend-tests sh -ec 'export TEST_DATABASE_URL="${DATABASE_URL%/*}/$1"; python -m pytest --ignore=tests/test_transformer.py --ignore=tests/test_semantic_index.py && python -m scripts.generate_types --check' sh $testDb
    if ($LASTEXITCODE) { throw 'Проверки backend завершились с ошибкой' }
    docker build --target web -f backend/Dockerfile .
    if ($LASTEXITCODE) { throw 'Сборка frontend завершилась с ошибкой' }
} finally {
    docker compose exec -T db sh -ec 'dropdb -U "$POSTGRES_USER" --if-exists "$1"' sh $testDb
}
```

Для проверки с реальной моделью используйте `E5_REAL_SMOKE=1` и локальный кеш. [Тесты E5](nlp-quickstart.md#оценка-и-тесты)
