"""Tests for flowsnip/ytdlp_update.py: side-loading newer yt-dlp releases.

Nothing here touches the network or the real home directory: the fetch
function is replaced, and the data folder lives under pytest's tmp_path.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import io
import json
import os
import stat
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from flowsnip import ytdlp_update as mod

BUNDLED = "2026.08.19"
NEW = "2030.01.02"
PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"
WHEEL_URL = (
    "https://files.pythonhosted.org/packages/aa/yt_dlp-2030.1.2-py3-none-any.whl"
)


def _is_ytdlp_module(name: str) -> bool:
    return name == "yt_dlp" or name.startswith(("yt_dlp.", "yt_dlp_plugins"))


@pytest.fixture(autouse=True)
def isolated_import_state(tmp_path, monkeypatch):
    """Give each test a clean data folder, sys.path and yt_dlp import state."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(mod, "_bundled", BUNDLED)
    monkeypatch.setattr(mod, "_active_dir", None)
    saved_path = list(sys.path)
    saved_modules = {n: m for n, m in sys.modules.items() if _is_ytdlp_module(n)}
    for name in saved_modules:
        del sys.modules[name]
    yield
    for name in [n for n in sys.modules if _is_ytdlp_module(n)]:
        del sys.modules[name]
    sys.modules.update(saved_modules)
    sys.path[:] = saved_path
    importlib.invalidate_caches()


