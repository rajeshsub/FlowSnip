"""
Keep yt-dlp current by side-loading newer releases (ADR 0005).

The newest yt-dlp wheel is downloaded from PyPI, checked against the SHA-256
digest PyPI publishes for it, unpacked into a per-user data folder and put
ahead of the bundled copy on sys.path. This works the same in packaged
(PyInstaller) builds and in source runs.

Pure logic module - no GUI imports. The public functions never raise.

Layout of data_dir():

    <version>/yt_dlp/...            an installed copy
    <version>/<name>.dist-info/...  its metadata
    <version>/.flowsnip-complete    written last; a copy without it is ignored
    <version>.bad                   that release failed to load here; skip it
    .staging-*/                     an install in progress (or a crashed one)
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from http.client import HTTPMessage
from pathlib import Path
from typing import IO, Any, Callable

_PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"
_WHEEL_SUFFIX = "-py3-none-any.whl"
_TIMEOUT = 15.0  # seconds, per socket operation
_TOTAL_TIMEOUT = 180.0  # seconds, per request overall
_CHUNK = 64 * 1024
_MAX_INDEX_BYTES = 20 * 1024 * 1024
_MAX_WHEEL_BYTES = 50 * 1024 * 1024
_MAX_UNPACKED_BYTES = 300 * 1024 * 1024
_MARKER = ".flowsnip-complete"
_BAD_SUFFIX = ".bad"
_STAGING_PREFIX = ".staging-"
_STAGING_MAX_AGE = 3600.0  # seconds before an abandoned staging folder is removed
_UNKNOWN = "unknown"
_SYMLINK_TYPE = 0o120000
_FILE_TYPE_MASK = 0o170000

_LOADED = "loaded"
_REJECTED = "rejected"
_NOT_OURS = "not_ours"

Version = tuple[int, ...]
Fetch = Callable[[str, int], bytes]

_lock = threading.Lock()
_bundled: str | None = None
_active_dir: Path | None = None


@dataclass(frozen=True)
class UpdateResult:
    """Outcome of update()."""

    status: str  # "up_to_date" | "updated" | "failed"
    version: str  # the version now installed/active (the current one when failed)
    active_now: bool  # False means the new copy is used from the next start
    detail: str  # short human-readable reason on failure, else ""


class _UpdateError(Exception):
    """An expected failure; its message is safe to show to the user."""


class _TooLarge(_UpdateError):
    """A response exceeded its size cap."""


# ---------------------------------------------------------------------------
# Locations and versions
# ---------------------------------------------------------------------------


def data_dir() -> Path:
    """Per-user folder that holds side-loaded yt-dlp copies."""
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        return base / "FlowSnip" / "yt-dlp"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "FlowSnip" / "yt-dlp"
    xdg = os.environ.get("XDG_DATA_HOME", "")
    base = Path(xdg) if os.path.isabs(xdg) else Path.home() / ".local" / "share"
    return base / "flowsnip" / "yt-dlp"


def _parse_version(text: object) -> Version | None:
    """Turn "2026.12.06" (or "2026.12.6", or a 4-part nightly) into a tuple.

    Returns None for anything else, including pre-release suffixes, so such
    strings can never name a folder or win a comparison.
    """
    if not isinstance(text, str):
        return None
    pieces = text.strip().removeprefix("v").split(".")
    if len(pieces) < 3 or not all(p.isascii() and p.isdigit() for p in pieces):
        return None
    numbers = [int(p) for p in pieces]
    while len(numbers) > 3 and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


def _format_version(version: Version) -> str:
    """The way yt-dlp writes its own version: month and day zero-padded."""
    year, month, day, *rest = version
    return ".".join([str(year), f"{month:02d}", f"{day:02d}", *map(str, rest)])


def _read_installed_version() -> str:
    """Read yt_dlp/version.py from wherever `import yt_dlp` would find it.

    Importing yt_dlp.version would import the whole package and so fix which
    copy is in use; running just the version file's code avoids that. It
    works for source files and for PyInstaller's archive alike.
    """
    spec = importlib.util.find_spec("yt_dlp")
    locations = getattr(spec, "submodule_search_locations", None)
    sub = importlib.machinery.PathFinder.find_spec(
        "yt_dlp.version", list(locations or ())
    )
    loader: Any = getattr(sub, "loader", None)
    namespace: dict[str, Any] = {}
    exec(loader.get_code("yt_dlp.version"), namespace)
    return str(namespace["__version__"])


def _bundled_version() -> str:
    """Version of the yt-dlp shipped with FlowSnip (or installed beside it).

    Cached on first use, which is always before a side-loaded copy goes on
    sys.path, so it keeps meaning "the copy FlowSnip came with".
    """
    global _bundled
    if _bundled is None:
        try:
            _bundled = _read_installed_version()
        except Exception:
            _bundled = _UNKNOWN
    return _bundled


def _ytdlp_imported() -> bool:
    return "yt_dlp" in sys.modules


def current_version() -> str:
    """Version of the yt-dlp that is (or will be) imported."""
    module = sys.modules.get("yt_dlp.version")
    if module is not None:
        return str(getattr(module, "__version__", _UNKNOWN))
    return _bundled_version()


# ---------------------------------------------------------------------------
# Activation
# ---------------------------------------------------------------------------


def _is_complete(path: Path) -> bool:
    return (path / _MARKER).is_file()


def _bad_marker(path: Path) -> Path:
    return path.with_name(path.name + _BAD_SUFFIX)


def _candidates(root: Path) -> list[tuple[Version, Path]]:
    """Complete, non-quarantined copies in root, newest first."""
    if not root.is_dir():
        return []
    found = []
    for entry in root.iterdir():
        version = _parse_version(entry.name)
        if version and _is_complete(entry) and not _bad_marker(entry).exists():
            found.append((version, entry))
    return sorted(found, reverse=True)


def _is_inside(file: object, folder: Path) -> bool:
    return isinstance(file, str) and Path(file).resolve().is_relative_to(
        folder.resolve()
    )


def _forget_ytdlp_modules() -> None:
    for name in list(sys.modules):
        if name == "yt_dlp" or name.startswith(("yt_dlp.", "yt_dlp_plugins")):
            del sys.modules[name]


def _load(path: Path, version: Version) -> str:
    """Put path first on sys.path and prove that yt_dlp imports from it.

    Returns _LOADED on success. Otherwise sys.path is restored and the result
    is _REJECTED (the copy is broken; its half-imported modules are purged) or
    _NOT_OURS (a different yt_dlp got imported instead, for example by another
    thread a moment earlier; that one is left alone).
    """
    global _active_dir
    entry = str(path)
    sys.path.insert(0, entry)
    importlib.invalidate_caches()
    ours = True
    try:
        module = importlib.import_module("yt_dlp.version")
        ours = _is_inside(getattr(module, "__file__", None), path)
        loaded = ours and _parse_version(module.__version__) == version
    except Exception:
        loaded = False
    if loaded:
        _active_dir = path
        return _LOADED
    sys.path.remove(entry)
    if ours:
        _forget_ytdlp_modules()
    importlib.invalidate_caches()
    return _REJECTED if ours else _NOT_OURS


def _quarantine(path: Path) -> None:
    """Mark a copy as unusable on this build and delete it."""
    with contextlib.suppress(OSError):
        _bad_marker(path).write_text("")
    with contextlib.suppress(OSError):
        (path / _MARKER).unlink()
    shutil.rmtree(path, ignore_errors=True)


def _prune(root: Path, bundled: Version, now: float) -> None:
    """Delete what is no longer needed from root.

    Kept: the two newest usable copies newer than the bundled yt-dlp (the one
    in use or due to be used, plus one to fall back on), the copy in use by
    this process, recent staging folders (another FlowSnip may be mid-install)
    and quarantine markers for releases newer than the bundled one.
    """
    if not root.is_dir():
        return
    usable = [path for version, path in _candidates(root) if version > bundled]
    keep = {*usable[:2], _active_dir}
    for entry in root.iterdir():
        if entry in keep:
            continue
        if entry.name.startswith(_STAGING_PREFIX):
            with contextlib.suppress(OSError):
                if now - entry.stat().st_mtime > _STAGING_MAX_AGE:
                    shutil.rmtree(entry, ignore_errors=True)
        elif entry.is_dir():
            shutil.rmtree(entry, ignore_errors=True)
        elif entry.name.endswith(_BAD_SUFFIX):
            version = _parse_version(entry.name.removesuffix(_BAD_SUFFIX))
            if version is None or version <= bundled:
                with contextlib.suppress(OSError):
                    entry.unlink()


def _activate() -> str | None:
    if _ytdlp_imported():
        return None
    bundled = _parse_version(_bundled_version())
    if bundled is None:
        return None
    root = data_dir()
    activated = None
    for version, path in _candidates(root):
        if version <= bundled:
            break
        if _load(path, version) == _LOADED:
            activated = current_version()
            break
        _quarantine(path)
    _prune(root, bundled, time.time())
    return activated


def activate() -> str | None:
    """Make the newest valid side-loaded yt-dlp the one `import yt_dlp` finds.

    Call once, before anything imports yt_dlp. Returns the activated version,
    or None when the bundled copy stays in use. A copy that fails to import is
    quarantined and the next newest one is tried.
    """
    try:
        with _lock:
            return _activate()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow redirects only when they stay on HTTPS."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        if not newurl.lower().startswith("https://"):
            raise urllib.error.URLError("redirect away from HTTPS refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_HttpsOnlyRedirectHandler)


def _http_get(
    url: str, limit: int, clock: Callable[[], float] = time.monotonic
) -> bytes:
    """Fetch url over HTTPS, refusing bodies larger than limit bytes."""
    if not url.lower().startswith("https://"):
        raise _UpdateError("refusing a download that is not HTTPS")
    too_large = _TooLarge(f"download is larger than {limit // (1024 * 1024)} MB")
    request = urllib.request.Request(url, headers={"User-Agent": "FlowSnip"})
    started = clock()
    with _OPENER.open(request, timeout=_TIMEOUT) as response:
        declared = str(response.headers.get("Content-Length", ""))
        if declared.isdigit() and int(declared) > limit:
            raise too_large
        body = bytearray()
        while chunk := response.read(_CHUNK):
            body += chunk
            if len(body) > limit:
                raise too_large
            if clock() - started > _TOTAL_TIMEOUT:
                raise TimeoutError("download took too long")
    return bytes(body)


def _needed_python(requires_python: object) -> tuple[int, int] | None:
    """The minimum (major, minor) a release asks for, if this Python is older."""
    for major, minor in re.findall(r">=\s*(\d+)\.(\d+)", str(requires_python or "")):
        if (int(major), int(minor)) > sys.version_info[:2]:
            return int(major), int(minor)
    return None


def _usable_wheel(entry: object) -> tuple[str, str] | None:
    """(url, sha256) if entry describes a pure-Python wheel we can verify."""
    if not isinstance(entry, dict):
        return None
    url = entry.get("url")
    digests = entry.get("digests")
    sha256 = digests.get("sha256") if isinstance(digests, dict) else None
    size = entry.get("size")
    if (
        entry.get("packagetype") == "bdist_wheel"
        and str(entry.get("filename", "")).endswith(_WHEEL_SUFFIX)
        and not entry.get("yanked")
        and isinstance(url, str)
        and url.lower().startswith("https://")
        and isinstance(sha256, str)
        and re.fullmatch(r"[0-9a-f]{64}", sha256)
        and not (isinstance(size, int) and size > _MAX_WHEEL_BYTES)
    ):
        return url, sha256
    return None


def _latest_release(body: bytes) -> tuple[Version, list[Any]]:
    """Pull the latest version and its file list out of PyPI's JSON."""
    malformed = _UpdateError("unexpected response from PyPI")
    try:
        data = json.loads(body.decode("utf-8"))
    except ValueError:
        raise malformed from None
    info = data.get("info") if isinstance(data, dict) else None
    version = _parse_version(info.get("version")) if isinstance(info, dict) else None
    files = data.get("urls") if isinstance(data, dict) else None
    if version is None or not isinstance(files, list):
        raise malformed
    return version, files


