"""Optional bounded HTTP image validation, resumable with a local SQLite cache."""

import csv
import logging
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from threading import Lock

import httpx

from scripts.movie_dedup import Candidate
from scripts.movie_metadata import image_url

WORKERS = 4
ATTEMPTS = 3
MAX_RATE_LIMIT_WAIT = 30
CACHE_SECONDS = 7 * 24 * 60 * 60
LOG = logging.getLogger(__name__)
SIZES = {"poster": "w500", "backdrop": "w1280"}
IMAGE_REPORT_HEADER = (
    "external_id", "kind", "url", "status", "http_status", "requests", "cached", "replacement_url", "replacement_status",
)


@dataclass(frozen=True)
class ImageCheck:
    status: str
    http_status: int | None = None
    requests: int = 0
    cached: bool = False


def retry_delay(value: str | None, default: float) -> float:
    if value is None:
        return default
    if value.isdecimal():
        return float(value)
    try:
        retry_at = parsedate_to_datetime(value)
        return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return default


class RateLimit:
    def __init__(self) -> None:
        self.lock = Lock()
        self.until = 0.0

    def wait(self) -> bool:
        with self.lock:
            wait = self.until - time.monotonic()
        if wait > MAX_RATE_LIMIT_WAIT:
            return False
        if wait > 0:
            time.sleep(wait)
        return True

    def defer(self, seconds: float) -> None:
        with self.lock:
            self.until = max(self.until, time.monotonic() + seconds)


def check_url(client: httpx.Client, url: str, rate_limit: RateLimit) -> ImageCheck:
    """Check response headers and fetch at most a range request when HEAD is unsupported."""
    requests = 0
    result = ImageCheck("not_checked")
    for attempt in range(ATTEMPTS):
        if not rate_limit.wait():
            return ImageCheck("rate_limited" if requests else "not_checked_rate_limit", result.http_status, requests)
        try:
            requests += 1
            response = client.head(url)
            status, content = response.status_code, response.headers.get("Content-Type", "")
            retry_after = response.headers.get("Retry-After")
            if status in {405, 501} or (status in {200, 206} and not content.startswith("image/")):
                requests += 1
                with client.stream("GET", url, headers={"Range": "bytes=0-0"}) as response:
                    status, content = response.status_code, response.headers.get("Content-Type", "")
                    retry_after = response.headers.get("Retry-After")
            if status in {200, 206} and content.lower().startswith("image/"):
                return ImageCheck("available", status, requests)
            if status in {404, 410}:
                return ImageCheck("missing", status, requests)
            if status == 429:
                rate_limit.defer(retry_delay(retry_after, 2 ** attempt))
                result = ImageCheck("rate_limited", status, requests)
                continue
            result = ImageCheck("server_error" if status >= 500 else "inconclusive_http", status, requests)
            if status < 500 and status != 408:
                return result
        except httpx.TimeoutException:
            result = ImageCheck("timeout", requests=requests)
        except httpx.RequestError:
            result = ImageCheck("network_error", requests=requests)
        if attempt + 1 < ATTEMPTS:
            time.sleep(0.5 * 2 ** attempt)
    return result


def replacements(client: httpx.Client, tmdb: int, kind: str, key: str, rate_limit: RateLimit) -> list[str]:
    """Find alternative file paths from the movie images endpoint using an optional API key."""
    url = f"https://api.themoviedb.org/3/movie/{tmdb}/images"
    for attempt in range(ATTEMPTS):
        if not rate_limit.wait():
            return []
        try:
            response = client.get(url, params={"api_key": key})
            if response.status_code == 429:
                rate_limit.defer(retry_delay(response.headers.get("Retry-After"), 2 ** attempt))
                continue
            if response.status_code < 500:
                if response.is_success:
                    records = response.json().get(f"{kind}s", [])
                    return [value for item in records[:6] if (value := image_url(item["file_path"], SIZES[kind]))]
                return []
        except (httpx.RequestError, ValueError, TypeError, AttributeError, KeyError):
            pass
        if attempt + 1 < ATTEMPTS:
            time.sleep(0.5 * 2 ** attempt)
    return []


