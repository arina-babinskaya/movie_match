import csv
import hashlib
import io
import json
from datetime import date
from pathlib import Path
from uuid import uuid4, uuid5

import httpx
import pyarrow.parquet as pq
import pytest
from openpyxl import load_workbook
from pydantic import TypeAdapter

from app.contracts import Genre, Movie
from scripts import movie_images
from scripts.movie_dataset_profile import SOURCE_COLUMNS, SourceProfile, csv_batches, integer, number
from scripts.movie_dedup import Candidate, SourceIdentityAudit, deduplicate
from scripts.movie_images import ImageValidator, RateLimit, check_url, retry_delay
from scripts.movie_metadata import clean_text, external_list, image_url, nlp_fields, normalize
from scripts.movie_outputs import NAMESPACE, existing_ids
from scripts.preprocess_movies import parse_args, preprocess

AS_OF = date(2026, 11, 28)
PLOT = "She does not open the door.\nThen a stranger finds her in the forest."
POSTER = "https://image.tmdb.org/t/p/w500/abc.jpg"


def row(**changes: str) -> dict[str, str]:
    fields = dict.fromkeys(SOURCE_COLUMNS, "")
    fields.update(id="1", title="A Film", original_title="Le film", overview=PLOT, genres="Drama, Science Fiction",
                  cast="First Name, Second Name", poster_path="/abc.jpg", vote_average="7.6", vote_count="10",
                  adult="False", release_date="2024-04-01", status="Released", original_language="en", runtime="2")
    fields.update(changes)
    return fields


def normalize_row(data: dict, line: int = 2, **options):
    flags = dict(min_length=30, min_runtime=None, require_cast=True, require_backdrop=False,
                 require_directors=False, include_adult=False)
    return normalize(data, line, AS_OF, **(flags | options))


def fixture_csv(path: Path, *rows: dict) -> Path:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, SOURCE_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def candidate(line: int, fingerprint: bytes | None = None, **overrides) -> Candidate:
    movie, problems, corrections, _ = normalize_row(row(**overrides), line)
    assert not problems
    return Candidate(movie, fingerprint or str(line).encode(), corrections)


def test_csv_keeps_utf8_fields_and_physical_line_numbers(tmp_path):
    path = fixture_csv(tmp_path / "movies.csv", row(title="Ёлки"), row(id="2", title="NaN", overview="A short second record."))
    original = path.read_bytes()
    path.write_bytes(original + b"3,bad\n")
    batches = list(csv_batches(path, batch_size=2))
    assert batches[0][0].iloc[0]["overview"] == PLOT
    assert batches[0][0]["title"].tolist() == ["Ёлки", "NaN"]
    assert batches[0][1] == [2, 4]
    assert batches[1][2][0] == (5, {"id": "3", "title": "bad"}, "2 columns")
    invalid = tmp_path / "wrong.csv"
    invalid.write_text("id,title\n")
    with pytest.raises(ValueError, match="missing fields"):
        list(csv_batches(invalid))


def test_invalid_utf8_in_optional_fields_is_audited_without_losing_the_movie(tmp_path):
    path = fixture_csv(tmp_path / "broken.csv", row(backdrop_path="/BROKEN.jpg", overview=PLOT + " BROKEN"))
    path.write_bytes(path.read_bytes().replace(b"BROKEN", b"\xff"))
    frame, source_rows, malformed = next(csv_batches(path))
    profile = SourceProfile(path)
    profile.observe(frame, len(malformed))
    assert profile.result()["encoding_indicators"] == {
        "backdrop_path:invalid_bytes_or_replacement": 1, "overview:invalid_bytes_or_replacement": 1,
    }
    cleaned, defects, _, review = normalize_row(frame.iloc[0].to_dict(), source_rows[0])
    assert not defects and cleaned["overview"] == PLOT and cleaned["backdrop_path"] is None
    assert review["invalid_utf8_paths"]["backdrop_path"] == "/\udcff.jpg"