def _pick_wheel(files: list[Any]) -> tuple[str, str]:
    for entry in files:
        wheel = _usable_wheel(entry)
        if wheel is None:
            continue
        needed = _needed_python(entry.get("requires_python"))
        if needed is not None:
            raise _UpdateError(
                f"the latest yt-dlp needs Python {needed[0]}.{needed[1]} or newer"
            )
        return wheel
    raise _UpdateError("no suitable wheel in the latest yt-dlp release")


# ---------------------------------------------------------------------------
# Installation
# ---------------------------------------------------------------------------


def _wanted_members(archive: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, Path]]:
    """Validate every entry; return the files to extract with relative paths.

    Any unsafe entry rejects the whole wheel, even one outside the trees that
    get extracted (yt_dlp/ and *.dist-info/).
    """
    wanted = []
    total = 0
    for info in archive.infolist():
        name = info.filename
        parts = name.rstrip("/").split("/")
        if (
            name.startswith("/")
            or "\\" in name
            or ":" in name
            or any(part in ("", ".", "..") for part in parts)
        ):
            raise _UpdateError("wheel contains an unsafe path")
        if (info.external_attr >> 16) & _FILE_TYPE_MASK == _SYMLINK_TYPE:
            raise _UpdateError("wheel contains a symlink")
        top = parts[0]
        if info.is_dir() or not (top == "yt_dlp" or top.endswith(".dist-info")):
            continue
        total += info.file_size
        if total > _MAX_UNPACKED_BYTES:
            raise _UpdateError("wheel unpacks too large")
        wanted.append((info, Path(*parts)))
    return wanted


