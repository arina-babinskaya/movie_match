import csv
from pathlib import Path

import pytest

from app.catalog.cache_images import allowed, extension
from app.catalog.media import cache_key, cached_url
from app.catalog.prepare import COLUMNS, TMDB_IMAGE_BASE, PreparedMovie, normalize_genres, normalize_image_url, prepare_catalog


@pytest.mark.parametrize(("value", "expected"), [
    ("/a123.jpg", f"{TMDB_IMAGE_BASE}/a123.jpg"),
    ("a123.jpg", f"{TMDB_IMAGE_BASE}/a123.jpg"),
    ("nested/a123.png", f"{TMDB_IMAGE_BASE}/nested/a123.png"),
    ("https://image.tmdb.org/t/p/w500/x.png", "https://image.tmdb.org/t/p/w500/x.png"),
    ("http://images.example/x.jpg", "http://images.example/x.jpg"),
    (None, None), (float("nan"), None), ("  nUlL ", None), ("", None),
    ("N/A", None), (" None ", None), ("..", None), ("//images.example/a.jpg", None),
    ("https:///bad.jpg", None),
])
def test_normalize_images_and_idempotence(value, expected):
    normalized = normalize_image_url(value)
    assert normalized == expected
    assert normalize_image_url(normalized) == expected


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=sorted(COLUMNS))
        writer.writeheader()
        writer.writerows(rows)


def test_real_schema_fixture(tmp_path):
    raw, output = tmp_path / "raw.csv", tmp_path / "prepared.jsonl"
    write_csv(raw, [
        {"id": "1", "title": "Title", "overview": "One\nline", "genres": "Horror, Science Fiction,HORROR",
         "poster_path": "/poster.jpg", "backdrop_path": "bg.jpg",
         "tconst": "tt0000001", "vote_count": "2", "vote_average": "8", "release_date": "2000-07-04"},
        {"id": "1", "title": "Duplicate"},
        {"id": "2", "title": "No metadata", "poster_path": "NULL", "backdrop_path": "NaN"},
        {"id": "3", "title": " "},
        {"id": "unknown", "title": "Unusable"},
    ])
    before = raw.read_bytes()
    report = prepare_catalog(raw, output, "https://image.tmdb.org/t/p/w780/")
    lines = output.read_bytes().splitlines()
    first, second = [PreparedMovie.model_validate_json(line) for line in lines]
    assert first.poster_url.endswith("/w780/poster.jpg")
    assert first.backdrop_url.endswith("/w780/bg.jpg")
    assert first.genres == ["horror", "sci-fi"] and first.rating == 8
    assert first.release_year == 2000 and first.imdb_id == "tt0000001"
    assert second.overview is second.poster_url is second.backdrop_url is None
    assert second.content_type == "movie" and second.rating is None
    assert report["counts"] == {
        "read": 5, "written": 2, "duplicate_id": 1, "rejected_title": 1,
        "rejected_id": 1, "rewritten_poster_path": 1, "rewritten_backdrop_path": 1,
    }
    prepare_catalog(raw, output, "https://image.tmdb.org/t/p/w780/")
    assert output.read_bytes().splitlines() == lines
    assert raw.read_bytes() == before


def test_rejects_wrong_schema_without_replacing_prepared(tmp_path):
    raw, output = tmp_path / "bad.csv", tmp_path / "catalogue.jsonl"
    raw.write_text("title\nExample\n")
    output.write_text("existing")
    with pytest.raises(ValueError, match="Unexpected CSV schema"):
        prepare_catalog(raw, output)
    assert output.read_text() == "existing"
    assert normalize_genres(" Animation , Sci-Fi, Science Fiction, ,null") == ["animation", "sci-fi"]


def test_cache_lookup_and_host_allowlist(tmp_path):
    url = normalize_image_url("image.jpg")
    assert allowed(url)
    assert not allowed("https://image.tmdb.org.example/t/p/w500/image.jpg")
    assert cached_url(url, tmp_path) is None
    filename = cache_key(url) + extension(b"\xff\xd8\xfffixture")
    (tmp_path / filename).touch()
    assert cached_url(url, tmp_path) == f"/media/{filename}"


def test_download_writes_recognized_image_to_cache(tmp_path):
    from io import BytesIO

    from app.catalog.cache_images import download

    url = f"{TMDB_IMAGE_BASE}/fixture.png"
    content = b"\x89PNG\r\n\x1a\nfixture"

    class Opener:
        def open(self, request, timeout):
            assert request.full_url == url and timeout > 0
            return BytesIO(content)

    download(Opener(), url, tmp_path)
    files = list(tmp_path.iterdir())
    assert len(files) == 1
    assert files[0].read_bytes() == content
    assert cached_url(url, tmp_path) == "/media/" + files[0].name