def test_text_cleanup_preserves_meaning_and_non_english():
    assert clean_text("<p>Se\u0301curite\u0301 &amp; hope.</p><style>hide</style>\r\nОна\u200b не уйдёт!", True) == (
        "Sécurité & hope.\nОна не уйдёт!"
    )
    movie, problems, _, _ = normalize_row(row(overview=f"<div>{PLOT}</div>", title=" NaN ", original_language="NA",
                                               tagline="<NA>", homepage="NULL", tconst="None", numVotes="NaN"))
    assert not problems
    assert movie["title"] == "NaN" and movie["original_language"] == "na"
    assert movie["overview"] == PLOT and movie["tagline"] is None
    assert movie["homepage"] is movie["imdb_id"] is movie["imdb_vote_count"] is None


@pytest.mark.parametrize(("raw", "expected"), [("cn", "yue"), ("mo", "ro"), ("xx", "xx"), ("xq", None)])
def test_movie_language_aliases(raw, expected):
    movie, problems, _, _ = normalize_row(row(original_language=raw))
    assert not problems
    assert movie["original_language"] == expected and movie["original_language_source"] == raw


@pytest.mark.parametrize(("value", "parsed"), [(" 10.0 ", 10), ("0", 0), ("1.2", None), ("NaN", None), ("-1", None),
                                               ("9223372036854775808", None), ("Infinity", None)])
def test_integer_values(value, parsed):
    assert integer(value) == parsed


@pytest.mark.parametrize(("value", "parsed"), [("0", 0), ("10", 10), ("10.001", None), ("-0.1", None),
                                               ("NaN", None), ("inf", None), ("", None)])
def test_ratings(value, parsed):
    assert number(value, 10) == parsed
    movie, problems, _, _ = normalize_row(row(vote_average=value, averageRating="11", budget="0", revenue="0"))
    assert movie["rating"] == movie["tmdb_rating"] == parsed
    assert movie["imdb_rating"] is None and movie["budget"] == movie["revenue"] == 0
    assert ("invalid_tmdb_rating" in problems) == (parsed is None)


@pytest.mark.parametrize(("overrides", "expected"), [
    ({"id": "0"}, "invalid_tmdb_id"), ({"title": " ", "original_title": ""}, "missing_title"),
    ({"overview": " "}, "missing_overview"), ({"overview": "A short plot."}, "short_overview"),
    ({"overview": "No overview is available for this movie."}, "placeholder_overview"),
    ({"overview": "https://example.org/a_link_instead_of_a_plot"}, "placeholder_overview"),
    ({"overview": "abababababababababababababababababab"}, "placeholder_overview"),
    ({"genres": "[null, '', 'None']"}, "missing_genres"), ({"cast": "NULL, Unknown"}, "missing_cast"),
    ({"poster_path": "https://elsewhere.test/abc.jpg"}, "missing_or_invalid_poster"),
    ({"vote_count": "3.5"}, "invalid_tmdb_vote_count"), ({"vote_count": ""}, "invalid_tmdb_vote_count"),
    ({"adult": " TRUE "}, "adult_excluded"), ({"status": "Planned"}, "unreleased"), ({"status": "Canceled"}, "cancelled"),
    ({"status": "", "release_date": "2029-02-01"}, "unreleased"),
])
def test_local_rejections(overrides, expected):
    assert expected in normalize_row(row(**overrides))[1]


def test_cast_optional_fields_genre_mapping_and_nlp():
    movie, problems, changes, _ = normalize_row(row(cast='["Only Actor", "ONLY ACTOR", " ", "Unknown"]',
        genres="Science Fiction, Drama, sci-fi, Music", directors="", backdrop_path="", runtime="1", release_date="2024-02-31"))
    assert not problems and movie["cast"] == ["Only Actor"] and movie["runtime"] == 1
    assert movie["genres"] == ["drama", "music", "sci-fi"] and movie["genre_names"][-1] == "Science Fiction"
    assert movie["backdrop_url"] is None and movie["directors"] == []
    assert movie["release_date"] is None and changes["release_date:invalid_to_null"] == 1
    assert not normalize_row(row(cast="", adult="true"), require_cast=False, include_adult=True)[1]
    assert "missing_directors" in normalize_row(row(), require_directors=True)[1]
    assert "missing_or_invalid_backdrop" in normalize_row(row(), require_backdrop=True)[1]
    assert "runtime_below_minimum_or_unknown" in normalize_row(row(), min_runtime=3)[1]
    movie["cast"] = [f"Actor {index}" for index in range(1, 8)]
    texts = nlp_fields(movie)
    assert texts["nlp_plot_text"] == PLOT
    assert texts["nlp_metadata_text"].endswith("Actor 4, Actor 5")
    assert "Actor 6" not in texts["nlp_text"] and len(movie["cast"]) == 7
    assert texts["nlp_text"].startswith("Title: A Film\nOverview: She does not")
    assert "Director:" not in texts["nlp_text"] and "None" not in texts["nlp_text"]


