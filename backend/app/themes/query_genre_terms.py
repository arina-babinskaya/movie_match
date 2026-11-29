"""Explicit English genre phrases, keyed by catalogue genre slug."""

# The detector matches compound phrases before their component words.
QUERY_GENRE_TERMS = {
    "action": ("action",),
    "adventure": ("adventure",),
    "animation": ("animation", "animated", "anime"),
    "comedy": ("comedy", "comedies", "comedic"),
    "crime": ("crime", "film noir", "noir", "detective", "detective story"),
    "documentary": ("documentary", "documentaries", "docuseries"),
    "drama": ("drama", "dramas", "dramatic"),
    "family": ("family friendly", "family"),
    "fantasy": ("fantasy",),
    "history": ("historical", "history"),
    "horror": ("horror", "horrors"),
    "music": ("musical", "musicals", "music"),
    "mystery": ("mystery", "mysteries", "whodunit"),
    "romance": ("romance", "romantic", "romantic comedy", "rom com", "romcom"),
    "sci-fi": ("science fiction", "sci fi", "scifi"),
    "sport": ("sports drama", "sport drama", "sports", "sport"),
    "thriller": ("thriller", "thrillers"),
    "tv-movie": ("tv movie", "television movie"),
    "war": ("war",),
    "western": ("western", "westerns"),
}

# These words can describe a plot. Require a nearby media noun or a clear preference.
CONTEXT_TERMS = frozenset({
    "action", "adventure", "animated", "comedic", "crime", "detective", "dramatic",
    "family", "historical", "history", "music", "romantic", "sport", "sports",
    "war", "western",
})
