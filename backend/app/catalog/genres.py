import re
import unicodedata

GENRE_NAMES = {
    "action": "Боевик", "adventure": "Приключения", "animation": "Анимация",
    "comedy": "Комедия", "crime": "Криминал", "documentary": "Документальный",
    "drama": "Драма", "family": "Семейный", "fantasy": "Фэнтези", "history": "Исторический",
    "horror": "Ужасы", "music": "Музыка", "mystery": "Детектив", "romance": "Мелодрама",
    "sci-fi": "Фантастика", "sport": "Спорт", "thriller": "Триллер", "tv-movie": "Телефильм",
    "war": "Военный", "western": "Вестерн",
}
ALIASES = {"science-fiction": "sci-fi", "scifi": "sci-fi", "sports": "sport"}


def genre_slug(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name.casefold()).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")
    return ALIASES.get(slug, slug)
