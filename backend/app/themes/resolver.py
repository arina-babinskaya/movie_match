from collections.abc import Iterable

from app.catalog.genres import genre_slug
from app.themes.contracts import GenreTheme, ThemeDecision

# Tuple order is the tie-breaker, independent of catalogue or result order.
GENRE_PRIORITY = (
    ("horror", GenreTheme.HORROR),
    ("animation", GenreTheme.ANIMATION),
    ("sci-fi", GenreTheme.SCI_FI),
    ("fantasy", GenreTheme.FANTASY),
    ("sport", GenreTheme.SPORT),
    ("western", GenreTheme.WESTERN),
    ("war", GenreTheme.WAR),
    ("documentary", GenreTheme.DOCUMENTARY),
    ("history", GenreTheme.HISTORICAL),
    ("music", GenreTheme.MUSIC),
    ("romance", GenreTheme.ROMANCE),
    ("comedy", GenreTheme.COMEDY),
    ("crime", GenreTheme.NOIR),
    ("mystery", GenreTheme.NOIR),
    ("thriller", GenreTheme.NOIR),
    ("action", GenreTheme.ACTION),
    ("adventure", GenreTheme.ADVENTURE),
    ("family", GenreTheme.ANIMATION),
    ("drama", GenreTheme.DRAMA),
    ("tv-movie", GenreTheme.DRAMA),
)


def resolve_theme(results: Iterable[Iterable[str]]) -> ThemeDecision:
    common: set[str] | None = None
    for genres in results:
        slugs = {slug for genre in genres if (slug := genre_slug(genre))}
        common = slugs if common is None else common & slugs
        if not common:
            break
    for slug, theme in GENRE_PRIORITY:
        if common and slug in common:
            return ThemeDecision(theme_id=theme, detected_genre=slug, strategy="common_genre", is_fallback=False)
    return ThemeDecision(
        theme_id=GenreTheme.DEFAULT, detected_genre=None, strategy="common_genre", is_fallback=True
    )
