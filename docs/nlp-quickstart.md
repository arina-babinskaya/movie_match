# Подключение NLP-модуля

1. Добавляйте фабрики и алгоритмы в `backend/app/nlp/`. Импортируйте `Movie`, `SearchRequest`, `SearchFilters` и `SearchResult` из `app.contracts`; `CatalogSnapshot`, `SearchEngine`, `SearchUnavailable` и `matches_filters` из `app.search.engine`.
2. Установите основные и тестовые зависимости. Установите отдельно `requirements-ml.txt`, когда понадобятся библиотеки ML. Для автономной разработки PostgreSQL не требуется.
3. Используйте `app/data/movies.json` и валидируйте через `TypeAdapter(list[Movie]).validate_json(...)`. Согласуйте mapping полей выбранного источника по [контракту](contracts.md). Для работы с новым каталогом после импорта выгрузите точный снимок через `python -m scripts.export_catalog`.
4. Напишите фабрику `build(catalog: CatalogSnapshot) -> SearchEngine`. Реализуйте `search(query, top_k=10, filters=None)`. Валидируйте прямые вызовы через `SearchRequest`. Фильтруйте до top_k, сортируйте по `(-score, movie_id)`, следите за уникальностью UUID и нумеруйте позиции с 1.
5. Напишите тесты по образцу `tests/test_search.py` и прогоните `python -m pytest tests/test_search.py` из `backend`. Проверьте отдельно ваш адаптер с неоднозначными баллами, неизвестными полями каталога, фильтрами и несовпадающей ревизией индекса. Храните численные оценки качества отдельно от HTTP-контракта.
6. Для интеграции установите зависимости адаптера в окружение API и запустите с `SEARCH_ENGINE=app.nlp.your_module:build`. Пути HTTP и frontend сохраняются. Подготовьте локальные версии модели и индекса для обоих участников. При запуске в Docker подключите файлы с диска и заранее установите библиотеки ML в образ.

```python
from app.search.engine import CatalogSnapshot, SearchEngine

def build(catalog: CatalogSnapshot) -> SearchEngine:
    return YourSearchImplementation(catalog)
```

`YourSearchImplementation` в примере — класс участника 1. Идентичность индекса проверяется по переданной ревизии плюс версии алгоритма, модели и предобработки.
