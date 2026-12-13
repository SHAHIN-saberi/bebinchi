#!/usr/bin/env python3
"""Download the training data and put it where the wizard expects it.

    python scripts/fetch_data.py --list
    python scripts/fetch_data.py --set ml-latest-small

Two things make this more than a `curl`:

**It is resumable and verifiable.** MovieLens 25M is 250 MB, and a dropped
connection halfway through is the normal case on a slow link. The download
goes to a `.part` file and continues from the byte it reached; the finished
file is checked against the `Content-Length` the server promised before it
is unpacked, because a truncated zip fails much later with an error that
does not mention the download.

**It writes to the paths the training steps read.** `dev_up` looks for
`data/raw/ml-25m/ratings.csv`; a file sitting in `Downloads` is not found,
and the wizard then prompts for a path and looks like it forgot.
"""

from __future__ import annotations

import argparse
import json
import shutil
import ssl
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEST_ROOT = ROOT / "data" / "raw"

# The two sizes MovieLens publishes, and what each one costs.
#
# `ml-latest-small` is the right default for a first run: 100k ratings over
# 9k films, a few seconds to train, and the pipeline is identical. `ml-25m`
# is what the specification targets (C-455) and is a 250 MB download; it is
# offered, not assumed.
DATASETS = {
    "ml-latest-small": {
        "url": "https://files.grouplens.org/datasets/movielens/ml-latest-small.zip",
        "approx_mb": 1,
        "ratings": "100k",
        "titles": "9k",
        "what": "small sample, trains in seconds, same pipeline",
    },
    "ml-25m": {
        "url": "https://files.grouplens.org/datasets/movielens/ml-25m.zip",
        "approx_mb": 250,
        "ratings": "25M",
        "titles": "62k",
        "what": "the size the specification targets; slow on a thin link",
    },
}

CHUNK = 1024 * 256


def say(message: str = "") -> None:
    print(message, flush=True)


