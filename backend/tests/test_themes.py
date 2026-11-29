import pytest

from app.themes.resolver import resolve_theme


@pytest.mark.parametrize(("genres", "theme", "genre"), [
    ([["Horror", "Thriller"], ["horror", "Drama"]], "horror", "horror"),
    ([["Thriller", "Horror"], ["horror", "thriller"]], "horror", "horror"),
    ([[" SCIENCE FICTION "], ["Sci-Fi"]], "sci-fi", "sci-fi"),
    ([["Documentary", "Sports"]], "sport", "sport"),
    ([["Crime"], ["Crime", "Mystery"]], "noir", "crime"),
    ([["Family"]], "animation", "family"),
    ([["Drama"], ["Comedy"]], "default", None),
    ([["Horror"], []], "default", None),
    ([["Experimental"], ["Experimental"]], "default", None),
    ([], "default", None),
])
def test_common_genre(genres, theme, genre):
    choice = resolve_theme(genres)
    assert choice.theme_id == theme
    assert choice.detected_genre == genre
    assert choice.is_fallback == (genre is None)
    assert choice.strategy == "common_genre"


@pytest.mark.parametrize(("genres", "theme", "genre", "strategy"), [
    ([["Horror"], ["horror"], ["Drama"]], "horror", "horror", "majority_genre"),
    ([["horror", "drama"], ["horror", "drama"], ["drama"]], "drama", "drama", "common_genre"),
    ([["horror", "thriller"], ["horror", "thriller"], ["Drama"]], "horror", "horror", "majority_genre"),
    ([["horror", "thriller"], ["horror", "thriller"], ["thriller"], []], "noir", "thriller", "majority_genre"),
    ([["Horror", "horror"], []], "default", None, "common_genre"),
    ([["Drama"], ["Comedy"], ["Horror"]], "default", None, "common_genre"),
    ([], "default", None, "common_genre"),
])
def test_semantic_majority_genre(genres, theme, genre, strategy):
    choice = resolve_theme(genres, allow_majority=True)
    assert (choice.theme_id, choice.detected_genre, choice.strategy) == (theme, genre, strategy)
    assert choice.is_fallback == (genre is None)
