# PostgreSQL

```mermaid
erDiagram
    MOVIES ||--o{ MOVIE_GENRES : classifies
    GENRES ||--o{ MOVIE_GENRES : contains
    MOVIES ||--o{ FAVORITES : saved
    ANONYMOUS_SESSIONS ||--o{ FAVORITES : owns
    ANONYMOUS_SESSIONS ||--o{ SEARCH_HISTORY : owns
    MOVIES {
        uuid id PK
        string external_id UK
        string title
        string original_title
        text overview
        integer release_year
        float rating
        string poster_url
        string backdrop_url
        string content_type
        string imdb_id
        text title_key
        text original_title_key
        jsonb details
        string original_language
    }
    GENRES {
        string slug PK
        string name
    }
    MOVIE_GENRES {
        uuid movie_id PK, FK
        string genre_slug PK, FK
    }
    ANONYMOUS_SESSIONS {
        string id PK
        timestamptz created_at
    }
    FAVORITES {
        string session_id PK, FK
        uuid movie_id PK, FK
        timestamptz created_at
    }
    SEARCH_HISTORY {
        uuid id PK
        string session_id FK
        json request
        integer result_count
        timestamptz created_at
    }
```

| Таблица | Целостность и индексы |
|---|---|
| `movies` | UUID PK, unique `external_id`, обязательный title. Проверки года и рейтинга через CHECK, неизвестные значения nullable |
| `genres` | Slug PK, обязательное отображаемое имя |
| `movie_genres` | Составной PK `(movie_id, genre_slug)`, отдельный индекс жанра. Удаление фильма или жанра удаляет связи |
| `anonymous_sessions` | PK — SHA-256 случайного 256-битного токена в hex, время создания хранится в БД |
| `favorites` | Составной PK `(session_id, movie_id)` защищает от дубликатов. Индексы `movie_id` и `(session_id, created_at)`. Каскад при удалении фильма или сессии |
| `search_history` | UUID PK, FK сессии с CASCADE, индекс `(session_id, created_at)`, обязательный JSON запроса, CHECK для неотрицательного количества. История не содержит FK на фильмы |

Cookie имеет `HttpOnly`, `SameSite=Lax`, срок 30 дней и путь `/api/v1`. В production добавляется `Secure`. Сырой токен хранится в браузере. Репозиторий ищет хеш токена и использует его как ограничение каждой персональной операции. Через 30 дней backend прекращает принимать токен, а браузер удаляет cookie. Физическое удаление истёкших сессий и срок хранения записей могут быть добавлены при необходимости очистки локальных данных. При появлении аккаунтов можно добавить связи пользователя с сессиями и явную операцию переноса истории и избранного.

Миграция `0001_initial` создаёт схему. `0002_catalog_metadata` добавляет необязательные `backdrop_url`, `content_type` и `imdb_id` в `movies`. `0003_titles_and_details` заполняет нормализованные ключи, создаёт hash-индексы, хранит подробности в nullable JSONB и снимает верхнюю границу счётчика истории. После миграций выполните `python -m app.db.seed --catalog full`. Импортер читает `movies_cleaned.parquet` из `data/processed`. Для демофикстур используйте `--catalog demo`. Именованный том PostgreSQL сохраняется при штатной остановке и удалении контейнеров.

Импорт проходит пакетами в одной транзакции. При совпадении `external_id` сохраняется фактический UUID PostgreSQL. Для импортируемых фильмов обновляются связи жанров. Повторный импорт тех же файлов учитывает фильмы как неизменившиеся. Избранное, история и сессии продолжают ссылаться на те же записи. После импорта перезапустите API для загрузки нового снимка. [Команды запуска](../README.md#первый-запуск-с-новой-базой)

Импорт использует блокировку PostgreSQL и канонический формат `tmdb:<id>`. Если для входящего фильма есть прежняя запись `tmdb:movie:<id>`, импорт обновляет её внешний ID при свободном каноническом значении. UUID остаётся прежним. Если обе строки уже существуют, они и их пользовательские связи сохраняются, а импорт обновляет каноническую запись. [Поля каталога и правила импорта](data-preprocessing.md#импорт-в-postgresql)

Подробная карточка использует существующий JSONB из миграции `0003`. Вложенный ключ `genre_order` сохраняет исходный порядок жанров только для деталей. Связи жанров и сортировка поискового снимка сохраняются. Для заполнения подробностей существующей базы используйте `python -m app.db.seed --catalog full --details-only`. [Обновление базы](../README.md#обновление-существующей-базы)
