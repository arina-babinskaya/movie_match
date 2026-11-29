import re
import unicodedata

GENRE_NAMES = {
    "action": "Action", "adventure": "Adventure", "animation": "Animation", "comedy": "Comedy",
    "crime": "Crime", "documentary": "Documentary", "drama": "Drama", "family": "Family",
    "fantasy": "Fantasy", "history": "History", "horror": "Horror", "music": "Music",
    "mystery": "Mystery", "romance": "Romance", "sci-fi": "Science Fiction", "sport": "Sport",
    "thriller": "Thriller", "tv-movie": "TV Movie", "war": "War", "western": "Western",
}
ALIASES = {"science-fiction": "sci-fi", "scifi": "sci-fi", "sports": "sport"}


def genre_slug(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name.casefold()).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")
    return ALIASES.get(slug, slug)