def _fsync_dir(path: Path) -> None:
    """Flush a directory entry to disk where the platform allows it."""
    with contextlib.suppress(OSError):
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _extract_wheel(wheel: bytes, staging: Path) -> None:
    """Unpack yt_dlp/ and *.dist-info/ from wheel into staging, flushed to disk."""
    try:
        with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
            for info, relative in _wanted_members(archive):
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, open(target, "wb") as sink:
                    shutil.copyfileobj(source, sink)
                    sink.flush()
                    os.fsync(sink.fileno())
    except zipfile.BadZipFile:
        raise _UpdateError("download is not a valid wheel") from None
    for name in ("__init__.py", "version.py"):
        if not (staging / "yt_dlp" / name).is_file():
            raise _UpdateError("wheel has no yt_dlp package")


def _write_marker(path: Path) -> None:
    """Write the completion marker, the last step that makes a copy usable."""
    with open(path / _MARKER, "w", encoding="utf-8") as marker:
        marker.write("{}\n")
        marker.flush()
        os.fsync(marker.fileno())


def _install(wheel: bytes, target: Path) -> None:
    """Unpack wheel beside target, then move it into place in one step.

    A crash at any point leaves either a staging folder or a folder without
    the completion marker; activate() uses neither.
    """
    root = target.parent
    try:
        root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=_STAGING_PREFIX, dir=root))
    except OSError:
        raise _UpdateError("could not install the update") from None
    try:
        _extract_wheel(wheel, staging)
        _write_marker(staging)
        _fsync_dir(staging)
        if not _is_complete(target):
            shutil.rmtree(target, ignore_errors=True)
            os.replace(staging, target)
            _fsync_dir(root)
    except OSError:
        raise _UpdateError("could not install the update") from None
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _run_update(fetch: Fetch, now: Callable[[], float]) -> UpdateResult:
    current = current_version()
    installed = _parse_version(current)
    bundled = _parse_version(_bundled_version())
    if installed is None or bundled is None:
        raise _UpdateError("installed yt-dlp version is unknown")

    try:
        index = fetch(_PYPI_URL, _MAX_INDEX_BYTES)
    except OSError:
        raise _UpdateError("network error while checking for yt-dlp") from None
    latest, files = _latest_release(index)
    root = data_dir()
    if latest <= installed:
        _prune(root, bundled, now())
        return UpdateResult("up_to_date", current, True, "")

    name = _format_version(latest)
    target = root / name
    did_not_load = _UpdateError(f"yt-dlp {name} did not load in this FlowSnip build")
    if _bad_marker(target).exists():
        raise did_not_load

    downloaded = not _is_complete(target)
    if downloaded:
        url, sha256 = _pick_wheel(files)
        try:
            wheel = fetch(url, _MAX_WHEEL_BYTES)
        except OSError:
            raise _UpdateError("network error while downloading yt-dlp") from None
        if hashlib.sha256(wheel).hexdigest() != sha256:
            raise _UpdateError("downloaded yt-dlp failed its checksum")
        _install(wheel, target)

    active = False
    if not _ytdlp_imported():
        outcome = _load(target, latest)
        if outcome == _REJECTED:
            _quarantine(target)
            raise did_not_load
        active = outcome == _LOADED
    _prune(root, bundled, now())
    return UpdateResult("updated" if downloaded else "up_to_date", name, active, "")


def update() -> UpdateResult:
    """Fetch and install the newest yt-dlp if it is newer than the one in use.

    Blocking; run it from a background thread. The new copy is activated at
    once if yt_dlp has not been imported yet, otherwise from the next start
    (active_now is False). "up_to_date" with active_now False means a newer
    copy was already downloaded earlier and is waiting for a restart.
    """
    try:
        with _lock:
            return _run_update(_http_get, time.time)
    except _UpdateError as error:
        detail = str(error)
    except Exception:
        detail = "unexpected error"
    return UpdateResult("failed", current_version(), False, detail)
