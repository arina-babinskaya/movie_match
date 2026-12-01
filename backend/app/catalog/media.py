import re
from collections.abc import Callable
from functools import lru_cache, partial
from hashlib import sha256
from os import scandir
from pathlib import Path

from app.api import API_PREFIX

EXTENSIONS = (".jpg", ".png", ".webp", ".avif")
CACHE_NAME = re.compile(r"[a-f0-9]{64}\.(?:jpg|png|webp|avif)")


def cache_key(url: str) -> str:
    return sha256(url.encode()).hexdigest()


def cached_url(url: str | None, directory: Path | None) -> str | None:
    if directory is None:
        return None
    return _find_url(url, lambda filename: (directory / filename).is_file())


def _find_url(url: str | None, exists: Callable[[str], bool]) -> str | None:
    if not url:
        return None
    key = cache_key(url)
    for extension in EXTENSIONS:
        filename = key + extension
        if exists(filename):
            return f"{API_PREFIX}/media/{filename}"
    return None


@lru_cache(maxsize=4)
def _cached_files(directory: Path, modified_at: int) -> frozenset[str]:
    # The directory timestamp invalidates the snapshot when a cached file is moved in or out.
    with scandir(directory) as entries:
        return frozenset(entry.name for entry in entries if CACHE_NAME.fullmatch(entry.name) and entry.is_file())


def image_cache_lookup(directory: Path | None) -> Callable[[str | None], str | None]:
    if directory is not None:
        try:
            files = _cached_files(directory, directory.stat().st_mtime_ns)
            if files:
                return partial(_find_url, exists=files.__contains__)
        except (FileNotFoundError, NotADirectoryError):
            pass
    return lambda _: None
