"""Import the six official competition files from a supplied directory or ZIP."""

import argparse
import hashlib
import json
import os
import tempfile
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile


def expected():
    manifest = json.loads(Path("release-inputs.json").read_bytes())
    names = [
        "restaurants.json",
        "restaurants.csv",
        "dishes.json",
        "dishes.csv",
        "intents.json",
        "README.md",
    ]
    return {name: manifest["data/" + name] for name in names}


def check(directory):
    return all(
        (directory / n).is_file()
        and not (directory / n).is_symlink()
        and hashlib.sha256((directory / n).read_bytes()).hexdigest() == h
        for n, h in expected().items()
    )


def install(source, directory=Path("data")):
    if directory.is_symlink():
        raise ValueError("Unexpected catalogue path")
    if source.is_dir():
        folder = source / "data" if (source / "data").is_dir() else source
        files = {n: (folder / n).read_bytes() for n in expected()}
    else:
        with ZipFile(source) as archive:
            files = {}
            for name, digest in expected().items():
                candidates = [
                    m
                    for m in archive.infolist()
                    if m.filename.split("/")[-1] == name and m.file_size < 12_000_000
                ]
                for m in candidates:
                    content = archive.read(m)
                    if hashlib.sha256(content).hexdigest() == digest:
                        files[name] = content
                        break
    for name, digest in expected().items():
        if name not in files or hashlib.sha256(files[name]).hexdigest() != digest:
            raise ValueError("Original data hashes required")
        path = directory / name
        if path.is_symlink() or path.exists() and path.read_bytes() != files[name]:
            raise ValueError("Refusing to overwrite a different file")
    directory.mkdir(exist_ok=True)
    for name, content in files.items():
        path = directory / name
        if not path.exists():
            with path.open("xb") as f:
                f.write(content)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--source", type=Path)
    group.add_argument(
        "--official-download",
        action="store_true",
        help="Use organizer-approved public TWIGGY_DATASET_URL",
    )
    args = parser.parse_args()
    try:
        if args.official_download:
            url = os.getenv("TWIGGY_DATASET_URL", "")
            dest = urlsplit(url)
            if (
                dest.scheme != "https"
                or not dest.hostname
                or dest.username
                or dest.password
                or dest.query
                or dest.fragment
            ):
                raise ValueError
            with tempfile.TemporaryDirectory() as tmp:
                archive = Path(tmp) / "official.zip"
                with urllib.request.urlopen(url, timeout=35) as response:
                    if urlsplit(response.url).scheme != "https":
                        raise ValueError
                    data = response.read(32_000_001)
                    if len(data) > 32_000_000:
                        raise ValueError
                    archive.write_bytes(data)
                install(archive)
        elif args.source:
            install(args.source)
        if not check(Path("data")):
            raise ValueError
    except Exception:
        raise SystemExit(
            "Missing or invalid official catalogue. Provide the original dataset directory or archive. No replacement data is accepted."
        ) from None
    print("Six original catalogue hashes verified")


if __name__ == "__main__":
    main()
