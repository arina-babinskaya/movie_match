# Подключение NLP-модуля

Полный каталог и набор из трёх текстовых полей можно собрать из локального CSV. [Предобработка каталога TMDB и IMDb](data-preprocessing.md)

## Токенизация и обучение Skip-gram

Этот этап использует готовый `data/processed/movies_nlp.jsonl`. По умолчанию берётся `nlp_text`, где объединены сюжет и метаданные. Для обучения по сюжетам отдельно укажите `--text-field nlp_plot_text` и другой `--output-dir`. Без `--limit-movies` используются все фильмы. [Предобработка исходного каталога](data-preprocessing.md)

### Запуск в PowerShell

Из корня проекта создайте окружение. Пример использует Python 3.14 и сборку PyTorch для CUDA 13.0. Для другого драйвера или версии Python выберите подходящую сборку в инструкции PyTorch. CPU можно явно выбрать флагом `--device cpu`. [Установка PyTorch](https://pytorch.org/get-started/locally/)

```powershell
py -3.14 -m venv .venv
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python -m pip install torch --index-url https://download.pytorch.org/whl/cu130
& $python -m pip install -r .\backend\requirements-ml.txt pytest
& $python -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available()); print(torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'CPU')"
Push-Location .\backend
& $python -m scripts.prepare_nlp_dataset
& $python -m scripts.train_embeddings --device cuda
& $python -m scripts.inspect_embeddings --compare space astronaut --compare detective murder --output ..\data\nlp\embedding_inspection.json
& $python -m pytest tests/test_tokenizer.py tests/test_nlp_dataset.py tests/test_embeddings.py
Pop-Location
```

Если системный launcher выбирает неисправную установку, замените первую команду вызовом исправного CPython по абсолютному пути. На проверенном компьютере это `& 'C:\Python314\python.exe' -m venv .venv`.

`--device auto` выбирает CUDA при наличии. Начальные настройки обучения включают 128 измерений, окно 5, 5 отрицательных контекстов, батч 2 048 пар, скорость обучения `0.003`, 5 эпох, 0 загрузочных процессов и seed `42`. Для небольшого прогона используйте отдельную выходную папку, `--limit-movies` при подготовке и `--max-steps` при обучении.

Для продолжения из той же папки запустите команду ниже из `backend`. Если меняли настройки, повторите их, включая `--num-workers`, `--subsample` и тип устройства. `--epochs` задаёт общее целевое число эпох. `Ctrl+C` сохраняет состояние после текущего батча. При сбое процесса доступен последний записанный `checkpoint.pt`. По умолчанию он обновляется каждые 1 000 шагов и в конце каждой эпохи. При продолжении внутри эпохи генератор пар воспроизводит её порядок и пропускает уже обработанные батчи. На CPU возобновление проверено с точным совпадением весов. Для CUDA точное совпадение между драйверами и версиями PyTorch не гарантируется.

```powershell
& $python -m scripts.train_embeddings --resume --device cuda --epochs 5
```

### Словарь, батчи и обучение

- Токенизатор нормализует Unicode в NFC, по умолчанию приводит буквы к нижнему регистру и разделяет слова по пробелам и пунктуации. Внутренние апострофы и дефисы сохраняются, десятичные числа обрабатываются как один токен. `не` и `don't` остаются в тексте. Исходный JSONL используется для чтения.
- Словарь сортируется по убыванию частоты, при равенстве — по Unicode-лексикографическому порядку. По умолчанию порог частоты равен 5, предел в 50 000 включает `[PAD]=0`, `[UNK]=1`, `[BOS]=2`, `[EOS]=3`, `[MASK]=4`. Частоты словаря относятся к исходным лексическим токенам, поэтому у специальных токенов в JSON стоит ноль. Отчёт содержит фактическое число `[UNK]` после кодирования и отмечает долю от 5% для ручного просмотра.
- `tokenized_movies.parquet` хранит `id`, `external_id`, `title`, полный список `token_ids` и его длину `token_count`, включая `[BOS]` и `[EOS]`. `TokenizedMovies` подгружает группы строк, `collate_fn` обрезает последовательности до 256 позиций, сохраняет оба граничных токена и дополняет батч до его максимальной длины. `input_ids` и `attention_mask` имеют тип `torch.long` и форму `[B, L]`. Маска равна 1 на токенах и 0 на padding.
- Для Skip-gram пара состоит из центрального и соседнего токена в радиусе окна внутри одного фильма. Специальные токены исключаются. Перед формированием пар можно проредить частые слова. Используемый по умолчанию порог `--subsample 0.0001` уменьшает доминирование частых слов. `--subsample 0` оставляет все лексические токены. Все фильмы входят в токенизированный корпус, а прореживание применяется только при обучении. Пары перемешиваются по одной группе Parquet за раз. Загрузочные процессы получают непересекающиеся группы.
- Для каждого положительного контекста выбираются `K` отрицательных токенов весом `frequency^0.75`. Текущий положительный токен и специальные токены исключаются. У модели две матрицы `nn.Embedding` формы `[V, D]`. Числовой ID выбирает строку матрицы. Входы имеют формы `[B]`, `[B]` и `[B, K]`, скалярные произведения дают оценки `[B]` и `[B, K]`. Потеря для пары — `-log σ(s_pos) - Σ log σ(-s_neg)`. В батче считается среднее. Autograd вычисляет градиенты для затронутых строк, а SparseAdam обновляет их. Строка `[PAD]` остаётся нулевой. [Документация SparseAdam](https://docs.pytorch.org/docs/stable/generated/torch.optim.SparseAdam.html) · [Документация nn.Embedding](https://docs.pytorch.org/docs/stable/generated/torch.nn.Embedding.html)
- `data/nlp/vocabulary.json` содержит настройки, токены, ID и частоты. `tokenization_report.json` содержит статистику и SHA‑256. `embeddings.pt` содержит матрицу центральных токенов `float32` и контрольную сумму словаря. `checkpoint.pt` сохраняет обе матрицы, состояния оптимизатора и генератора отрицательных примеров. `training_report.json` содержит историю loss и статус прогона. Диагностика `inspect_embeddings` считает cosine similarity и соседей среди лексических токенов. Эти артефакты находятся под игнорируемым каталогом `data/`.

### Загрузка весов для будущего энкодера

```python
from pathlib import Path

from app.nlp.dataset import collate_fn
from app.nlp.embeddings import load_embedding_layer

tokenizer, embedding = load_embedding_layer(Path("../data/nlp"), freeze=False)
batch = collate_fn([{"token_ids": tokenizer.encode("A crew travels through space.")}])
vectors = embedding(batch["input_ids"])
assert vectors.shape == (*batch["input_ids"].shape, embedding.embedding_dim)
```

Загрузчик проверяет SHA‑256 словаря, размерность и тип весов. Внутри используется `nn.Embedding.from_pretrained(..., freeze=False, padding_idx=0)`, поэтому веса могут дообучаться. Токены `[BOS]`, `[EOS]` и `[MASK]` в Skip-gram содержательного обучения не получают. Косинусные соседи — диагностика статических токенов. Падение loss не измеряет качество поиска по фильмам. Англоязычный корпус сам по себе не выравнивает русский и английский словари.

## Будущая интеграция поискового адаптера

1. Добавляйте фабрики и алгоритмы в `backend/app/nlp/`. Импортируйте `Movie`, `SearchRequest`, `SearchFilters` и `SearchResult` из `app.contracts`; `CatalogSnapshot`, `SearchEngine`, `SearchUnavailable` и `matches_filters` из `app.search.engine`.
2. Установите основные и тестовые зависимости. Для PyTorch-реализаций установите `requirements-ml.txt`. `requirements-search-baselines.txt` нужен только для будущих сравнений с scikit-learn и Sentence Transformers. Для автономной разработки PostgreSQL не требуется.
3. Используйте `app/data/movies.json` и валидируйте через `TypeAdapter(list[Movie]).validate_json(...)`. Согласуйте поля выбранного источника по [контракту](contracts.md). `python -m scripts.export_catalog` экспортирует точный снимок для текущего `CATALOG_MODE`. Поля изображений и тема результата доступны в HTTP-ответах, а данные снимка по-прежнему соответствуют `Movie`.
4. Напишите фабрику `build(catalog: CatalogSnapshot) -> SearchEngine`. Реализуйте `search(query, top_k=10, filters=None)`. Валидируйте прямые вызовы через `SearchRequest`. Фильтруйте до top_k, сортируйте по `(-score, movie_id)`, следите за уникальностью UUID и нумеруйте позиции с 1.
5. Напишите тесты по образцу `tests/test_search.py` и прогоните `python -m pytest tests/test_search.py` из `backend`. Проверьте отдельно ваш адаптер с неоднозначными баллами, неизвестными полями каталога, фильтрами и несовпадающей ревизией индекса. Храните численные оценки качества отдельно от HTTP-контракта.
6. Для интеграции установите зависимости адаптера в окружение API и запустите с `SEARCH_ENGINE=app.nlp.your_module:build`. Пути HTTP и frontend сохраняются. Подготовьте локальные версии модели и индекса для обоих участников. При запуске в Docker подключите файлы с диска и заранее установите библиотеки ML в образ.

```python
from app.search.engine import CatalogSnapshot, SearchEngine

def build(catalog: CatalogSnapshot) -> SearchEngine:
    return YourSearchImplementation(catalog)
```

`YourSearchImplementation` в примере — класс участника 1. Идентичность индекса проверяется по переданной ревизии плюс версии алгоритма, модели и предобработки.
