"""
Download the outside programs a release is built from, each one pinned.

Run from the repo root:
    python installer/fetch_tools.py ffmpeg        # into ffmpeg_bin/, for this OS
    python installer/fetch_tools.py appimagetool  # into ./appimagetool
    python installer/fetch_tools.py --check-age   # is the ffmpeg pin still fresh?

Every file has one address and one SHA-256 (ADR 0007); anything else stops the
build. A pinned ffmpeg gets older each day and nothing else reports that, so
fetching it fails once it passes MAX_FFMPEG_AGE_DAYS. The weekly audit runs
--check-age, which fails NOTICE_DAYS earlier.

To move ffmpeg forward, take BtbN's last build of a month (the daily ones are
deleted after two weeks) and the newest FFmpegBin release, put the new
addresses, dates and digests below, and run the release workflow by hand.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import platform
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from http.client import HTTPException
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parent.parent
MAX_FFMPEG_AGE_DAYS = 120
NOTICE_DAYS = 30
_ATTEMPTS = 3
_TIMEOUT = 60  # seconds, per socket operation

_BTBN = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/"
    "autobuild-2026-12-31-12-43/ffmpeg-n9.1-70-g8012bd6348-"
)
_CANVAS = (
    "https://github.com/Automattic/node-canvas/releases/download/"
    "v3.2.3/canvas-v3.2.3-napi-v7-"
)


@dataclass(frozen=True)
class Pin:
    """One file: where it is, what it must be, and when it was built."""

    url: str
    sha256: str
    built: date | None = None


# Keyed by platform.system(): releases are built for one CPU per OS.
FFMPEG: Mapping[str, Pin] = {
    "Linux": Pin(
        _BTBN + "linux64-gpl-9.1.tar.xz",
        "ccf33a202987e869a76ae369baf12e5d98d4f585086f460f8980ce51e51e9943",
        date(2026, 12, 31),
    ),
    "Windows": Pin(
        _BTBN + "win64-gpl-9.1.zip",
        "ba936c68e91db64e31774f1f01d91d205dbeb9f9832efd32d587ff6d71af009c",
        date(2026, 12, 31),
    ),
    "Darwin": Pin(
        "https://github.com/Tyrrrz/FFmpegBin/releases/download/9.1/"
        "ffmpeg-osx-arm64.zip",
        "e22de2bf6a30b68fbb919f8764a6d3f6648d46be942417f07da9b70d9a7ecadc",
        date(2026, 12, 1),
    ),
}

APPIMAGETOOL = Pin(
    "https://github.com/AppImage/AppImageKit/releases/download/continuous/"
    "appimagetool-x86_64.AppImage",
    "b90f4a8b18967545fda78a445b27680a1642f1ef9488ced28b65398f2be7add2",
)

# The native half of the PO token server's canvas package, keyed by Node's
# platform and CPU names. build_pot_server.py unpacks it instead of letting
# canvas's install script download it unchecked. Same version as in
# bgutil-server.package-lock.json.
CANVAS_VERSION = "3.2.3"
CANVAS: Mapping[str, Pin] = {
    "linux-x64": Pin(
        _CANVAS + "linux-x64.tar.gz",
        "886d1cc270d4caad1d1698ee97532e79c60e992e16fe5f37f2d3bb058f4292b0",
    ),
    "linux-arm64": Pin(
        _CANVAS + "linux-arm64.tar.gz",
        "ef81f0b1032d52fa5a9c8e4f642cd3f1b6b6b951edaa9c9468b849cb5180f83b",
    ),
    "win32-x64": Pin(
        _CANVAS + "win32-x64.tar.gz",
        "ba953cc8c38303ab94cc83461c7561506a5a3af37d6c678de4a47914d2d0bb48",
    ),
    "darwin-arm64": Pin(
        _CANVAS + "darwin-arm64.tar.gz",
        "38c296c9d81c05598db849fb8103543d6649fec7246c35197d9be8199c75116f",
    ),
    "darwin-x64": Pin(
        _CANVAS + "darwin-x64.tar.gz",
        "74a549f88cc570042951a77cb7baec4661d08b2d79ccff08352a5e8d4a7c86d9",
    ),
}


def checked(data: bytes, pin: Pin) -> bytes:
    """Return data if it is the pinned file, else stop the build."""
    digest = hashlib.sha256(data).hexdigest()
    if digest != pin.sha256:
        sys.exit(f"{pin.url}\n  has SHA-256 {digest}\n  expected    {pin.sha256}")
    return data


def download(pin: Pin) -> bytes:
    """Fetch a pinned file and check it."""
    for attempt in range(1, _ATTEMPTS + 1):
        print(f"  downloading {pin.url}")
        try:
            with urllib.request.urlopen(pin.url, timeout=_TIMEOUT) as response:
                return checked(response.read(), pin)
        except (OSError, HTTPException) as error:
            print(f"  attempt {attempt} of {_ATTEMPTS} failed: {error}")
            time.sleep(attempt)
    sys.exit(f"could not download {pin.url}")


def too_old(pin: Pin, today: date) -> str | None:
    """Why this pin may no longer be used, or None while it is fresh."""
    if pin.built is None:
        return None
    age = (today - pin.built).days
    if age <= MAX_FFMPEG_AGE_DAYS:
        return None
    return f"built {pin.built}, {age} days ago (limit {MAX_FFMPEG_AGE_DAYS}): {pin.url}"


def check_age(today: date) -> None:
    """Stop if any pinned ffmpeg has passed the age limit."""
    problems = [text for pin in FFMPEG.values() if (text := too_old(pin, today))]
    if problems:
        sys.exit(
            "pin a newer ffmpeg in installer/fetch_tools.py:\n" + "\n".join(problems)
        )


def extract_programs(archive: bytes, names: tuple[str, ...], into: Path) -> None:
    """Write the named programs from a zip or tar archive into a folder.

    Only the file name inside the archive is used, never its path, so an
    archive can't write anywhere else.
    """
    found: dict[str, bytes] = {}
    if zipfile.is_zipfile(io.BytesIO(archive)):
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            for member in bundle.namelist():
                if PurePosixPath(member).name in names:
                    found[PurePosixPath(member).name] = bundle.read(member)
    else:
        with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
            for entry in bundle:
                name = PurePosixPath(entry.name).name
                if name in names and (content := bundle.extractfile(entry)):
                    found[name] = content.read()
    missing = [name for name in names if name not in found]
    if missing:
        sys.exit(f"not in the archive: {', '.join(missing)}")
    into.mkdir(parents=True, exist_ok=True)
    for name, content_bytes in found.items():
        (into / name).write_bytes(content_bytes)
        (into / name).chmod(0o755)


def fetch_ffmpeg(system: str, into: Path, today: date) -> None:
    """Put this OS's pinned ffmpeg and ffprobe into a folder."""
    check_age(today)
    suffix = ".exe" if system == "Windows" else ""
    names = (f"ffmpeg{suffix}", f"ffprobe{suffix}")
    extract_programs(download(FFMPEG[system]), names, into)
    for name in names:
        # Also proves that the program starts on the machine that ships it.
        result = subprocess.run(
            [str(into / name), "-version"], check=True, capture_output=True, text=True
        )
        print(f"  {result.stdout.splitlines()[0]}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch pinned build tools.")
    parser.add_argument("tool", nargs="?", choices=["ffmpeg", "appimagetool"])
    parser.add_argument("--check-age", action="store_true")
    args = parser.parse_args()
    if args.check_age:
        check_age(date.today() + timedelta(days=NOTICE_DAYS))
    elif args.tool == "ffmpeg":
        fetch_ffmpeg(platform.system(), REPO_ROOT / "ffmpeg_bin", date.today())
    elif args.tool == "appimagetool":
        target = REPO_ROOT / "appimagetool"
        target.write_bytes(download(APPIMAGETOOL))
        target.chmod(0o755)
    else:
        parser.error("name a tool, or pass --check-age")


if __name__ == "__main__":
    main()
