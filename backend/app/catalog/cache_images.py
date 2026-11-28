"""Fetch a bounded set of TMDB images into the local cache. Existing files are reused."""
import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.catalog.identity import canonical_external_id
from app.catalog.media import cache_key, cached_url
from app.catalog.prepare import PreparedMovie

MAX_BYTES = 8 * 1024 * 1024


def allowed(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc == "image.tmdb.org" and parts.path.startswith("/t/p/")


class TMDBRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise ValueError("TMDB redirect leaves the allowed host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def extension(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    if data[4:12] in {b"ftypavif", b"ftypavis"}:
        return ".avif"
    raise ValueError("Unsupported image file")


def download(opener, url: str, directory: Path) -> None:
    request = Request(url, headers={"User-Agent": "MovieMatch-local/1.0"})
    with opener.open(request, timeout=12) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Image exceeds cache size limit")
    suffix = extension(data)
    with NamedTemporaryFile(dir=directory, delete=False) as output:
        temp = Path(output.name)
        try:
            output.write(data)
        except BaseException:
            output.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        temp.chmod(0o644)
        temp.replace(directory / (cache_key(url) + suffix))
    finally:
        temp.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalogue", type=Path)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=30, help="Maximum missing files to attempt this run")
    parser.add_argument("--external-id", action="append", help="Optional catalogue IDs to cache")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    try:
        selected = {canonical_external_id(identifier) for identifier in args.external_id or []}
    except ValueError as error:
        parser.error(str(error))
    args.directory.mkdir(parents=True, exist_ok=True)
    attempted: set[str] = set()
    saved = 0
    opener = build_opener(TMDBRedirects())
    with args.catalogue.open(encoding="utf-8") as stream:
        for line in stream:
            if len(attempted) >= args.limit:
                break
            movie = PreparedMovie.model_validate_json(line)
            if selected and canonical_external_id(movie.external_id) not in selected:
                continue
            for url in (movie.poster_url, movie.backdrop_url):
                if len(attempted) >= args.limit:
                    break
                if not url or url in attempted or not allowed(url) or cached_url(url, args.directory):
                    continue
                attempted.add(url)
                try:
                    download(opener, url, args.directory)
                except (OSError, ValueError) as error:
                    print(f"Skipped {url}: {error}")
                else:
                    saved += 1
    print(f"Cached {saved}/{len(attempted)} attempted images")


if __name__ == "__main__":
    main()
