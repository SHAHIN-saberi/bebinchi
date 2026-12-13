"""The download step behind menu option 1.

`scripts/fetch_data.py` is the only thing in the repository that fetches a
quarter of a gigabyte over a home connection, and the failure it must survive
is an ordinary one: wifi drops at 80%. A downloader that restarts from zero
there turns a five-minute job into an all-evening one, so the resume logic is
tested against a real socket rather than a mocked `urlopen`.

The server below is deliberately a real `http.server` subclass: it is thrown at
`download()` as an actual HTTP endpoint, so header handling, range requests and
the "server ignored my Range" fallback are exercised rather than assumed.
"""

from __future__ import annotations

import http.server
import importlib.util
import ssl
import threading
import urllib.error
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "fetch_data.py"


def load_module():
    spec = importlib.util.spec_from_file_location("fetch_data", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def fd():
    return load_module()


def make_archive(tmp_path: Path, rows: int = 5, top: str = "ml-latest-small") -> Path:
    """A zip shaped like the real one: one top folder holding the CSVs."""
    archive = tmp_path / "source.zip"
    body = "\n".join(f"{i},1,5,1700000000" for i in range(1, rows + 1))
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(f"{top}/ratings.csv", "userId,movieId,rating,timestamp\n" + body + "\n")
        zf.writestr(f"{top}/movies.csv", "movieId,title,genres\n1,Test (2000),Drama\n")
        # Real archives carry a README and a tag genome; neither is a CSV and
        # neither should end up in data/raw.
        zf.writestr(f"{top}/README.html", "<html>licence</html>")
        zf.writestr(f"{top}/tags.csv", "userId,movieId,tag,timestamp\n1,1,noir,1\n")
    return archive


class Server:
    """A real HTTP server with a switchable range behaviour."""

    def __init__(self, payload: bytes, honour_range: bool = True):
        outer = self
        self.payload = payload
        self.honour_range = honour_range
        self.requests: list[str | None] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                outer.requests.append(self.headers.get("Range"))
                data = outer.payload
                rng = self.headers.get("Range")
                if outer.honour_range and rng and rng.startswith("bytes="):
                    start = int(rng[len("bytes="):].split("-")[0])
                    body = data[start:]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/data.zip"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "Server":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def point_at(fd, url: str, root: Path) -> Path:
    fd.ROOT = root
    fd.DEST_ROOT = root / "data" / "raw"
    fd.DATASETS["ml-latest-small"]["url"] = url
    return fd.DEST_ROOT / "ml-latest-small"


# ---------------------------------------------------------------------------
# The catalogue of datasets
# ---------------------------------------------------------------------------


def test_both_datasets_are_offered(fd) -> None:
    assert set(fd.DATASETS) == {"ml-latest-small", "ml-25m"}


def test_the_dataset_urls_are_the_official_ones(fd) -> None:
    for name, info in fd.DATASETS.items():
        assert info["url"].startswith("https://files.grouplens.org/datasets/"), name
        assert info["url"].endswith(".zip"), name


def test_the_listing_names_the_size_so_the_operator_can_choose(fd, capsys) -> None:
    assert fd.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "ml-latest-small" in out and "ml-25m" in out
    assert "250" in out, "the 25M download is not described by size"


# ---------------------------------------------------------------------------
# Downloading and unpacking
# ---------------------------------------------------------------------------


def test_a_download_lands_where_the_trainers_look(fd, tmp_path) -> None:
    archive = make_archive(tmp_path)
    with Server(archive.read_bytes()) as server:
        dest = point_at(fd, server.url, tmp_path / "repo")
        assert fd.main(["--set", "ml-latest-small"]) == 0
    assert (dest / "ratings.csv").is_file()
    assert (dest / "ratings.csv").read_text().startswith("userId,movieId,rating")


def test_the_top_folder_of_the_zip_is_flattened(fd, tmp_path) -> None:
    """The real archive unpacks to `ml-latest-small/ratings.csv`, not `ratings.csv`.

    The trainer reads `data/raw/ml-latest-small/ratings.csv`; leaving the extra
    folder in place would put the file one level too deep.
    """
    archive = make_archive(tmp_path, top="ml-latest-small")
    with Server(archive.read_bytes()) as server:
        dest = point_at(fd, server.url, tmp_path / "repo")
        assert fd.main(["--set", "ml-latest-small"]) == 0
    assert not (dest / "ml-latest-small").exists()


def test_only_the_csv_files_are_kept(fd, tmp_path) -> None:
    archive = make_archive(tmp_path)
    with Server(archive.read_bytes()) as server:
        dest = point_at(fd, server.url, tmp_path / "repo")
        assert fd.main(["--set", "ml-latest-small"]) == 0
    assert not (dest / "README.html").exists()
    assert (dest / "movies.csv").is_file()


def test_the_archive_is_removed_by_default(fd, tmp_path) -> None:
    archive = make_archive(tmp_path)
    with Server(archive.read_bytes()) as server:
        point_at(fd, server.url, tmp_path / "repo")
        assert fd.main(["--set", "ml-latest-small"]) == 0
    assert list((tmp_path / "repo").rglob("*.zip")) == []


def test_keep_archive_leaves_it_for_the_next_run(fd, tmp_path) -> None:
    archive = make_archive(tmp_path)
    with Server(archive.read_bytes()) as server:
        point_at(fd, server.url, tmp_path / "repo")
        assert fd.main(["--set", "ml-latest-small", "--keep-archive"]) == 0
    assert len(list((tmp_path / "repo").rglob("*.zip"))) == 1


def test_download_passes_explicit_tls_context_to_urllib(fd, tmp_path, monkeypatch) -> None:
    context = ssl.create_default_context()
    observed = {}

    def reject_request(request, **kwargs):
        observed.update(kwargs)
        raise urllib.error.URLError("test stop")

    monkeypatch.setattr(fd.urllib.request, "urlopen", reject_request)
    with pytest.raises(urllib.error.URLError):
        fd.download("https://example.invalid/data.zip", tmp_path / "archive.zip", context)
    assert observed["context"] is context


def test_ca_bundle_is_used_without_disabling_certificate_verification(fd, tmp_path, monkeypatch) -> None:
    archive = make_archive(tmp_path)
    context = ssl.create_default_context()
    received = {}

    def fake_download(url, target, ssl_context=None):
        received["context"] = ssl_context
        target.write_bytes(archive.read_bytes())

    monkeypatch.setattr(fd.ssl, "create_default_context", lambda cafile: context)
    monkeypatch.setattr(fd, "download", fake_download)
    dest = point_at(fd, "https://example.invalid/data.zip", tmp_path / "repo")

    assert fd.main(["--set", "ml-latest-small", "--ca-bundle", "proxy-root.pem"]) == 0
    assert received["context"] is context
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert (dest / "ratings.csv").is_file()


def test_certificate_failure_prints_safe_remediation(fd, tmp_path, monkeypatch, capsys) -> None:
    def fail_download(*args, **kwargs):
        raise urllib.error.URLError(ssl.SSLCertVerificationError("untrusted issuer"))

    monkeypatch.setattr(fd, "download", fail_download)
    point_at(fd, "https://example.invalid/data.zip", tmp_path / "repo")

    assert fd.main(["--set", "ml-latest-small"]) == 1
    out = capsys.readouterr().out
    assert "TLS-inspecting proxy" in out
    assert "--ca-bundle" in out
    assert "Do not disable TLS certificate verification" in out


def test_a_second_run_does_not_download_again(fd, tmp_path) -> None:
    archive = make_archive(tmp_path)
    with Server(archive.read_bytes()) as server:
        point_at(fd, server.url, tmp_path / "repo")
        assert fd.main(["--set", "ml-latest-small"]) == 0
        before = len(server.requests)
        assert fd.main(["--set", "ml-latest-small"]) == 0
        assert len(server.requests) == before, "the wizard re-downloaded what it already had"


# ---------------------------------------------------------------------------
# Resume: the reason this file is not `curl -O`
# ---------------------------------------------------------------------------


def test_a_partial_file_resumes_instead_of_restarting(fd, tmp_path) -> None:
    archive = make_archive(tmp_path, rows=200)
    payload = archive.read_bytes()
    target = tmp_path / "repo" / "ml-latest-small.zip"
    target.parent.mkdir(parents=True)
    part = target.with_suffix(".zip.part")
    part.write_bytes(payload[: len(payload) // 2])

    with Server(payload) as server:
        fd.download(server.url, target)

    assert target.read_bytes() == payload
    assert not part.exists()
    assert server.requests == [f"bytes={len(payload) // 2}-"], \
        "the resume did not ask the server for the rest of the file"


def test_a_server_that_ignores_the_range_gives_a_correct_file(fd, tmp_path) -> None:
    """Some mirrors answer 200 to a Range request. The file must still be right."""
    archive = make_archive(tmp_path, rows=200)
    payload = archive.read_bytes()
    target = tmp_path / "repo" / "ml-latest-small.zip"
    target.parent.mkdir(parents=True)
    target.with_suffix(".zip.part").write_bytes(payload[:100])

    with Server(payload, honour_range=False) as server:
        fd.download(server.url, target)

    assert target.read_bytes() == payload
    assert not target.with_suffix(".zip.part").exists()


def test_a_truncated_transfer_is_an_error_not_a_silent_success(fd, tmp_path) -> None:
    """A short file that unpacks to nothing is worse than a loud failure."""
    archive = make_archive(tmp_path)
    payload = archive.read_bytes()
    target = tmp_path / "repo" / "ml-latest-small.zip"
    target.parent.mkdir(parents=True)

    class Liar(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload[:100])

        def log_message(self, *args: object) -> None:
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Liar)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}/data.zip"
        with pytest.raises(Exception):
            fd.download(url, target)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert not target.exists(), "an incomplete download was left where a good file is expected"


# ---------------------------------------------------------------------------
# --check
# ---------------------------------------------------------------------------


def test_check_reports_what_is_missing(fd, tmp_path, capsys) -> None:
    point_at(fd, "http://127.0.0.1:9/none.zip", tmp_path / "repo")
    assert fd.main(["--check"]) == 1
    assert "No ratings.csv" in capsys.readouterr().out


def test_check_counts_the_rows_that_were_downloaded(fd, tmp_path, capsys) -> None:
    archive = make_archive(tmp_path, rows=7)
    with Server(archive.read_bytes()) as server:
        point_at(fd, server.url, tmp_path / "repo")
        assert fd.main(["--set", "ml-latest-small"]) == 0
        capsys.readouterr()
        assert fd.main(["--check"]) == 0
    out = capsys.readouterr().out
    assert "ml-latest-small" in out
    assert "7 rows" in out