def test_loss_aware_list_parsing():
    assert external_list("cast", "[{'name':'A Person'}, {'name':'B Person'}, None]") == (["A Person", "B Person"], False)
    assert external_list("cast", 'First, Second, FIRST, "Last, First"') == (["First", "Second", "Last, First"], False)
    assert external_list("production_companies", "Studio, Inc., Other") == (["Studio, Inc.", "Other"], True)
    assert external_list("spoken_languages", "Chichewa; Nyanja") == (["Chichewa; Nyanja"], True)
    invalid = "[not a valid list"
    _, _, _, review = normalize_row(row(writers=invalid))
    assert review["ambiguous_lists"]["writers"] == invalid


@pytest.mark.parametrize("input_url", [" /abc.jpg ", "abc.jpg", POSTER, "http://image.tmdb.org/t/p/original/abc.jpg"])
def test_image_normalization(input_url):
    assert image_url(input_url, "w500") == POSTER
    assert image_url(input_url, "w1280") == POSTER.replace("w500", "w1280")


@pytest.mark.parametrize("input_url", ["https://image.tmdb.org.evil.test/t/p/w500/abc.jpg", "https://evil.test@image.tmdb.org/t/p/w500/abc.jpg",
    "//image.tmdb.org/t/p/w500/abc.jpg", "https://image.tmdb.org/t/p/evil/abc.jpg", "/../abc.jpg", "NaN", "NULL", "", "a b.jpg",
    "https://image.tmdb.org/t/p/w500/abc.jpg?extra=1"])
def test_image_rejects_invalid_urls(input_url):
    assert image_url(input_url, "w500") is None


def test_dedup_priority_and_conflicting_ids():
    tied_first, tied_second = candidate(3, b"same"), candidate(4, b"same")
    for values in ([tied_first, tied_second], [tied_second, tied_first]):
        kept, rejected, _ = deduplicate(values, audit=True)
        assert kept == [tied_first] and rejected == [(tied_second, "duplicate_exact", 3)]
    better = candidate(7, directors="A Director", cast="First Name, Second Name, Third Name")
    assert deduplicate([better, tied_first])[0] == [better]
    first = candidate(8, tconst="tt1234567")
    match = candidate(9, id="2", tconst="tt1234567", vote_count="9")
    assert deduplicate([first, match], audit=True)[1] == [(match, "duplicate_imdb", 8)]
    other = candidate(10, id="4", tconst="tt1234567", title="Different", original_title="A Different Movie")
    kept, _, conflicts = deduplicate([first, other], audit=True)
    assert len(kept) == 2 and conflicts[0]["reason"] == "imdb_shared_by_ambiguous_tmdb_ids"
    other_tmdb_release = candidate(11, id="8")
    assert len(deduplicate([tied_first, other_tmdb_release])[0]) == 2
    conflicting = candidate(12, tconst="tt7654321")
    assert deduplicate([first, conflicting, match], audit=True)[2][0]["reason"] == "tmdb_has_multiple_imdb_ids"


def test_source_identity_audit_reports_distinct_links_with_representative_source_rows():
    audit = SourceIdentityAudit()
    for tmdb, imdb, line in ((1, "tt1234567", 2), (1, "tt1234567", 3), (2, "tt1234567", 4), (2, "tt3333333", 5), (None, "tt1234567", 6)):
        audit.observe(tmdb, imdb, line)
    tmdb_conflict, imdb_conflict = audit.records()
    assert tmdb_conflict["links"] == [{"imdb_id": "tt1234567", "source_row": 4}, {"imdb_id": "tt3333333", "source_row": 5}]
    assert imdb_conflict["links"] == [{"tmdb_id": 1, "source_row": 2}, {"tmdb_id": 2, "source_row": 4}]


