from collections import defaultdict
from collections.abc import Iterable
from math import fsum, log2

from app.catalog.genres import genre_slug
from app.themes.contracts import GenreTheme, ThemeDecision
from app.themes.query_genres import detect_explicit_genre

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
    ("family", GenreTheme.FAMILY),
    ("drama", GenreTheme.DRAMA),
    ("tv-movie", GenreTheme.DRAMA),
)


THEME_BY_GENRE = dict(GENRE_PRIORITY)


def resolve_movie_theme(genres: Iterable[str]) -> ThemeDecision:
    first = genre_slug(next(iter(genres), ""))
    theme = THEME_BY_GENRE.get(first)
    return ThemeDecision(
        theme_id=theme or GenreTheme.DEFAULT,
        detected_genre=first if theme is not None else None,
        strategy="first_genre",
        is_fallback=theme is None,
    )


def resolve_theme(
    results: Iterable[Iterable[str]],
    *,
    query: str = "",
    filters: Iterable[str] = (),
    exact_title: bool = False,
) -> ThemeDecision:
    weights: dict[str, list[float]] = defaultdict(list)
    total = 0
    for total, genres in enumerate(results, start=1):
        weight = 1 / log2(total + 1)
        for slug in {genre_slug(genre) for genre in genres}:
            if slug in THEME_BY_GENRE:
                weights[slug].append(weight)

    def decision(genre: str | None, strategy: str) -> ThemeDecision:
        return ThemeDecision(
            theme_id=THEME_BY_GENRE[genre] if genre else GenreTheme.DEFAULT,
            detected_genre=genre,
            strategy=strategy,
            is_fallback=genre is None,
            genre_count=len(weights.get(genre, ())) if genre else 0,
            total_results=total,
        )

    def most_frequent(candidates: Iterable[str]) -> str | None:
        eligible = set(candidates)
        # max retains the first candidate on a tie, so registry order is the final tie-break.
        ranked = (slug for slug in THEME_BY_GENRE if slug in eligible and slug in weights)
        return max(ranked, key=lambda slug: (len(weights[slug]), fsum(weights[slug])), default=None)

    if not total:
        return decision(None, "fallback")

    selected = [slug for genre in filters if (slug := genre_slug(genre)) in THEME_BY_GENRE]
    if selected:
        return decision(most_frequent(selected) or selected[0], "explicit_filter")

    explicit = None if exact_title else detect_explicit_genre(query)
    if explicit in THEME_BY_GENRE:
        return decision(explicit, "explicit_query")

    dominant = most_frequent(weights)
    return decision(dominant, "dominant_genre" if dominant else "fallback")
