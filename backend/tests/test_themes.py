import pytest

from app.themes.query_genres import detect_explicit_genre
from app.themes.resolver import resolve_movie_theme, resolve_theme


@pytest.mark.parametrize(("genres", "slug", "count"), [
    ([["Horror", "Thriller"], ["horror", "Drama"]], "horror", 2),
    ([["Action", "Science Fiction"], ["sci-fi", "Drama"], ["Drama"], ["Sci-Fi"]], "sci-fi", 3),
    ([["Drama"]] * 4 + [["Comedy"]] * 3 + [["Action"]] * 2 + [[]], "drama", 4),
    ([["Drama"], ["Comedy"]], "drama", 1),
    ([["Drama"], ["Comedy"], ["Comedy"], ["Drama"]], "drama", 2),
    ([["Thriller", "Horror"], ["horror", "thriller"]], "horror", 2),
    ([["Horror", "horror", "Horror"], ["Drama"], ["Drama"]], "drama", 2),
    ([[" SCIENCE FICTION ", "Sci-Fi"], [], ["sci-fi"]], "sci-fi", 2),
    ([["Experimental"], ["Experimental", "Action"], ["Experimental"]], "action", 1),
    ([["Family"]], "family", 1),
    ([["Horror"], []], "horror", 1),
    ([["Experimental"], ["Experimental"]], None, 0),
    ([[], []], None, 0),
    ([], None, 0),
])
def test_dominance_includes_all_results_and_uses_relative_frequency(genres, slug, count):
    choice = resolve_theme(iter(genres))
    assert (choice.detected_genre, choice.genre_count, choice.total_results) == (slug, count, len(genres))
    assert choice.is_fallback == (slug is None)
    assert choice.strategy == ("dominant_genre" if slug else "fallback")
    assert resolve_theme(iter(genres)) == choice


def test_rank_sum_breaks_ties_after_frequency_then_registry_order():
    assert resolve_theme([["Drama"], ["Comedy"]]).detected_genre == "drama"
    assert resolve_theme([["Comedy"], ["Drama"]]).detected_genre == "comedy"
    assert resolve_theme([["Drama"], ["Comedy"], ["Comedy"]]).detected_genre == "comedy"
    assert resolve_theme([["Drama", "Comedy"], ["Comedy", "Drama"]]).detected_genre == "comedy"


@pytest.mark.parametrize(("genres", "filters", "query", "expected"), [
    ([["thriller", "horror"], ["thriller"]], ["horror"], "Comedy", ("horror", "explicit_filter", 1)),
    ([["thriller", "horror"], ["thriller"]], ["horror", "thriller"], "Animation", ("thriller", "explicit_filter", 2)),
    ([["thriller"], ["horror"]], ["horror", "thriller"], "", ("thriller", "explicit_filter", 1)),
    ([["horror", "thriller"]], ["thriller", "horror"], "", ("horror", "explicit_filter", 1)),
    ([[], ["comedy"]], ["experimental", "thriller", "horror"], "Horror", ("thriller", "explicit_filter", 0)),
    ([["drama"]], ["experimental"], "A romantic movie", ("romance", "explicit_query", 0)),
    ([["drama", "horror"], ["horror"]], [], "Something romantic, but not horror", ("romance", "explicit_query", 0)),
    ([["drama", "horror"], ["horror"]], [], "A thriller without supernatural horror", ("thriller", "explicit_query", 0)),
    ([["drama"], ["drama", "horror"]], [], "A movie about ghosts", ("drama", "dominant_genre", 2)),
    ([["drama"], ["horror"]], [], "No horror movies", ("drama", "dominant_genre", 1)),
    ([["animation"], ["animation", "drama"]], [], "Horror or comedy", ("animation", "dominant_genre", 2)),
    ([], ["horror"], "Animation", (None, "fallback", 0)),
])
def test_priority_filters_query_dominance_and_fallback(genres, filters, query, expected):
    choice = resolve_theme(genres, query=query, filters=filters)
    assert (choice.detected_genre, choice.strategy, choice.genre_count) == expected


@pytest.mark.parametrize(("query", "genre"), [
    ("I want a horror movie about a haunted house", "horror"),
    ("A romantic movie about first love", "romance"),
    ("A funny comedy movie", "comedy"),
    ("An animated movie about friendship", "animation"),
    ("A SCI‑FI movie about space exploration", "sci-fi"),
    ("a science fiction movie", "sci-fi"),
    ("A fantasy movie with dragons and magic", "fantasy"),
    ("A sports drama about a football player", "sport"),
    ("A film noir about an old detective", "crime"),
    ("Something romantic, but not horror", "romance"),
    ("A thriller without supernatural horror", "thriller"),
    ("I don’t want horror. A comedy instead", "comedy"),
    ("No horror movies", None),
    ("Anything except animation", None),
    ("Anything but horror", None),
    ("Comedy rather than horror", "comedy"),
    ("Not horror or animation", None),
    ("A movie about ghosts, dragons and space travel", None),
    ("A story about a horror author", None),
    ("A movie about a family with a mystery", None),
    ("Unanimated characters and horrific ghosts", None),
    ("A story set in western Europe", None),
    ("Horror or Comedy", None),
])
def test_detector_matches_genre_terms_not_plot_words(query, genre):
    assert detect_explicit_genre(query) == genre


@pytest.mark.parametrize(("genres", "theme", "detected"), [
    (["Action", "Adventure", "Drama"], "action", "action"),
    (["Horror", "Mystery", "Thriller"], "horror", "horror"),
    (["Animation", "Family", "Comedy"], "animation", "animation"),
    (["Science Fiction", "Drama"], "sci-fi", "sci-fi"),
    (["Drama", "Horror"], "drama", "drama"),
    (["Experimental", "Horror"], "default", None),
    ([], "default", None),
])
def test_movie_theme_uses_first_genre(genres, theme, detected):
    result = resolve_movie_theme(genres)
    assert (result.theme_id, result.detected_genre, result.strategy) == (theme, detected, "first_genre")
    assert result.is_fallback == (detected is None)
