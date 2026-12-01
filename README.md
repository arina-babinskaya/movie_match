# MovieMatch

MovieMatch подбирает фильмы по названиям и англоязычным описаниям. Стек включает React и TypeScript, FastAPI, PostgreSQL и предобученную модель `intfloat/multilingual-e5-small`. Фильмы в каталоге могут быть на любом языке.

## Запуск

Установите Docker с Compose v2. Для первого запуска полного каталога нужны `data/processed/movies_cleaned.parquet`, три файла индекса в `data/nlp/e5` и кеш модели в `data/huggingface`. Из корня проекта выполните:

```powershell
docker compose up -d --build --wait
```

Compose применит миграции и заполнит пустой каталог. Эта же команда обновляет сборку при последующих запусках. Приложение и Swagger доступны на [localhost:8000](http://localhost:8000) и [localhost:8000/docs](http://localhost:8000/docs). Попробуйте `Interstellar` или `A man stranded on Mars tries to survive alone`.

Для запуска с шестью встроенными фильмами задайте `$env:CATALOG_MODE = 'demo'` перед командой Compose. При разработке frontend можно отдельно запустить `npm ci` и `npm run dev` из `frontend`. Vite проксирует API на работающий FastAPI.

## Подготовка и импорт каталога

Используйте виртуальное окружение Python 3.13. Для предобработки установите `backend/requirements.txt` и `backend/requirements-data.txt`. Путь в примере соответствует локальному исходному CSV. Перед импортом изменённого каталога подготовьте согласованный индекс.

```powershell
Push-Location backend
python -m scripts.preprocess_movies --input ../data/moviemovie-dataset.csv.csv
Pop-Location
docker compose up -d --wait db
docker compose build api
docker compose run --rm --no-deps api alembic upgrade head
docker compose run --rm --no-deps api python -m app.db.seed --catalog full
```

Для обновления каталога с прежними UUID экспортируйте его через `python -m scripts.export_catalog` с настроенным `DATABASE_URL` и передайте файл в `--existing-catalog` при предобработке.

## Индекс E5

Установите `backend/requirements.txt` и `backend/requirements-ml.txt` в виртуальном окружении. Для CUDA используйте совместимую установленную сборку PyTorch.

```powershell
$env:HF_HOME = Join-Path (Get-Location) 'data/huggingface'
Push-Location backend
python -m scripts.build_semantic_index --device cuda --batch-size 128
python -m scripts.build_semantic_index --check
Pop-Location
```

На CPU используйте `--device cpu`. Добавляйте `--download-model` только при отсутствии модели в кеше, а `--force` при намеренной замене индекса актуальной версией. После импорта или замены индекса загрузите каталог и индекс в FastAPI командой `docker compose up -d --force-recreate --wait api`.
