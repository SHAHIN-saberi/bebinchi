from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_movielens.py"


def load_module():
    spec = importlib.util.spec_from_file_location("verify_movielens", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def verifier(tmp_path: Path):
    module = load_module()
    module.DEST_ROOT = tmp_path / "data" / "raw"
    return module


def write_csvs(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "ratings.csv").write_text(
        "userId,movieId,rating,timestamp\n1,10,4.5,1700000000\n", encoding="utf-8"
    )
    (folder / "links.csv").write_text(
        "movieId,imdbId,tmdbId\n10,0000010,20\n", encoding="utf-8"
    )
    (folder / "movies.csv").write_text(
        'movieId,title,genres\n10,"A Film (2000)",Drama\n', encoding="utf-8"
    )


def test_verifies_zip_and_installs_only_required_csvs(verifier, tmp_path: Path, capsys) -> None:
    payload = tmp_path / "payload"
    write_csvs(payload)
    archive = tmp_path / "ml-25m.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for name in ("ratings.csv", "links.csv", "movies.csv"):
            zf.write(payload / name, f"ml-25m/{name}")
        zf.writestr("ml-25m/README.txt", "not installed")

    assert verifier.main([
        "--set", "ml-25m", "--source", str(archive),
    ]) == 0
    destination = verifier.DEST_ROOT / "ml-25m"
    assert {p.name for p in destination.iterdir()} == {"ratings.csv", "links.csv", "movies.csv"}
    assert "ratings.csv: 1 valid rows" in capsys.readouterr().out


def test_verifies_an_extracted_folder(verifier, tmp_path: Path) -> None:
    source = tmp_path / "download" / "ml-latest-small"
    write_csvs(source)
    destination = tmp_path / "installed"
    counts = verifier._copy_and_verify(source, destination)
    assert counts == {"ratings.csv": 1, "links.csv": 1, "movies.csv": 1}
    assert (destination / "links.csv").is_file()


def test_bad_csv_is_rejected_without_installing_any_required_files(verifier, tmp_path: Path) -> None:
    source = tmp_path / "bad"
    write_csvs(source)
    (source / "links.csv").write_text("movieId,imdbId\n10,10\n", encoding="utf-8")
    destination = tmp_path / "installed"

    with pytest.raises(ValueError, match="links.csv is missing columns"):
        verifier._copy_and_verify(source, destination)
    assert not list(destination.glob("*.csv")) if destination.exists() else True


def test_non_half_star_rating_is_rejected(verifier, tmp_path: Path) -> None:
    source = tmp_path / "bad-rating"
    write_csvs(source)
    (source / "ratings.csv").write_text(
        "userId,movieId,rating,timestamp\n1,2,4.25,1\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="half-star"):
        verifier._copy_and_verify(source, tmp_path / "installed")


def test_bad_zip_crc_or_missing_files_fails_closed(verifier, tmp_path: Path) -> None:
    archive = tmp_path / "incomplete.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("ml-25m/ratings.csv", "userId,movieId,rating,timestamp\n1,2,4,1\n")

    assert verifier.main(["--set", "ml-25m", "--source", str(archive)]) == 1
