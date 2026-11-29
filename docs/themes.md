# Жанровые темы MovieMatch

Backend получает ранжированные UUID от `SearchEngine` и загружает их метаданные и жанры одним запросом. `resolve_theme` в `backend/app/themes/resolver.py` нормализует жанры и в первую очередь ищет общий для всей выдачи жанр в порядке таблицы. Для E5 при отсутствии общего жанра выбирается самый частый известный жанр, если он входит в строгое большинство результатов. При равной частоте действует тот же порядок приоритетов. Тема определяется по жанрам уже отфильтрованных и ранжированных фильмов.

| Приоритет | Жанр | Тема | Записей в обработанном каталоге |
|---:|---|---|---:|
| 1 | Horror | `horror` | 29 736 |
| 2 | Animation | `animation` | 25 012 |
| 3 | Science Fiction | `sci-fi` | 13 377 |
| 4 | Fantasy | `fantasy` | 13 361 |
| 5 | Sport | `sport` | 0 |
| 6 | Western | `western` | 6 235 |
| 7 | War | `war` | 7 299 |
| 8 | Documentary | `documentary` | 59 147 |
| 9 | History | `historical` | 10 182 |
| 10 | Music | `music` | 16 378 |
| 11 | Romance | `romance` | 35 870 |
| 12 | Comedy | `comedy` | 89 756 |
| 13 | Crime | `noir` | 24 295 |
| 14 | Mystery | `noir` | 12 418 |
| 15 | Thriller | `noir` | 32 707 |
| 16 | Action | `action` | 29 885 |
| 17 | Adventure | `adventure` | 16 509 |
| 18 | Family | `animation` | 17 595 |
| 19 | Drama | `drama` | 139 089 |
| 20 | TV Movie | `drama` | 17 949 |

Если подходящий жанр отсутствует, возвращается `default`. Фильмы с пустыми жанрами учитываются в числе результатов для определения большинства. Поиск по словам использует исходное правило общего жанра. Сумма по жанрам превышает число записей, поскольку один фильм может входить в несколько категорий.

Вход `[["Horror", "Thriller"], ["horror", "thriller"]]`:

```json
{"theme_id":"horror","detected_genre":"horror","strategy":"common_genre","is_fallback":false}
```

Вход `[["horror"], []]`:

```json
{"theme_id":"default","detected_genre":null,"strategy":"common_genre","is_fallback":true}
```

Вход E5 `[["horror"], ["horror", "thriller"], ["drama"]]`:

```json
{"theme_id":"horror","detected_genre":"horror","strategy":"majority_genre","is_fallback":false}
```

Эти поля находятся в необязательном объекте `theme` ответа `POST /api/v1/search`. Клиент использует только готовый ID темы и подпись жанра, поэтому новая стратегия может сохранить тот же контракт.

## Как добавить тему

1. Добавьте значение в `GenreTheme` и укажите жанр с нужным приоритетом в `GENRE_PRIORITY`. При необходимости добавьте алиас нормализации в `app/catalog/genres.py`.
2. Из `backend` запустите `python -m scripts.generate_types`. Добавьте подпись и иконку в реестр `frontend/src/themes/SearchTheme.tsx`.
3. Задайте CSS-токены и оформление для `[data-search-theme="..."]` в `frontend/src/themes/search-themes.css`. Проверьте текст на поверхности, цвет основного действия, контур фокуса и мобильную вёрстку.
4. Добавьте пример в `backend/tests/test_themes.py`. Существующие страницы, поисковая форма и декоратор переиспользуются.
