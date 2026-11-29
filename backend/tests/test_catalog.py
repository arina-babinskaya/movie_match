from io import BytesIO

import pyarrow as pa
import pyarrow.parquet as pq

from app.catalog import cache_images
from app.catalog.media import cache_key, cached_url


def test_cache_lookup_and_host_allowlist(tmp_path):
    url = "https://image.tmdb.org/t/p/w500/image.jpg"
    assert cache_images.allowed(url)
    assert not cache_images.allowed("https://image.tmdb.org.example/t/p/w500/image.jpg")
    assert cached_url(url, tmp_path) is None
    filename = cache_key(url) + cache_images.extension(b"\xff\xd8\xfffixture")
    (tmp_path / filename).touch()
    assert cached_url(url, tmp_path) == f"/media/{filename}"


def test_download_writes_recognized_image_to_cache(tmp_path):
    url = "https://image.tmdb.org/t/p/w500/fixture.png"
    content = b"\x89PNG\r\n\x1a\nfixture"

    class Opener:
        def open(self, request, timeout):
            assert request.full_url == url and timeout > 0
            return BytesIO(content)

    cache_images.download(Opener(), url, tmp_path)
    files = list(tmp_path.iterdir())
    assert len(files) == 1
    assert files[0].read_bytes() == content
    assert cached_url(url, tmp_path) == "/media/" + files[0].name


def test_cache_cli_reads_parquet_and_respects_limit(tmp_path, monkeypatch):
    url = "https://image.tmdb.org/t/p/w500/fixture.jpg"
    path = tmp_path / "catalog.parquet"
    pq.write_table(pa.Table.from_pylist([
        dict(external_id="tmdb:1", poster_url=url + "0", backdrop_url=None),
        dict(external_id="tmdb:2", poster_url=url, backdrop_url=url + "2"),
    ]), path)
    target = tmp_path / "images"
    calls = []
    monkeypatch.setattr(cache_images, "download", lambda opener, source, directory: calls.append((source, directory)))
    monkeypatch.setattr("sys.argv", ["cache_images", str(path), "--directory", str(target), "--limit", "1", "--external-id", "tmdb:movie:2"])
    cache_images.main()
    assert calls == [(url, target)]
