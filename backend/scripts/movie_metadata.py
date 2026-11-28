"""Local validation and normalization for TMDB / IMDb movie metadata."""

import ast
import csv
import hashlib
import html
import json
import re
import unicodedata
from collections import Counter
from datetime import date
from functools import lru_cache
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pycountry

from scripts.movie_dataset_profile import (
    LIST_COLUMNS, PLACEHOLDERS, imdb_id, integer, iso_date, missing, number,
)

TMDB_IMAGE_HOST = "image.tmdb.org"
IMAGE_FILE = r"[A-Za-z0-9_-]{1,160}\.(?i:jpe?g|png|webp|avif)"
GENRES = {
    "Action": ("action", "Боевик"), "Adventure": ("adventure", "Приключения"),
    "Animation": ("animation", "Анимация"), "Comedy": ("comedy", "Комедия"),
    "Crime": ("crime", "Криминал"), "Documentary": ("documentary", "Документальный"),
    "Drama": ("drama", "Драма"), "Family": ("family", "Семейный"),
    "Fantasy": ("fantasy", "Фэнтези"), "History": ("history", "История"),
    "Horror": ("horror", "Ужасы"), "Music": ("music", "Музыка"),
    "Mystery": ("mystery", "Детектив"), "Romance": ("romance", "Мелодрама"),
    "Science Fiction": ("sci-fi", "Фантастика"), "Thriller": ("thriller", "Триллер"),
    "TV Movie": ("tv-movie", "Телефильм"), "War": ("war", "Военный"),
    "Western": ("western", "Вестерн"),
}
GENRE_ALIASES = {key.casefold(): key for key in GENRES} | {
    alias.casefold(): key for key, pair in GENRES.items() for alias in pair
} | {"science-fiction": "Science Fiction", "sci fi": "Science Fiction", "scifi": "Science Fiction"}
UNRELEASED = {"rumored", "planned", "in production", "post production", "post-production", "upcoming", "unreleased"}
CANCELLED = {"canceled", "cancelled", "abandoned"}
ALREADY_RELEASED = {"released"}
BOOLEAN = {"true": True, "1": True, "yes": True, "false": False, "0": False, "no": False}
LEGAL_LANGUAGE = {
    code for item in pycountry.languages for attr in ("alpha_2", "alpha_3", "bibliographic")
    if (code := getattr(item, attr, None))
} | {"xx"}  # TMDB uses xx for 'No Language'.
LANGUAGE_ALIASES = {"cn": "yue", "mo": "ro"}  # TMDB Cantonese and the deprecated Moldavian code.
PEOPLE = {"cast", "directors", "writers"}
UNKNOWN_PERSON = {"unknown", "uncredited", "not available", "not applicable", "tba", "tbd"}
COMPANY_SUFFIX = re.compile(r"(?:Inc\.?|Ltd\.?|LLC|L\.L\.C\.|GmbH|S\.A\.|Co\.)", re.I)
PERSON_SUFFIX = re.compile(r"(?:Jr\.?|Sr\.?|II|III|IV)", re.I)
EMPTY_PLOT = re.compile(
    r"(?:no (?:plot|overview|description|synopsis|summary)(?: (?:is )?(?:available|found|provided|yet))?"
    r"(?: (?:for|of) (?:this|the) (?:film|movie))?|(?:plot|overview|description|synopsis|summary)"
    r" (?:is )?(?:unavailable|not available|coming soon|to be added|pending|tba|tbd)"
    r"|(?:there is )?no (?:information|data) available(?: for (?:this|the) (?:film|movie))?"
    r"|plot (?:unknown|not known)|not available|coming soon|lorem ipsum\b.*"
    r"|описание отсутствует|нет описания|описание скоро появится|sin sinopsis|aucun synopsis disponible)"
    r"[.!…\s]*", re.IGNORECASE,
)
LINK_ONLY = re.compile(r"(?:(?:https?://|www\.)\S+[\s,;]*)+", re.IGNORECASE)
INVISIBLE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x84\x86-\x9f\u00ad\u061c\u200b\u200e\u200f"
                       r"\u202a-\u202e\u2060-\u2069\ufeff\ud800-\udfff]")
