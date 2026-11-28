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