class ImageValidator:
    """Cache conclusive responses and record local changes without filtering on transient errors."""

    def __init__(self, cache_path: Path, report, *, transport: httpx.BaseTransport | None = None) -> None:
        self.connection = sqlite3.connect(cache_path)
        self.connection.execute("CREATE TABLE IF NOT EXISTS image_checks (url TEXT PRIMARY KEY, status TEXT, "
                                "http_status INTEGER, checked_at REAL)")
        self.client = httpx.Client(timeout=httpx.Timeout(5), limits=httpx.Limits(max_connections=WORKERS),
                                   follow_redirects=False, transport=transport)
        self.executor = ThreadPoolExecutor(max_workers=WORKERS)
        self.rate_limit = RateLimit()
        self.writer = csv.writer(report) if report is not None else None
        if self.writer is not None:
            self.writer.writerow(IMAGE_REPORT_HEADER)
        self.api_key = os.environ.get("TMDB_API_KEY")
        self.results: dict[str, ImageCheck] = {}

    def __enter__(self) -> "ImageValidator":
        return self

    def __exit__(self, *args) -> None:
        self.executor.shutdown(wait=True)
        self.client.close()
        self.connection.close()

    def check(self, urls: list[str]) -> None:
        pending = {}
        for url in dict.fromkeys(urls):
            if url in self.results:
                continue
            cached = self.connection.execute(
                "SELECT status, http_status FROM image_checks WHERE url=? AND checked_at>=?",
                (url, time.time() - CACHE_SECONDS),
            ).fetchone()
            if cached:
                self.results[url] = ImageCheck(*cached, cached=True)
            else:
                pending[url] = self.executor.submit(check_url, self.client, url, self.rate_limit)
        for url, future in pending.items():
            result = future.result()
            self.results[url] = result
            if result.status in {"available", "missing"}:
                self.connection.execute("INSERT OR REPLACE INTO image_checks VALUES (?, ?, ?, ?)",
                                        (url, result.status, result.http_status, time.time()))
                self.connection.commit()

    def validate(self, candidates: list[Candidate], require_backdrop: bool) -> None:
        for start in range(0, len(candidates), 32):
            group = candidates[start:start + 32]
            urls = [candidate.movie[f"{kind}_url"] for candidate in group for kind in SIZES
                    if candidate.movie[f"{kind}_url"]]
            self.check(urls)
            for candidate in group:
                self.update_candidate(candidate, require_backdrop)
            if start and start % 1024 == 0:
                LOG.info("Image checks processed for %s movie records", start)

    def update_candidate(self, candidate: Candidate, require_backdrop: bool) -> None:
        movie = candidate.movie
        for kind in SIZES:
            field = f"{kind}_url"
            url = movie[field]
            if not url:
                continue
            result = self.results[url]
            selected = None
            if result.status == "missing":
                if self.api_key:
                    for replacement in replacements(self.client, movie["tmdb_id"], kind, self.api_key, self.rate_limit):
                        if replacement == url:
                            continue
                        self.check([replacement])
                        if self.results[replacement].status == "available":
                            selected = replacement
                            break
                movie[field] = selected
                candidate.corrections[f"{kind}_url:" + ("restored_from_tmdb" if selected else "confirmed_missing_to_null")] = 1
                if not selected and kind == "poster":
                    candidate.image_exclusion = "poster_confirmed_missing"
                elif not selected and require_backdrop:
                    candidate.image_exclusion = candidate.image_exclusion or "backdrop_confirmed_missing"
                candidate.refresh_quality()
            if self.writer is not None:
                self.writer.writerow((f"tmdb:{movie['tmdb_id']}", kind, url, result.status, result.http_status,
                                      result.requests, result.cached, selected, "available" if selected else None))