TAG = re.compile(r"<!--|</?[a-zA-Z][\w:-]*(?=[\s/>])[^>]*>")


class TextHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in {"script", "style"}:
            self.hidden.append(tag)
        if tag in {"br", "p", "div", "li", "blockquote", "hr", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if tag in {"p", "div", "li", "blockquote", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_data(self, value: str) -> None:
        if not self.hidden:
            self.parts.append(value)


def clean_text(value: str, paragraphs: bool = False) -> str:
    """Remove markup and formatting noise while retaining multilingual words and punctuation."""
    value = html.unescape(value) if "&" in value else value
    if "<" in value and TAG.search(value):
        parser = TextHTMLParser()
        parser.feed(value)
        parser.close()
        value = "".join(parser.parts)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = unicodedata.normalize("NFC", INVISIBLE.sub("", value))
    if paragraphs:
        return "\n".join(line for text in value.splitlines() if (line := " ".join(text.split())))
    return " ".join(value.split())


def plot_is_placeholder(plot: str) -> bool:
    if plot.casefold() in PLACEHOLDERS or EMPTY_PLOT.fullmatch(plot) or LINK_ONLY.fullmatch(plot):
        return True
    letters = [char.casefold() for char in plot if char.isalpha()]
    if len(letters) < 3 or len(set(letters)) <= 2:
        return True
    words = re.findall(r"[^\W\d_]+", plot, flags=re.UNICODE)
    if len(words) >= 4 and len({word.casefold() for word in words}) == 1:
        return True
    compact = "".join(letters)
    return bool(re.fullmatch(r"(.{1,8})\1{4,}", compact))


def image_url(value: str, size: str) -> str | None:
    """Accept known TMDB image paths and CDN URLs, using the requested canonical size."""
    value = value.strip()
    if not value or re.search(r"[\s\x00-\x1f\\]", value):
        return None
    relative = re.fullmatch(rf"/?({IMAGE_FILE})", value)
    if not relative:
        try:
            url = urlsplit(value)
            if (url.scheme not in {"https", "http"} or url.netloc.lower() != TMDB_IMAGE_HOST
                    or "?" in value or "#" in value):
                return None
            relative = re.fullmatch(rf"/t/p/(?:w[1-9][0-9]*|h[1-9][0-9]*|original)/({IMAGE_FILE})", url.path)
        except ValueError:
            return None
    return f"https://{TMDB_IMAGE_HOST}/t/p/{size}/{relative[1]}" if relative else None


def homepage_url(value: str) -> str | None:
    text = value.strip()
    if not text or re.search(r"[\s\x00-\x1f\\]", text):
        return None
    try:
        url = urlsplit(text)
        if url.scheme in {"https", "http"} and url.hostname and not url.username and url.port != 0:
            return text
    except ValueError:
        pass
    return None


def external_list(field: str, raw: str) -> tuple[list[str], bool]:
    """Parse delimited, JSON and Python-literal lists, returning an ambiguity flag."""
    if missing(field, raw):
        return [], False
    text = raw.strip()
    ambiguous = False
    if text.startswith(('[', '{', '(')) and (text[0] != '(' or text.endswith(')')):
        try:
            try:
                source = json.loads(text)
            except (ValueError, RecursionError):
                if len(text) > 65_536:
                    return [], True
                source = ast.literal_eval(text)
        except (ValueError, SyntaxError, TypeError, RecursionError):
            if text[0] == '(':
                source = [text]  # A parenthesized name can be display text.
            else:
                return [], True
        if isinstance(source, dict):
            source = [source]
        if not isinstance(source, (list, tuple)):
            return [], True
    else:
        delimiter = re.search(r"[|;]", text)
        separator = ","
        if delimiter and "," not in text and field in PEOPLE | {"genres", "keywords"}:
            separator = delimiter[0]
        elif delimiter and field in {"production_companies", "spoken_languages"}:
            ambiguous = True
        try:
            source = next(csv.reader([text], delimiter=separator, skipinitialspace=True, strict=True))
        except (ValueError, csv.Error):
            source, ambiguous = text.split(separator), True
        suffix = COMPANY_SUFFIX if field == "production_companies" else PERSON_SUFFIX if field in PEOPLE else None
        if separator == "," and suffix:
            parts: list[str] = []
            for part in source:
                if parts and suffix.fullmatch(part.strip()):
                    parts[-1] += ", " + part.strip()
                    ambiguous = True
                else:
                    parts.append(part)
            source = parts

    cleaned: list[str] = []
    seen: set[str] = set()
    for value in source:
        if isinstance(value, dict):
            value = next((value.get(key) for key in ("name", "english_name", "original_name", "iso_3166_1", "iso_639_1")
                          if isinstance(value.get(key), str) and value[key].strip()), None)
        if not isinstance(value, str):
            ambiguous |= value is not None
            continue
        value = clean_text(value)
        key = value.casefold()
        if key in PLACEHOLDERS or key in seen or not any(c.isalpha() for c in value) or LINK_ONLY.fullmatch(value):
            continue
        if field in PEOPLE and key in UNKNOWN_PERSON:
            continue
        seen.add(key)
        cleaned.append(value)
    return cleaned, ambiguous


@lru_cache(maxsize=512)
def genre_label(name: str) -> tuple[str, str, bool]:
    known = GENRE_ALIASES.get(name.casefold())
    if known:
        return GENRES[known][0], known, False
    latin = unicodedata.normalize("NFKD", name.casefold()).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", latin).strip("-")
    if not slug or len(slug) > 50:
        slug = "genre-" + hashlib.sha256(name.casefold().encode()).hexdigest()[:16]
    return slug, name, True


def normalize(row: dict[str, str], source_row: int, as_of: date, *, min_length: int,
              min_runtime: int | None, require_cast: bool, require_backdrop: bool,
              require_directors: bool, include_adult: bool) -> tuple[dict, list[str], Counter, dict]:
    """Build the expanded record and list independent local exclusion reasons in priority order."""
    corrections: Counter = Counter()
    review: dict = {}
    result: dict = {"source_row": source_row}
    for field in ("title", "original_title", "overview", "tagline", "status"):
        raw = row[field]
        value = None if missing(field, raw) else clean_text(raw, paragraphs=field == "overview") or None
        result[field] = value
        if value is not None and raw != value:
            corrections[f"{field}:text_cleaned"] += 1

    if not result["title"] or not any(char.isalnum() for char in result["title"]):
        if result["original_title"] and any(char.isalnum() for char in result["original_title"]):
            result["title"] = result["original_title"]
            corrections["title:recovered_from_original_title"] += 1
        else:
            result["title"] = None

    for source, target, parsed in (
        ("id", "tmdb_id", integer(row["id"], 1)), ("tconst", "imdb_id", imdb_id(row["tconst"])),
        ("vote_average", "rating", number(row["vote_average"], 10)),
        ("vote_count", "tmdb_vote_count", integer(row["vote_count"])),
        ("averageRating", "imdb_rating", number(row["averageRating"], 10)),
        ("numVotes", "imdb_vote_count", integer(row["numVotes"])),
        ("runtime", "runtime", integer(row["runtime"], 1)),
        ("budget", "budget", integer(row["budget"])), ("revenue", "revenue", integer(row["revenue"])),
        ("adult", "adult", BOOLEAN.get(row["adult"].strip().casefold())),
        ("popularity", "popularity", number(row["popularity"])),
        ("homepage", "homepage", homepage_url(row["homepage"])),
    ):
        result[target] = parsed
        if parsed is None and not missing(source, row[source]):
            corrections[f"{target}:invalid_to_null"] += 1
        elif parsed is not None and isinstance(parsed, (str, int)) and not isinstance(parsed, bool) and str(parsed) != row[source]:
            corrections[f"{target}:normalized"] += 1
    result["tmdb_rating"] = result["rating"]

    release_date = iso_date(row["release_date"])
    result["release_date"] = release_date
    result["release_year"] = release_date.year if release_date else None
    if release_date is None and not missing("release_date", row["release_date"]):
        corrections["release_date:invalid_to_null"] += 1
    elif release_date is not None and release_date.isoformat() != row["release_date"]:
        corrections["release_date:normalized"] += 1
    raw_language = row["original_language"]
    code = raw_language.strip().lower()
    code = LANGUAGE_ALIASES.get(code, code)
    result["original_language"] = code if code in LEGAL_LANGUAGE else None
    result["original_language_source"] = None if missing("original_language", raw_language) else clean_text(raw_language)
    if code in LEGAL_LANGUAGE and code != raw_language:
        corrections["original_language:normalized"] += 1
    elif code not in LEGAL_LANGUAGE and not missing("original_language", raw_language):
        corrections["original_language:invalid_to_null"] += 1

    for field, size in (("poster", "w500"), ("backdrop", "w1280")):
        raw = row[f"{field}_path"]
        if re.search(r"[\ud800-\udfff]", raw):
            review.setdefault("invalid_utf8_paths", {})[f"{field}_path"] = raw
            result[f"{field}_path"] = None
        else:
            result[f"{field}_path"] = None if missing(f"{field}_path", raw) else raw
        result[f"{field}_url"] = image_url(raw, size)
        if not missing(f"{field}_path", raw):
            if result[f"{field}_url"] is None:
                corrections[f"{field}_url:invalid_to_null"] += 1
            elif raw.strip() != raw or raw.lower().startswith("http:"):
                corrections[f"{field}_url:normalized"] += 1

    for field in LIST_COLUMNS:
        values, ambiguous = external_list(field, row[field])
        result[field] = values
        if ambiguous:
            review.setdefault("ambiguous_lists", {})[field] = row[field]
        if values != [part.strip() for part in row[field].split(",") if part.strip()] and not missing(field, row[field]):
            corrections[f"{field}:list_cleaned"] += 1
    genres = {}
    for label in result["genres"]:
        slug, name, unknown = genre_label(label)
        if unknown:
            review.setdefault("unknown_genres", {})[slug] = name
        genres.setdefault(slug, name)
    result["genre_names_original"] = result["genres"]
    result["genres"] = sorted(genres)
    result["genre_names"] = [genres[slug] for slug in result["genres"]]

    status = (result["status"] or "").casefold()
    plot = result["overview"]
    problems = [reason for reason, flag in (
        ("invalid_tmdb_id", result["tmdb_id"] is None), ("missing_title", result["title"] is None),
        ("missing_overview", not plot), ("short_overview", bool(plot and len(plot) < min_length)),
        ("placeholder_overview", bool(plot and plot_is_placeholder(plot))),
        ("missing_genres", not result["genres"]), ("missing_cast", require_cast and not result["cast"]),
        ("missing_or_invalid_poster", not result["poster_url"]),
        ("invalid_tmdb_vote_count", result["tmdb_vote_count"] is None), ("invalid_tmdb_rating", result["rating"] is None),
        ("cancelled", status in CANCELLED),
        ("unreleased", status in UNRELEASED or bool(release_date and release_date > as_of and status not in ALREADY_RELEASED)),
        ("adult_excluded", not include_adult and result["adult"] is True),
        ("missing_or_invalid_backdrop", require_backdrop and not result["backdrop_url"]),
        ("missing_directors", require_directors and not result["directors"]),
        ("runtime_below_minimum_or_unknown", min_runtime is not None and (result["runtime"] or 0) < min_runtime),
    ) if flag]
    return result, problems, corrections, review


def nlp_fields(movie: dict) -> dict[str, str]:
    metadata = [f"Title: {movie['title']}"]
    if movie["original_title"] and movie["original_title"] != movie["title"]:
        metadata.append(f"Original title: {movie['original_title']}")
    for label, values in (
        ("Genres", movie["genre_names"]), ("Keywords", movie["keywords"]), ("Tagline", [movie["tagline"]] if movie["tagline"] else []),
        ("Director", movie["directors"]), ("Cast", movie["cast"][:5]),
    ):
        if values:
            metadata.append(f"{label}: " + ", ".join(values))
    plot = movie["overview"]
    return {
        "nlp_plot_text": plot, "nlp_metadata_text": "\n".join(metadata),
        "nlp_text": "\n".join([metadata[0], f"Overview: {plot}", *metadata[1:]]),
    }