def test_network_retries_timeout_and_rate_limiting(monkeypatch):
    monkeypatch.setattr(movie_images.time, "sleep", lambda _seconds: None)
    events = iter([429, 503, 200])
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(
        next(events), headers={"Retry-After": "0", "Content-Type": "image/jpeg"}
    ))) as client:
        assert check_url(client, POSTER, RateLimit()) == movie_images.ImageCheck("available", 200, 3)

    def timeout(request):
        raise httpx.ReadTimeout("unavailable", request=request)

    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        assert check_url(client, POSTER, RateLimit()).status == "timeout"
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(429, headers={"Retry-After": "800"}))) as client:
        rate = RateLimit()
        assert check_url(client, POSTER, rate).status == "rate_limited"
        assert check_url(client, POSTER, rate).status == "not_checked_rate_limit"
    assert retry_delay("garbage", 7) == 7 and retry_delay("2", 7) == 2


def test_image_cache_and_confirmed_removal(tmp_path, monkeypatch):
    monkeypatch.delenv("TMDB_API_KEY", raising=False)
    hits = []

    def response(request):
        hits.append(request.url.path)
        return httpx.Response(404 if "w1280" in request.url.path else 200, headers={"Content-Type": "image/jpeg"})

    first = candidate(1, backdrop_path="/missing.jpg")
    second = candidate(2, backdrop_path="/missing.jpg")
    for entry in (first, second):
        stream = io.StringIO()
        with ImageValidator(tmp_path / "images.sqlite3", stream, transport=httpx.MockTransport(response)) as validator:
            validator.validate([entry], False)
            assert len(hits) == 2
            assert entry.movie["backdrop_url"] is None and entry.image_exclusion is None
            assert entry.movie["poster_url"] == POSTER
    with ImageValidator(tmp_path / "missing.sqlite3", io.StringIO(), transport=httpx.MockTransport(
        lambda request: httpx.Response(410)
    )) as validator:
        validator.validate([second], False)
        assert second.image_exclusion == "poster_confirmed_missing"


def test_image_recovery_with_official_api(tmp_path, monkeypatch):
    monkeypatch.setenv("TMDB_API_KEY", "mock-key")
    entry = candidate(1)

    def response(request):
        if request.url.host == "api.themoviedb.org":
            assert request.url.path == "/3/movie/1/images"
            assert request.url.params["api_key"] == "mock-key"
            return httpx.Response(200, json={"posters": [{"file_path": "/fresh.jpg"}]})
        return httpx.Response(404 if request.url.path.endswith("abc.jpg") else 200, headers={"Content-Type": "image/jpeg"})

    with ImageValidator(tmp_path / "images.sqlite3", io.StringIO(), transport=httpx.MockTransport(response)) as validator:
        validator.validate([entry], False)
        assert entry.image_exclusion is None and entry.movie["poster_url"].endswith("/fresh.jpg")
        assert entry.movie["poster_path"] == "/abc.jpg"


