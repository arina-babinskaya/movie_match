import re
from hashlib import sha256
from pathlib import Path

EXTENSIONS = (".jpg", ".png", ".webp", ".avif")
CACHE_NAME = re.compile(r"[a-f0-9]{64}\.(?:jpg|png|webp|avif)")


def cache_key(url: str) -> str:
    return sha256(url.encode()).hexdigest()


def cached_url(url: str | None, directory: Path | None) -> str | None:
    if not url or directory is None:
        return None
    key = cache_key(url)
    for extension in EXTENSIONS:
        filename = key + extension
        if (directory / filename).is_file():
            return "/media/" + filename
    return None