def make_wheel(
    version: str = NEW,
    *,
    init: str = "",
    extra: dict[str, bytes] | None = None,
    symlink: str | None = None,
    with_package: bool = True,
) -> bytes:
    """Build an in-memory wheel shaped like yt-dlp's."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        if with_package:
            archive.writestr("yt_dlp/__init__.py", init)
            archive.writestr("yt_dlp/version.py", f"__version__ = '{version}'\n")
            archive.writestr("yt_dlp/utils/__init__.py", "VALUE = 1\n")
        archive.writestr(f"yt_dlp-{version}.dist-info/METADATA", "Name: yt-dlp\n")
        archive.writestr(f"yt_dlp-{version}.data/data/share/man/yt-dlp.1", "man")
        archive.writestr("yt_dlp/empty_dir/", "")
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
        if symlink is not None:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "/etc/passwd")
    return buffer.getvalue()


def pypi_json(
    wheel: bytes,
    version: str = "2030.1.2",
    *,
    sha256: str | None = None,
    requires_python: str | None = ">=3.10",
    wheel_entry: dict | None = None,
    include_wheel: bool = True,
) -> bytes:
    entry = {
        "packagetype": "bdist_wheel",
        "filename": f"yt_dlp-{version}-py3-none-any.whl",
        "url": WHEEL_URL,
        "digests": {"sha256": sha256 or hashlib.sha256(wheel).hexdigest()},
        "size": len(wheel),
        "yanked": False,
        "requires_python": requires_python,
    }
    entry.update(wheel_entry or {})
    sdist = {
        "packagetype": "sdist",
        "filename": f"yt_dlp-{version}.tar.gz",
        "url": "https://files.pythonhosted.org/packages/bb/yt_dlp.tar.gz",
        "digests": {"sha256": "0" * 64},
    }
    urls = [sdist, "not-a-dict"] + ([entry] if include_wheel else [])
    return json.dumps({"info": {"version": version}, "urls": urls}).encode()


class FakeNet:
    """Stands in for the HTTPS fetch function; records what was asked for."""

    def __init__(self, responses: dict[str, bytes | Exception]):
        self.responses = responses
        self.calls: list[tuple[str, int]] = []

    def __call__(self, url: str, limit: int) -> bytes:
        self.calls.append((url, limit))
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        return response


def serve(
    monkeypatch, wheel: bytes | Exception | None = None, **json_kwargs
) -> FakeNet:
    """Install a FakeNet serving a release built from `wheel`."""
    wheel = make_wheel() if wheel is None else wheel
    index = pypi_json(wheel if isinstance(wheel, bytes) else b"", **json_kwargs)
    net = FakeNet({PYPI_URL: index, WHEEL_URL: wheel})
    monkeypatch.setattr(mod, "_http_get", net)
    return net


def install_copy(version: str, *, init: str = "", complete: bool = True) -> Path:
    """Place a side-loaded copy in the data folder as a finished install would."""
    target = mod.data_dir() / version
    (target / "yt_dlp").mkdir(parents=True)
    (target / "yt_dlp" / "__init__.py").write_text(init)
    (target / "yt_dlp" / "version.py").write_text(f"__version__ = '{version}'\n")
    if complete:
        (target / mod._MARKER).write_text("{}")
    return target


def pretend_ytdlp_imported(monkeypatch, version: str = BUNDLED) -> None:
    package = type(sys)("yt_dlp")
    package.__file__ = "/bundle/yt_dlp/__init__.py"
    version_module = type(sys)("yt_dlp.version")
    version_module.__version__ = version
    monkeypatch.setitem(sys.modules, "yt_dlp", package)
    monkeypatch.setitem(sys.modules, "yt_dlp.version", version_module)


def let_bundled_ytdlp_win_the_import(monkeypatch) -> None:
    """Make `import yt_dlp.version` yield a copy from outside the data folder."""
    real_import = importlib.import_module

    def fake_import(name: str, package: str | None = None):
        if name != "yt_dlp.version":
            return real_import(name, package)
        pretend_ytdlp_imported(monkeypatch)
        return sys.modules[name]

    monkeypatch.setattr(mod.importlib, "import_module", fake_import)


def side_loaded_names() -> list[str]:
    root = mod.data_dir()
    return sorted(p.name for p in root.iterdir()) if root.is_dir() else []


# ---------------------------------------------------------------------------
# data_dir
# ---------------------------------------------------------------------------


def test_data_dir_linux_uses_xdg_data_home(tmp_path):
    assert mod.data_dir() == tmp_path / "data" / "flowsnip" / "yt-dlp"


@pytest.mark.parametrize("value", ["", "relative/path"])
def test_data_dir_linux_falls_back_to_local_share(monkeypatch, value):
    monkeypatch.setenv("XDG_DATA_HOME", value)
    assert mod.data_dir() == Path.home() / ".local" / "share" / "flowsnip" / "yt-dlp"


def test_data_dir_macos(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    expected = Path.home() / "Library" / "Application Support" / "FlowSnip" / "yt-dlp"
    assert mod.data_dir() == expected


def test_data_dir_windows_uses_localappdata(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert mod.data_dir() == tmp_path / "Local" / "FlowSnip" / "yt-dlp"


def test_data_dir_windows_without_localappdata(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    expected = Path.home() / "AppData" / "Local" / "FlowSnip" / "yt-dlp"
    assert mod.data_dir() == expected


# ---------------------------------------------------------------------------
# Version comparison
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026.12.06", (2026, 12, 6)),
        ("2026.12.6", (2026, 12, 6)),
        (" v2026.12.06\n", (2026, 12, 6)),
        ("2026.12.06.233112", (2026, 12, 6, 233112)),
        ("2026.12.6.0", (2026, 12, 6)),
        ("2026.12", None),
        ("2026.12.6.dev0", None),
        ("2026.12.-6", None),
        ("2026..6", None),
        ("unknown", None),
        ("../../etc", None),
        ("", None),
        (None, None),
        (20261206, None),
    ],
)
def test_parse_version(text, expected):
    assert mod._parse_version(text) == expected


def test_version_ordering_handles_padding_and_nightlies():
    parse = mod._parse_version
    assert parse("2026.12.06") == parse("2026.12.6")
    assert parse("2026.12.10") > parse("2026.12.9")
    assert parse("2026.12.06.233112") > parse("2026.12.06")
    assert parse("2026.12.07") > parse("2026.12.06.233112")
    assert parse("2027.01.01") > parse("2026.12.31")


def test_format_version_pads_month_and_day_only():
    assert mod._format_version((2026, 1, 6)) == "2026.01.06"
    assert mod._format_version((2026, 12, 6, 233112)) == "2026.12.06.233112"


# ---------------------------------------------------------------------------
# current_version
# ---------------------------------------------------------------------------


def test_current_version_reads_installed_ytdlp_without_importing_it(monkeypatch):
    monkeypatch.setattr(mod, "_bundled", None)
    expected = mod._parse_version(importlib.metadata.version("yt-dlp"))

    assert mod._parse_version(mod.current_version()) == expected
    assert "yt_dlp" not in sys.modules


def test_current_version_caches_the_bundled_version(monkeypatch):
    monkeypatch.setattr(mod, "_bundled", None)
    reads = iter(["2026.10.10", "2099.01.01"])
    monkeypatch.setattr(mod, "_read_installed_version", lambda: next(reads))

    assert mod.current_version() == "2026.10.10"
    assert mod.current_version() == "2026.10.10"


def test_current_version_unknown_when_ytdlp_cannot_be_found(monkeypatch):
    monkeypatch.setattr(mod, "_bundled", None)
    monkeypatch.setattr(sys, "path", [])
    assert mod.current_version() == "unknown"


def test_current_version_prefers_the_imported_module(monkeypatch):
    pretend_ytdlp_imported(monkeypatch, "2031.05.05")
    assert mod.current_version() == "2031.05.05"


# ---------------------------------------------------------------------------
# activate
# ---------------------------------------------------------------------------


def test_activate_with_no_data_dir_returns_none():
    assert mod.activate() is None
    assert "yt_dlp" not in sys.modules


def test_activate_picks_newest_valid_copy():
    install_copy("2030.01.02")
    newest = install_copy("2030.03.04")
    install_copy("2029.01.01")

    assert mod.activate() == "2030.03.04"

    import yt_dlp
    import yt_dlp.version

    assert yt_dlp.version.__version__ == "2030.03.04"
    assert Path(yt_dlp.__file__).parent.parent == newest
    assert sys.path[0] == str(newest)
    assert mod.current_version() == "2030.03.04"


def test_activate_ignores_copy_without_completion_marker():
    install_copy("2030.03.04", complete=False)
    good = install_copy("2030.01.02")

    assert mod.activate() == "2030.01.02"
    assert sys.path[0] == str(good)


def test_activate_ignores_and_prunes_copies_not_newer_than_bundled():
    install_copy("2025.01.01")
    install_copy(BUNDLED)

    assert mod.activate() is None
    assert side_loaded_names() == []
    assert not any("flowsnip/yt-dlp" in entry for entry in sys.path)


def test_activate_quarantines_copy_that_fails_to_import_and_falls_back():
    broken = install_copy("2030.03.04", init="import module_that_does_not_exist\n")
    good = install_copy("2030.01.02")

    assert mod.activate() == "2030.01.02"

    assert not broken.exists()
    assert (mod.data_dir() / "2030.03.04.bad").is_file()
    assert str(broken) not in sys.path
    assert sys.path[0] == str(good)
    import yt_dlp.version

    assert yt_dlp.version.__version__ == "2030.01.02"


def test_activate_returns_none_and_cleans_up_when_only_copy_is_broken():
    broken = install_copy("2030.03.04", init="raise SyntaxError('too new')\n")
    path_before = list(sys.path)

    assert mod.activate() is None

    assert sys.path == path_before
    assert not [n for n in sys.modules if _is_ytdlp_module(n)]
    assert not broken.exists()
    # A second start does not try the quarantined copy again.
    install_copy("2030.03.04")
    assert mod.activate() is None


def test_activate_quarantines_copy_whose_version_does_not_match_its_folder():
    target = install_copy("2030.03.04")
    (target / "yt_dlp" / "version.py").write_text("__version__ = '2030.09.09'\n")

    assert mod.activate() is None
    assert (mod.data_dir() / "2030.03.04.bad").is_file()
    assert "yt_dlp" not in sys.modules


def test_activate_quarantines_copy_when_another_ytdlp_wins_the_import(monkeypatch):
    # An import system where the side-loaded folder does not take precedence.
    install_copy("2030.03.04")
    let_bundled_ytdlp_win_the_import(monkeypatch)

    assert mod.activate() is None
    assert (mod.data_dir() / "2030.03.04.bad").is_file()
    assert not any("2030.03.04" in entry for entry in sys.path)
    # The copy that did load is somebody else's: it is left alone.
    assert "yt_dlp" in sys.modules


def test_activate_does_nothing_once_ytdlp_is_imported(monkeypatch):
    copy = install_copy("2030.03.04")
    pretend_ytdlp_imported(monkeypatch)

    assert mod.activate() is None
    assert str(copy) not in sys.path
    assert copy.exists()


def test_activate_does_nothing_when_bundled_version_is_unknown(monkeypatch):
    monkeypatch.setattr(mod, "_bundled", "unknown")
    copy = install_copy("2030.03.04")

    assert mod.activate() is None
    assert str(copy) not in sys.path


def test_activate_never_raises(monkeypatch):
    def boom() -> Path:
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(mod, "data_dir", boom)
    assert mod.activate() is None


# ---------------------------------------------------------------------------
# update: happy paths
# ---------------------------------------------------------------------------


def test_update_installs_and_activates_new_release(monkeypatch):
    net = serve(monkeypatch)

    result = mod.update()

    assert result == mod.UpdateResult("updated", NEW, True, "")
    target = mod.data_dir() / NEW
    assert (target / "yt_dlp" / "version.py").is_file()
    assert (target / "yt_dlp" / "utils" / "__init__.py").read_text() == "VALUE = 1\n"
    assert (target / f"yt_dlp-{NEW}.dist-info" / "METADATA").is_file()
    assert (target / mod._MARKER).is_file()
    assert not (target / f"yt_dlp-{NEW}.data").exists()
    assert side_loaded_names() == [NEW]
    assert net.calls == [
        (PYPI_URL, mod._MAX_INDEX_BYTES),
        (WHEEL_URL, mod._MAX_WHEEL_BYTES),
    ]
    import yt_dlp.version

    assert yt_dlp.version.__version__ == NEW
    assert mod.current_version() == NEW


def test_update_when_ytdlp_already_imported_applies_from_next_start(monkeypatch):
    serve(monkeypatch)
    pretend_ytdlp_imported(monkeypatch)

    result = mod.update()

    assert result == mod.UpdateResult("updated", NEW, False, "")
    assert (mod.data_dir() / NEW / mod._MARKER).is_file()
    assert sys.modules["yt_dlp.version"].__version__ == BUNDLED
    assert not any(NEW in entry for entry in sys.path)
    # The next start picks it up.
    monkeypatch.delitem(sys.modules, "yt_dlp")
    monkeypatch.delitem(sys.modules, "yt_dlp.version")
    assert mod.activate() == NEW


def test_update_already_up_to_date_downloads_nothing(monkeypatch):
    net = serve(monkeypatch, version="2026.8.19")

    result = mod.update()

    assert result == mod.UpdateResult("up_to_date", BUNDLED, True, "")
    assert [url for url, _ in net.calls] == [PYPI_URL]
    assert side_loaded_names() == []


def test_update_never_downgrades(monkeypatch):
    net = serve(monkeypatch, version="2025.1.1")

    result = mod.update()

    assert result.status == "up_to_date"
    assert result.version == BUNDLED
    assert [url for url, _ in net.calls] == [PYPI_URL]


def test_update_does_not_download_a_release_already_waiting(monkeypatch):
    install_copy(NEW)
    net = serve(monkeypatch)
    pretend_ytdlp_imported(monkeypatch)

    result = mod.update()

    assert result == mod.UpdateResult("up_to_date", NEW, False, "")
    assert [url for url, _ in net.calls] == [PYPI_URL]


def test_update_activates_a_waiting_release_if_ytdlp_not_yet_imported(monkeypatch):
    install_copy(NEW)
    serve(monkeypatch)

    result = mod.update()

    assert result == mod.UpdateResult("up_to_date", NEW, True, "")
    assert mod.current_version() == NEW


def test_update_replaces_an_incomplete_leftover_folder(monkeypatch):
    leftover = install_copy(NEW, complete=False)
    (leftover / "stale.txt").write_text("old")
    serve(monkeypatch)

    result = mod.update()

    assert result.status == "updated"
    assert not (leftover / "stale.txt").exists()
    assert (leftover / mod._MARKER).is_file()


def test_update_keeps_a_copy_another_instance_finished_first(monkeypatch):
    serve(monkeypatch)
    real_extract = mod._extract_wheel

    def extract_then_lose_race(wheel: bytes, staging: Path) -> None:
        real_extract(wheel, staging)
        install_copy(NEW).joinpath("winner.txt").write_text("other instance")

    monkeypatch.setattr(mod, "_extract_wheel", extract_then_lose_race)

    result = mod.update()

    assert result.status == "updated"
    assert (mod.data_dir() / NEW / "winner.txt").is_file()
    assert side_loaded_names() == [NEW]


def test_update_reports_next_start_when_another_thread_imports_bundled_first(
    monkeypatch,
):
    serve(monkeypatch)
    let_bundled_ytdlp_win_the_import(monkeypatch)

    result = mod.update()

    assert result == mod.UpdateResult("updated", NEW, False, "")
    assert (mod.data_dir() / NEW / mod._MARKER).is_file()
    assert not (mod.data_dir() / f"{NEW}.bad").exists()
    assert not any(NEW in entry for entry in sys.path)
    assert sys.modules["yt_dlp.version"].__version__ == BUNDLED


# ---------------------------------------------------------------------------
# update: failures
# ---------------------------------------------------------------------------


def assert_failed(result: mod.UpdateResult, fragment: str) -> None:
    assert result.status == "failed"
    assert result.version == BUNDLED
    assert result.active_now is False
    assert fragment in result.detail
    assert side_loaded_names() in ([], [f"{NEW}.bad"])
    assert "yt_dlp" not in sys.modules


def test_update_checksum_mismatch(monkeypatch):
    serve(monkeypatch, sha256="ab" * 32)
    assert_failed(mod.update(), "checksum")


def test_update_oversized_download(monkeypatch):
    serve(monkeypatch, mod._TooLarge("download is larger than 50 MB"))
    assert_failed(mod.update(), "larger than")


def test_update_rejects_wheel_whose_declared_size_exceeds_cap(monkeypatch):
    net = serve(monkeypatch, wheel_entry={"size": mod._MAX_WHEEL_BYTES + 1})
    assert_failed(mod.update(), "no suitable wheel")
    assert [url for url, _ in net.calls] == [PYPI_URL]


def test_update_network_error_on_index(monkeypatch):
    net = FakeNet({PYPI_URL: urllib.error.URLError("no route")})
    monkeypatch.setattr(mod, "_http_get", net)
    assert_failed(mod.update(), "network error")


def test_update_network_error_on_wheel(monkeypatch):
    serve(monkeypatch, TimeoutError("timed out"))
    assert_failed(mod.update(), "network error")


@pytest.mark.parametrize(
    "body",
    [
        b"not json {",
        b"\xff\xfe",
        b"[]",
        b'{"info": []}',
        b'{"info": {"version": 5}, "urls": []}',
        b'{"info": {"version": "2030.1.2.dev0"}, "urls": []}',
        b'{"info": {"version": "2030.1.2"}}',
    ],
)
def test_update_malformed_index(monkeypatch, body):
    monkeypatch.setattr(mod, "_http_get", FakeNet({PYPI_URL: body}))
    assert_failed(mod.update(), "unexpected response")


@pytest.mark.parametrize(
    "wheel_entry",
    [
        {"packagetype": "bdist_egg"},
        {"filename": "yt_dlp-2030.1.2-cp311-cp311-win_amd64.whl"},
        {"yanked": True},
        {"url": "http://files.pythonhosted.org/yt_dlp-2030.1.2-py3-none-any.whl"},
        {"url": None},
        {"digests": {"md5": "abc"}},
        {"digests": {"sha256": "xyz"}},
        {"digests": None},
    ],
)
def test_update_no_suitable_wheel(monkeypatch, wheel_entry):
    net = serve(monkeypatch, wheel_entry=wheel_entry)
    assert_failed(mod.update(), "no suitable wheel")
    assert [url for url, _ in net.calls] == [PYPI_URL]


def test_update_no_wheel_at_all(monkeypatch):
    serve(monkeypatch, include_wheel=False)
    assert_failed(mod.update(), "no suitable wheel")


def test_update_skips_release_needing_a_newer_python(monkeypatch):
    net = serve(monkeypatch, requires_python=">=3.99")
    assert_failed(mod.update(), "Python 3.99")
    assert [url for url, _ in net.calls] == [PYPI_URL]


def test_update_accepts_release_without_python_requirement(monkeypatch):
    serve(monkeypatch, requires_python=None)
    assert mod.update().status == "updated"


@pytest.mark.parametrize(
    "name",
    [
        "../evil.py",
        "yt_dlp/../../evil.py",
        "/abs/evil.py",
        "yt_dlp\\..\\evil.py",
        "C:/evil.py",
        "yt_dlp//evil.py",
    ],
)
def test_update_rejects_zip_slip_entries(monkeypatch, tmp_path, name):
    serve(monkeypatch, make_wheel(extra={name: b"evil"}))

    assert_failed(mod.update(), "unsafe path")
    assert not list(tmp_path.rglob("evil.py"))


def test_update_rejects_symlink_entries(monkeypatch):
    serve(monkeypatch, make_wheel(symlink="yt_dlp/link.py"))
    assert_failed(mod.update(), "symlink")


def test_update_rejects_wheel_that_is_not_a_zip(monkeypatch):
    serve(monkeypatch, b"this is not a zip archive")
    assert_failed(mod.update(), "not a valid wheel")


def test_update_rejects_wheel_without_ytdlp_package(monkeypatch):
    serve(monkeypatch, make_wheel(with_package=False))
    assert_failed(mod.update(), "no yt_dlp package")


def test_update_rejects_wheel_that_unpacks_too_large(monkeypatch):
    monkeypatch.setattr(mod, "_MAX_UNPACKED_BYTES", 100)
    serve(monkeypatch, make_wheel(extra={"yt_dlp/big.py": b"#" * 500}))
    assert_failed(mod.update(), "unpacks too large")


def test_update_rejects_entry_larger_than_it_declares(monkeypatch):
    wheel = make_wheel(extra={"yt_dlp/big.py": b"#" * 500})
    real_infolist = zipfile.ZipFile.infolist

    def lying_infolist(self):
        entries = real_infolist(self)
        for entry in entries:
            if entry.filename == "yt_dlp/big.py":
                entry.file_size = 10
        return entries

    monkeypatch.setattr(zipfile.ZipFile, "infolist", lying_infolist)
    serve(monkeypatch, wheel)
    assert_failed(mod.update(), "not a valid wheel")


def test_update_interrupted_install_leaves_no_usable_copy(monkeypatch):
    serve(monkeypatch)

    def crash(path: Path) -> None:
        raise OSError("power cut")

    monkeypatch.setattr(mod, "_write_marker", crash)

    result = mod.update()

    assert_failed(result, "could not install")
    assert mod.activate() is None


def test_staging_folder_left_by_a_crash_is_never_activated():
    # What a process killed just before the final rename leaves on disk.
    staging = mod.data_dir() / f"{mod._STAGING_PREFIX}crashed"
    staging.mkdir(parents=True)
    mod._extract_wheel(make_wheel(), staging)
    mod._write_marker(staging)

    assert mod.activate() is None
    assert "yt_dlp" not in sys.modules
    assert str(staging) not in sys.path


def test_update_fails_cleanly_when_data_folder_cannot_be_created(monkeypatch):
    blocker = mod.data_dir().parent
    blocker.parent.mkdir(parents=True)
    blocker.write_text("a file where the folder should be")
    serve(monkeypatch)

    result = mod.update()

    assert result == mod.UpdateResult(
        "failed", BUNDLED, False, "could not install the update"
    )


def test_update_quarantines_release_that_fails_to_import(monkeypatch):
    net = serve(monkeypatch, make_wheel(init="import module_that_does_not_exist\n"))
    path_before = list(sys.path)

    result = mod.update()

    assert_failed(result, "did not load")
    assert sys.path == path_before
    assert side_loaded_names() == [f"{NEW}.bad"]
    # The same release is not downloaded again on the next check.
    net.calls.clear()
    assert_failed(mod.update(), "did not load")
    assert [url for url, _ in net.calls] == [PYPI_URL]


def test_update_fails_when_installed_version_is_unknown(monkeypatch):
    monkeypatch.setattr(mod, "_bundled", "unknown")
    net = serve(monkeypatch)

    result = mod.update()

    assert result == mod.UpdateResult(
        "failed", "unknown", False, "installed yt-dlp version is unknown"
    )
    assert net.calls == []


def test_update_never_raises(monkeypatch):
    def boom(url: str, limit: int) -> bytes:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(mod, "_http_get", boom)

    result = mod.update()

    assert result == mod.UpdateResult("failed", BUNDLED, False, "unexpected error")


# ---------------------------------------------------------------------------
# Pruning
# ---------------------------------------------------------------------------


def test_update_prunes_all_but_new_and_one_previous(monkeypatch):
    install_copy("2029.01.01")
    install_copy("2029.02.02")
    install_copy("2029.03.03")
    install_copy("2025.01.01")
    install_copy("2031.01.01", complete=False)
    root = mod.data_dir()
    (root / "2025.01.01.bad").write_text("")
    (root / "nonsense.bad").write_text("")
    (root / "2031.01.01.bad").write_text("")
    (root / "notes.txt").write_text("keep me")
    serve(monkeypatch)
    pretend_ytdlp_imported(monkeypatch)

    assert mod.update().status == "updated"

    assert side_loaded_names() == [
        "2029.03.03",
        NEW,
        "2031.01.01.bad",
        "notes.txt",
    ]


def test_prune_keeps_the_active_copy_even_when_two_newer_exist(monkeypatch):
    active = install_copy("2029.01.01")
    assert mod.activate() == "2029.01.01"
    install_copy("2029.02.02")
    serve(monkeypatch)

    result = mod.update()

    assert result == mod.UpdateResult("updated", NEW, False, "")
    assert side_loaded_names() == ["2029.01.01", "2029.02.02", NEW]
    assert active.exists()


def test_prune_removes_only_stale_staging_folders(monkeypatch):
    root = mod.data_dir()
    stale = root / f"{mod._STAGING_PREFIX}stale"
    fresh = root / f"{mod._STAGING_PREFIX}fresh"
    stale.mkdir(parents=True)
    fresh.mkdir()
    os.utime(stale, (1_000, 1_000))
    os.utime(fresh, (9_000, 9_000))
    serve(monkeypatch, version="2026.8.19")

    result = mod._run_update(mod._http_get, lambda: 1_000 + mod._STAGING_MAX_AGE + 1)

    assert result.status == "up_to_date"
    assert side_loaded_names() == [fresh.name]


# ---------------------------------------------------------------------------
# HTTPS fetch
# ---------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None):
        self._stream = io.BytesIO(body)
        self.headers = headers or {}

    def read(self, amount: int) -> bytes:
        return self._stream.read(amount)

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeOpener:
    def __init__(self, response: FakeResponse):
        self.response = response
        self.requests: list[tuple[urllib.request.Request, float]] = []

    def open(self, request: urllib.request.Request, timeout: float) -> FakeResponse:
        self.requests.append((request, timeout))
        return self.response


def test_http_get_returns_body_and_identifies_as_flowsnip(monkeypatch):
    body = b"x" * (mod._CHUNK * 2 + 5)
    opener = FakeOpener(FakeResponse(body, {"Content-Length": str(len(body))}))
    monkeypatch.setattr(mod, "_OPENER", opener)

    assert mod._http_get("https://pypi.org/x", len(body)) == body

    request, timeout = opener.requests[0]
    assert request.full_url == "https://pypi.org/x"
    assert request.header_items() == [("User-agent", "FlowSnip")]
    assert timeout == mod._TIMEOUT


@pytest.mark.parametrize("url", ["http://pypi.org/x", "file:///etc/passwd", "ftp://x"])
def test_http_get_refuses_anything_but_https(monkeypatch, url):
    opener = FakeOpener(FakeResponse(b"data"))
    monkeypatch.setattr(mod, "_OPENER", opener)

    with pytest.raises(mod._UpdateError, match="HTTPS"):
        mod._http_get(url, 100)
    assert opener.requests == []


def test_http_get_refuses_declared_oversize_before_reading(monkeypatch):
    response = FakeResponse(b"x" * 10, {"Content-Length": "101"})
    monkeypatch.setattr(mod, "_OPENER", FakeOpener(response))

    with pytest.raises(mod._TooLarge):
        mod._http_get("https://pypi.org/x", 100)
    assert response._stream.tell() == 0


@pytest.mark.parametrize("headers", [{}, {"Content-Length": "bogus"}])
def test_http_get_stops_at_cap_when_length_is_not_declared(monkeypatch, headers):
    response = FakeResponse(b"x" * (mod._CHUNK * 3), headers)
    monkeypatch.setattr(mod, "_OPENER", FakeOpener(response))

    with pytest.raises(mod._TooLarge):
        mod._http_get("https://pypi.org/x", mod._CHUNK)
    assert response._stream.tell() <= mod._CHUNK * 2


def test_http_get_gives_up_after_total_deadline(monkeypatch):
    response = FakeResponse(b"x" * (mod._CHUNK * 3))
    monkeypatch.setattr(mod, "_OPENER", FakeOpener(response))
    ticks = iter([0.0, 1.0, mod._TOTAL_TIMEOUT + 1.0])

    with pytest.raises(TimeoutError):
        mod._http_get("https://pypi.org/x", mod._CHUNK * 10, clock=lambda: next(ticks))


def test_redirect_to_plain_http_is_refused():
    handler = mod._HttpsOnlyRedirectHandler()
    request = urllib.request.Request("https://pypi.org/x")

    with pytest.raises(urllib.error.URLError, match="HTTPS"):
        handler.redirect_request(request, None, 302, "Found", {}, "http://evil/x")


def test_redirect_to_https_is_followed():
    handler = mod._HttpsOnlyRedirectHandler()
    request = urllib.request.Request("https://pypi.org/x")

    redirected = handler.redirect_request(
        request, None, 302, "Found", {}, "https://files.pythonhosted.org/x"
    )

    assert redirected is not None
    assert redirected.full_url == "https://files.pythonhosted.org/x"


def test_real_opener_uses_the_https_only_redirect_handler():
    assert any(
        isinstance(handler, mod._HttpsOnlyRedirectHandler)
        for handler in mod._OPENER.handlers
    )