def test_full_export_reproducibility_vote_boundary_and_contract(tmp_path):
    source = fixture_csv(tmp_path / "input.csv", row(id="8", cast="", vote_count="1000"), row(id="8", runtime="1", cast="Only Actor"),
                         row(id="9", vote_count="9"), row(id="10", vote_count="10", cast="A, B, C, D, E, F"),
                         row(id="11", vote_count="25", title="A " * 300), row(id="12", vote_count="0"), row(id="10", adult="True"))
    original = hashlib.sha256(source.read_bytes()).hexdigest()
    existing = tmp_path / "db-export.json"
    preserved = uuid4()
    model = Movie(id=preserved, external_id="tmdb:8", title="Old name", original_title=None, overview=None, genres=[],
                  release_year=None, rating=None, poster_url=None, original_language=None)
    existing.write_text(json.dumps({"revision": "offline-snapshot", "movies": [model.model_dump(mode="json")]}))
    assert existing_ids([existing]) == {"tmdb:8": preserved}

    def run(output: Path):
        return preprocess(parse_args(["--input", str(source), "--output-dir", str(output), "--no-verify-images", "--extended-export",
                                      "--as-of-date", AS_OF.isoformat(), "--existing-catalog", str(existing)]))

    out, again = tmp_path / "processed", tmp_path / "again"
    report = run(out)
    run(again)
    run(out)  # Publishing over the previous complete run is supported.
    assert hashlib.sha256(source.read_bytes()).hexdigest() == original == report["source"]["sha256"]
    assert report["retained_rows"] == 3 and report["rejected_rows"] == 4
    assert report["vote_threshold_sensitivity"] == {"0": 5, "10": 3, "25": 1, "50": 0, "100": 0, "200": 0}
    assert report["rejections_primary"] == {"missing_cast": 1, "adult_excluded": 1, "tmdb_votes_below_minimum": 2}
    assert report["output"]["contract_conflicts"] == 1

    for name in ("movies_cleaned.csv", "movies_cleaned.parquet", "movies_catalog.json", "genres.json", "movies_nlp.jsonl",
                 "rejected_movies.csv", "contract_conflicts.jsonl", "source_profile.json"):
        assert (out / name).read_bytes() == (again / name).read_bytes()
    catalog = TypeAdapter(list[Movie]).validate_json((out / "movies_catalog.json").read_bytes())
    genres = TypeAdapter(list[Genre]).validate_json((out / "genres.json").read_bytes())
    assert catalog[0].id == preserved and catalog[1].id == uuid5(NAMESPACE, "tmdb:10")
    assert set(catalog[0].genres) <= {genre.slug for genre in genres}
    parquet = pq.read_table(out / "movies_cleaned.parquet").to_pylist()
    nlp = [json.loads(line) for line in (out / "movies_nlp.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [record["id"] for record in nlp] == [record["id"] for record in parquet]
    assert parquet[0]["cast"] == ["Only Actor"] and parquet[1]["cast"] == list("ABCDEF")
    assert parquet[0]["release_date"] == date(2024, 4, 1)
    with (out / "movies_cleaned.csv").open(encoding="utf-8-sig", newline="") as stream:
        values = list(csv.DictReader(stream))
    assert [record["id"] for record in values] == [record["id"] for record in nlp]
    assert json.loads(values[0]["cast"]) == parquet[0]["cast"]
    sheet = load_workbook(out / "preview.xlsx").active
    assert sheet.freeze_panes == "A2" and sheet.auto_filter.ref == "A1:N4"
    assert sheet["L2"].value == sheet["L2"].hyperlink.target == POSTER


def test_guard_against_overwriting_non_pipeline_data(tmp_path):
    source = fixture_csv(tmp_path / "input.csv", row())
    out = tmp_path / "processed"
    out.mkdir()
    unrelated = out / "notes.txt"
    unrelated.write_text("preserve")
    with pytest.raises(ValueError, match="not managed"):
        preprocess(parse_args(["--input", str(source), "--output-dir", str(out), "--no-verify-images"]))
    assert unrelated.read_text() == "preserve"


def test_default_export_and_protection_of_existing_details(tmp_path):
    source = fixture_csv(tmp_path / "input.csv", row(), row(id="2", vote_count="1"))
    directory = tmp_path / "processed"
    args = ["--input", str(source), "--output-dir", str(directory), "--no-verify-images"]
    result = preprocess(parse_args(args))
    assert result["retained_rows"] == 1 and result["rejected_rows"] == 1
    assert result["rejections_primary"] == {"tmdb_votes_below_minimum": 1}
    files = {"genres.json", "movies_catalog.json", "movies_cleaned.parquet", "movies_nlp.jsonl",
             "preprocessing_report.json"}
    assert {path.name for path in directory.iterdir()} == files == set(result["output_sizes_bytes"])
    with_preview = preprocess(parse_args(args + ["--preview-size", "1"]))
    assert with_preview["output"]["preview_rows"] == 1
    assert {path.name for path in directory.iterdir()} == files | {"preview.xlsx"}
    extended = preprocess(parse_args(args + ["--extended-export"]))
    assert extended["rejections_primary"] == result["rejections_primary"]
    with (directory / "rejected_movies.csv").open(encoding="utf-8-sig", newline="") as stream:
        [rejected] = list(csv.DictReader(stream))
    assert rejected["primary_reason"] == "tmdb_votes_below_minimum"
    details = (directory / "metadata_review.jsonl").read_bytes()
    with pytest.raises(ValueError, match="Existing detailed outputs"):
        preprocess(parse_args(args))
    assert (directory / "metadata_review.jsonl").read_bytes() == details
