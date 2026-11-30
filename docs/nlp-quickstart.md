# Семантический поиск и индекс E5

Полный каталог и поисковые поля E5 читаются из `movies_cleaned.parquet`. [Предобработка каталога TMDB и IMDb](data-preprocessing.md)

## Построение индекса

E5 кодирует запросы и фильмы собственным токенизатором и предобученными весами. `SentenceTransformer` применяет префиксы `query:` и `passage:` через обёртку проекта. Модель использует маску внимания, mean pooling и максимальную длину 512 токенов. Индекс хранит нормализованные векторы `float32` размерности 384. [Карточка закреплённой модели](https://huggingface.co/intfloat/multilingual-e5-small/tree/614241f622f53c4eeff9890bdc4f31cfecc418b3)

Из корня проекта активируйте окружение с PyTorch. Для Windows и установленного CUDA-окружения первый шаг можно пропустить. Свежая среда Python 3.14 с CUDA 13.0 использует эту установку.

```powershell
py -3.14 -m venv .venv
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -m pip install 'torch==2.14.1+cu130' --index-url https://download.pytorch.org/whl/cu130
& $py -m pip install -r .\backend\requirements-dev.txt -r .\backend\requirements-ml.txt
$env:HF_HOME = Join-Path (Get-Location) 'data\huggingface'
$env:OMP_NUM_THREADS = '4'
$env:OPENBLAS_NUM_THREADS = '2'
Push-Location .\backend
try {
    & $py -m scripts.build_semantic_index --device cuda --batch-size 128 --download-model
    & $py -m scripts.build_semantic_index --check
} finally { Pop-Location }
```

Первый запуск загружает веса `intfloat/multilingual-e5-small` ревизии `614241f622f53c4eeff9890bdc4f31cfecc418b3` в постоянный `HF_HOME`. После этого можно убрать `--download-model` и выставить `$env:HF_HUB_OFFLINE = '1'`. `--device auto` выбирает CUDA при наличии. При необходимости индекс можно построить с `--device cpu`.

```powershell
# Из backend. Smoke-тест отдельно от рабочего индекса.
& $py -m scripts.build_semantic_index --device cpu --limit-movies 128 --output-dir ..\data\nlp\e5-smoke
& $py -m scripts.build_semantic_index --check --limit-movies 128 --output-dir ..\data\nlp\e5-smoke

# После прерывания сохраните параметры исходного запуска.
& $py -m scripts.build_semantic_index --device cuda --batch-size 128 --resume

# После изменения Parquet обновите импорт и индекс.
& $py -m scripts.build_semantic_index --device cuda --batch-size 128 --force
```

Индекс читается из `data/nlp/e5`. В `movie_ids.json` порядок UUID соответствует строкам `movie_embeddings.npy`, а `index_manifest.json` хранит SHA‑256 файлов и ревизию каталога. Текст из Parquet включает название, сюжет, отличающееся оригинальное название, слоган, жанры, ключевые слова, режиссёров и первых пять актёров. При обрыве продолжение использует проверенный префикс из `.e5.build`. `--force` публикует замену только после проверки новой матрицы. Параметры `--input`, `--model-revision`, `--max-seq-length` и размер батча должны совпадать при возобновлении.

## Обновление индекса

Для существующего каталога проверьте его индекс через `python -m scripts.build_semantic_index --check` из `backend`. При изменении Parquet остановите API, импортируйте обновлённый Parquet, обновите индекс с `--force`, затем выполните `docker compose up -d --wait api`. Импорт и индекс используют один файл Parquet. При наличии строк с прежними UUID экспортируйте снимок базы и передайте его в `--existing-catalog` при предобработке, чтобы UUID нового Parquet совпали с PostgreSQL. [Импорт и идентичность](data-preprocessing.md#импорт-в-postgresql)

При штатном запуске `docker compose up -d --wait` FastAPI загружает индекс и модель с диска на CPU. При отсутствующем или несовместимом индексе API записывает причину в журнал и продолжает искать точные названия в PostgreSQL. После восстановления индекса или кеша перезапустите API для загрузки E5. Для нестандартных путей в Compose укажите `E5_INDEX_PATH` и `E5_HF_CACHE`, а при нативном запуске задайте `DATABASE_URL`, `HF_HOME`, `SEMANTIC_INDEX_DIR` и `HF_HUB_OFFLINE=1` перед `python -m uvicorn app.main:app` из `backend`.

### Оценка и тесты

```powershell
# Из backend, в том же окружении.
& $py -m scripts.evaluate_semantic_search --device cpu --output ..\data\evaluation\semantic_report.json
& $py -m pytest tests/test_transformer.py tests/test_semantic_index.py tests/test_semantic_search.py
$env:E5_REAL_SMOKE = '1'
& $py -m pytest tests/test_transformer.py
Remove-Item Env:E5_REAL_SMOKE
```

Оценка использует 32 независимо размеченных запроса и сверяет эталонные UUID с каталогом. Отчёт содержит HitRate, Recall, MRR, nDCG, среднюю задержку, P50, P95 и результаты каждого запроса. Время включает кодирование запроса и ранжирование после одного прогрева. HTTP и PostgreSQL в этот замер не входят. Разметка неполная. Для точных ограничений по жанру, году, языку и рейтингу используйте структурированные фильтры. Косинусная оценка показывает близость текстов. Её шкала отличается от вероятности.

## Будущая интеграция поискового адаптера

1. Добавляйте фабрики и алгоритмы в `backend/app/nlp/`. Импортируйте `Movie`, `SearchRequest`, `SearchFilters` и `SearchResult` из `app.contracts`; `CatalogSnapshot`, `SearchEngine`, `SearchUnavailable` и `matches_filters` из `app.search.engine`.
2. Установите основные и тестовые зависимости. Для PyTorch-реализаций установите `requirements-ml.txt`. Для автономной разработки PostgreSQL не требуется.
3. Используйте `app/data/movies.json` и валидируйте через `TypeAdapter(list[Movie]).validate_json(...)`. Согласуйте поля выбранного источника по [контракту](contracts.md). `python -m scripts.export_catalog` экспортирует точный снимок для текущего `CATALOG_MODE`. Поля изображений и тема результата доступны в HTTP-ответах, а данные снимка по-прежнему соответствуют `Movie`.
4. Напишите фабрику `build(catalog: CatalogSnapshot) -> SearchEngine`. Реализуйте `search(query, top_k=None, filters=None)`. Валидируйте прямые вызовы через `SearchRequest`. При `top_k=None` передавайте все результаты, отобранные вашим адаптером. Если клиент явно задал число, применяйте его после фильтрации. Сортируйте по `(-score, movie_id)`, следите за уникальностью UUID и нумеруйте позиции с 1.
5. Напишите тесты по образцу `tests/test_search.py` и прогоните `python -m pytest tests/test_search.py` из `backend`. Проверьте отдельно ваш адаптер с неоднозначными баллами, неизвестными полями каталога, фильтрами и несовпадающей ревизией индекса. Храните численные оценки качества отдельно от HTTP-контракта.
6. Для интеграции установите зависимости адаптера в окружение API и запустите с `SEARCH_ENGINE=app.nlp.your_module:build`. Пути HTTP и frontend сохраняются. Подготовьте локальные версии модели и индекса для обоих участников. При запуске в Docker подключите файлы с диска и заранее установите библиотеки ML в образ.

```python
from app.search.engine import CatalogSnapshot, SearchEngine

def build(catalog: CatalogSnapshot) -> SearchEngine:
    return YourSearchImplementation(catalog)
```

`YourSearchImplementation` в примере — класс участника 1. Идентичность индекса проверяется по переданной ревизии плюс версии алгоритма, модели и предобработки.