def human_bytes(count: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if count < 1024 or unit == "GB":
            return f"{count:.1f} {unit}" if unit != "B" else f"{int(count)} B"
        count /= 1024
    return f"{count:.1f} GB"


def describe(key: str) -> str:
    spec = DATASETS[key]
    return (
        f"{key:<16} {spec['ratings']:>5} ratings  {spec['titles']:>5} titles  "
        f"~{spec['approx_mb']} MB  {spec['what']}"
    )


def downloaded_size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0


def download(url: str, target: Path, ssl_context: ssl.SSLContext | None = None) -> None:
    """Fetch `url` to `target`, resuming a partial `.part` file.

    The server is asked for the byte range after what is already on disk.
    A mirror that ignores `Range` answers 200 with the whole body, which is
    what `Content-Range` is checked for below: appending in that case would
    produce a corrupt file, so the partial file is discarded and the
    download restarts from zero.
    """
    part = target.with_suffix(target.suffix + ".part")
    start = downloaded_size(part)

    headers = {}
    if start:
        headers["Range"] = f"bytes={start}-"
        say(f"  resuming at {human_bytes(start)}")

    request = urllib.request.Request(url, headers=headers)
    try:
        # Keep urllib's normal system trust store unless an operator explicitly
        # supplies the CA certificate used by a TLS-inspecting proxy.
        if ssl_context is None:
            response = urllib.request.urlopen(request, timeout=60)
        else:
            response = urllib.request.urlopen(request, timeout=60, context=ssl_context)
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and start:
            # "Range Not Satisfiable": the part file is already the whole
            # object, which happens when a previous run finished the body but
            # died before the rename. Treat it as complete.
            say("  the partial file is already complete")
            part.replace(target)
            return
        raise

    with response:
        resumed = response.status == 206
        if start and not resumed:
            # The server ignored the range and is sending everything.
            say("  the server does not support resuming; starting over")
            start = 0
            part.unlink(missing_ok=True)

        length = response.headers.get("Content-Length")
        remaining = int(length) if length else 0
        total = start + remaining if remaining else 0

        mode = "ab" if resumed else "wb"
        written = start
        report_every = 4 * 1024 * 1024
        next_report = written + report_every
        with part.open(mode) as handle:
            while True:
                block = response.read(CHUNK)
                if not block:
                    break
                handle.write(block)
                written += len(block)
                if written >= next_report:
                    if total:
                        percent = written * 100 // total
                        say(f"  {human_bytes(written)} / {human_bytes(total)}  ({percent}%)")
                    else:
                        say(f"  {human_bytes(written)}")
                    next_report = written + report_every

    if total and written != total:
        raise RuntimeError(
            f"download stopped at {human_bytes(written)} of {human_bytes(total)}; "
            "run it again to resume"
        )
    part.replace(target)
    say(f"  saved {target.name} ({human_bytes(written)})")


def unpack(archive: Path, dest: Path) -> list[Path]:
    """Extract only the CSVs, into `dest`, flattening the zip's top folder.

    The MovieLens archives wrap everything in one directory named after the
    dataset. Keeping that directory would put `ratings.csv` at
    `data/raw/ml-25m/ml-25m/ratings.csv`, and every training step looks for
    the shallower path.
    """
    extracted: list[Path] = []
    with zipfile.ZipFile(archive) as bundle:
        names = [n for n in bundle.namelist() if n.endswith(".csv")]
        if not names:
            raise RuntimeError(f"{archive.name} contains no CSV files")
        dest.mkdir(parents=True, exist_ok=True)
        for name in names:
            inner = Path(name).name
            target = dest / inner
            with bundle.open(name) as source, target.open("wb") as sink:
                shutil.copyfileobj(source, sink)
            extracted.append(target)
    return extracted


def find_ratings(dest: Path) -> Path | None:
    candidate = dest / "ratings.csv"
    return candidate if candidate.exists() else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Download MovieLens ratings for the training steps.")
    parser.add_argument("--list", action="store_true",
                        help="show the datasets and exit")
    parser.add_argument("--set", metavar="NAME", choices=sorted(DATASETS),
                        help="which dataset to download")
    parser.add_argument("--dest", metavar="DIR",
                        help="destination directory, default data/raw/<name>")
    parser.add_argument("--keep-archive", action="store_true",
                        help="keep the .zip next to the extracted CSV files")
    parser.add_argument("--ca-bundle", metavar="FILE",
                        help="trusted CA PEM bundle for a TLS-inspecting proxy")
    parser.add_argument("--check", action="store_true",
                        help="report what is already on disk and exit")
    args = parser.parse_args(argv)

    if args.list:
        say("Available datasets:")
        for key in DATASETS:
            say("  " + describe(key))
        say("")
        say("The small one is enough to prove the pipeline; the wizard offers")
        say("both and defaults to the small one.")
        return 0

    if args.check:
        found_any = False
        for key in DATASETS:
            dest = Path(args.dest) if args.dest else DEST_ROOT / key
            ratings = find_ratings(dest)
            if ratings:
                found_any = True
                rows = sum(1 for _ in ratings.open("rb")) - 1
                say(f"{key:<16} {ratings}  ({rows} rows)")
        if not found_any:
            # A nonzero code, not just a message: the wizard and any shell
            # chain have to be able to tell "there is data" from "there is
            # none" without parsing English.
            say("No ratings.csv found. Run with --set ml-latest-small.")
            return 1
        return 0

    if not args.set:
        parser.error("pass --set NAME, --list, or --check")

    spec = DATASETS[args.set]
    dest = Path(args.dest) if args.dest else DEST_ROOT / args.set
    dest.mkdir(parents=True, exist_ok=True)

    ratings = find_ratings(dest)
    if ratings:
        say(f"{ratings} already exists; nothing to download.")
        say("Delete it and run again to replace it.")
        return 0

    archive = dest / f"{args.set}.zip"
    say(f"Downloading {args.set} (~{spec['approx_mb']} MB) from {spec['url']}")
    try:
        # create_default_context uses Python's normal system roots, including
        # SSL_CERT_FILE when configured. The explicit flag adds a CA bundle
        # without ever disabling hostname or certificate verification.
        ssl_context = ssl.create_default_context(cafile=args.ca_bundle) if args.ca_bundle else None
        download(spec["url"], archive, ssl_context=ssl_context)
    except (urllib.error.URLError, urllib.error.HTTPError, RuntimeError, OSError) as exc:
        say("")
        say(f"Download failed: {exc}")
        reason = getattr(exc, "reason", None)
        if isinstance(reason, ssl.SSLCertVerificationError) or isinstance(exc, ssl.SSLCertVerificationError):
            say("The server certificate is not trusted by this Python installation.")
            say("If you are behind a TLS-inspecting proxy, ask your administrator for its trusted root CA in PEM format, then run:")
            say(f'  python "{Path(__file__).resolve()}" --set {args.set} --ca-bundle "C:\\path\\to\\proxy-root.pem"')
            say("Alternatively, install that root CA in Windows Trusted Root Certification Authorities or set SSL_CERT_FILE to the PEM bundle.")
            say("Do not disable TLS certificate verification.")
        say("Run the same command again; it resumes from where it stopped.")
        return 1

    say("Extracting the CSV files.")
    try:
        extracted = unpack(archive, dest)
    except (zipfile.BadZipFile, RuntimeError) as exc:
        say(f"Could not unpack: {exc}")
        say("The archive is incomplete. Delete it and run again.")
        return 1

    for path in extracted:
        say(f"  {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")

    if not args.keep_archive:
        archive.unlink(missing_ok=True)
        say("  removed the archive; the CSV files are what the trainers read")

    ratings = find_ratings(dest)
    if not ratings:
        say("")
        say("The archive had no ratings.csv, which means it is not the dataset "
            "this script expects.")
        return 1
    say("")
    say(f"Ready: {ratings}")
    say("The train step finds this path without being asked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
