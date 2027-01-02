"""The release build: pinned downloads, and workflows that can't publish by accident."""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tarfile
import tomllib
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "installer"))

import build_pot_server  # noqa: E402
import check_pot_server  # noqa: E402
import fetch_tools  # noqa: E402

WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
PINS = [
    *fetch_tools.FFMPEG.values(),
    fetch_tools.APPIMAGETOOL,
    *fetch_tools.CANVAS.values(),
]


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _tar(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:xz") as archive:
        for name, content in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            archive.addfile(entry, io.BytesIO(content))
    return buffer.getvalue()


# -- pinned downloads ---------------------------------------------------------


@pytest.mark.parametrize("pin", PINS, ids=lambda pin: pin.url.rsplit("/", 1)[-1])
def test_every_pin_has_an_https_address_and_a_digest(pin):
    assert pin.url.startswith("https://")
    assert re.fullmatch(r"[0-9a-f]{64}", pin.sha256)


def test_every_system_has_an_ffmpeg_with_a_build_date():
    assert set(fetch_tools.FFMPEG) == {"Linux", "Windows", "Darwin"}
    assert all(pin.built for pin in fetch_tools.FFMPEG.values())


def test_a_file_that_matches_its_digest_is_accepted():
    pin = fetch_tools.Pin("https://x/y", hashlib.sha256(b"tool").hexdigest())
    assert fetch_tools.checked(b"tool", pin) == b"tool"


def test_a_file_that_differs_from_its_digest_stops_the_build():
    pin = fetch_tools.Pin("https://x/y", hashlib.sha256(b"tool").hexdigest())
    with pytest.raises(SystemExit, match="expected"):
        fetch_tools.checked(b"other", pin)


@pytest.mark.parametrize("pack", [_zip, _tar])
def test_programs_are_unpacked_by_name_and_can_run(pack, tmp_path):
    archive = pack({"ff-9/bin/ffmpeg": b"A", "ff-9/bin/ffprobe": b"B", "ff-9/x": b"C"})
    fetch_tools.extract_programs(archive, ("ffmpeg", "ffprobe"), tmp_path / "bin")
    assert sorted(p.name for p in (tmp_path / "bin").iterdir()) == ["ffmpeg", "ffprobe"]
    assert (tmp_path / "bin" / "ffmpeg").read_bytes() == b"A"
    assert (tmp_path / "bin" / "ffprobe").stat().st_mode & 0o111


def test_an_archive_cannot_write_outside_the_folder(tmp_path):
    archive = _zip({"../../ffmpeg": b"A"})
    fetch_tools.extract_programs(archive, ("ffmpeg",), tmp_path / "a" / "bin")
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == [
        tmp_path / "a" / "bin" / "ffmpeg"
    ]


def test_a_missing_program_stops_the_build(tmp_path):
    with pytest.raises(SystemExit, match="ffprobe"):
        fetch_tools.extract_programs(
            _zip({"ffmpeg": b"A"}), ("ffmpeg", "ffprobe"), tmp_path
        )


def _serve(monkeypatch, *answers):
    """Answer each download in turn with bytes, or by raising an error."""
    replies = iter(answers)

    def urlopen(url, timeout):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(reply)

    monkeypatch.setattr(fetch_tools.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(fetch_tools.time, "sleep", lambda seconds: None)


def test_a_download_that_differs_from_its_pin_stops_the_build(monkeypatch):
    _serve(monkeypatch, b"swapped")
    with pytest.raises(SystemExit, match="expected"):
        fetch_tools.download(fetch_tools.APPIMAGETOOL)


def test_a_download_is_tried_again_after_a_network_error(monkeypatch):
    pin = fetch_tools.Pin("https://x/y", hashlib.sha256(b"tool").hexdigest())
    _serve(monkeypatch, OSError("reset"), b"tool")
    assert fetch_tools.download(pin) == b"tool"


def test_a_download_that_keeps_failing_stops_the_build(monkeypatch):
    _serve(monkeypatch, *[OSError("reset")] * 3)
    with pytest.raises(SystemExit, match="could not download"):
        fetch_tools.download(fetch_tools.APPIMAGETOOL)


def test_a_stale_ffmpeg_is_never_downloaded(monkeypatch, tmp_path):
    _serve(monkeypatch)
    with pytest.raises(SystemExit, match="pin a newer ffmpeg"):
        fetch_tools.fetch_ffmpeg("Linux", tmp_path, date(2030, 1, 1))


def test_the_weekly_check_gives_notice_before_releases_stop(monkeypatch):
    asked = []
    monkeypatch.setattr(fetch_tools, "check_age", asked.append)
    monkeypatch.setattr(sys, "argv", ["fetch_tools.py", "--check-age"])
    fetch_tools.main()
    assert asked[0] - date.today() >= timedelta(days=fetch_tools.NOTICE_DAYS - 1)


def test_server_packages_run_no_install_script(monkeypatch, tmp_path):
    ran = []
    (tmp_path / "bgutil" / "server").mkdir(parents=True)

    def run(*command, cwd, check=True):
        ran.append(command)
        if command[:2] == ("npx", "--no-install"):
            raise InterruptedError  # far enough
        return ""

    monkeypatch.setattr(build_pot_server, "run", run)
    monkeypatch.setattr(build_pot_server, "clone", lambda workdir: tmp_path / "bgutil")
    monkeypatch.setattr(
        build_pot_server.fetch_tools, "download", lambda pin: _tar({"build/x": b""})
    )
    with pytest.raises(InterruptedError):
        build_pot_server.build(tmp_path, audit=True)
    installs = [command for command in ran if command[:2] == ("npm", "ci")]
    assert installs and all("--ignore-scripts" in command for command in installs)
    assert ("npm", "audit", "--omit=dev", "--audit-level=high") in ran


def test_ffmpeg_is_refused_once_it_passes_the_age_limit():
    built = date(2026, 12, 31)
    pin = fetch_tools.Pin("https://x/y", "0" * 64, built)
    limit = built + timedelta(days=fetch_tools.MAX_FFMPEG_AGE_DAYS)
    assert fetch_tools.too_old(pin, limit) is None
    assert "days ago" in (fetch_tools.too_old(pin, limit + timedelta(days=1)) or "")


def test_the_age_check_names_every_stale_ffmpeg():
    with pytest.raises(SystemExit) as stopped:
        fetch_tools.check_age(date(2030, 1, 1))
    assert str(stopped.value).count("days ago") == len(fetch_tools.FFMPEG)


# -- the PO token server ------------------------------------------------------


def _lock_packages() -> dict[str, dict]:
    return json.loads(build_pot_server.LOCKFILE.read_text("utf-8"))["packages"]


def test_every_server_package_has_a_digest():
    unpinned = [n for n, p in _lock_packages().items() if n and "integrity" not in p]
    assert unpinned == []


def test_the_pinned_canvas_build_is_the_version_in_the_lockfile():
    locked = _lock_packages()["node_modules/canvas"]["version"]
    assert locked == fetch_tools.CANVAS_VERSION
    assert all(f"v{locked}/" in pin.url for pin in fetch_tools.CANVAS.values())


@pytest.mark.parametrize(
    ("system", "machine", "key"),
    [
        ("Linux", "x86_64", "linux-x64"),
        ("Linux", "aarch64", "linux-arm64"),
        ("Windows", "AMD64", "win32-x64"),
        ("Darwin", "arm64", "darwin-arm64"),
        ("Darwin", "x86_64", "darwin-x64"),
    ],
)
def test_each_computer_gets_its_own_canvas_build(system, machine, key):
    assert build_pot_server.canvas_pin(system, machine) is fetch_tools.CANVAS[key]


def test_an_unknown_computer_stops_the_server_build():
    with pytest.raises(SystemExit, match="riscv64"):
        build_pot_server.canvas_pin("Linux", "riscv64")


def test_a_changed_lockfile_rebuilds_the_server(tmp_path, monkeypatch):
    before = build_pot_server.stamp()
    changed = tmp_path / "lock.json"
    changed.write_text("{}")
    monkeypatch.setattr(build_pot_server, "LOCKFILE", changed)
    assert build_pot_server.stamp() != before


# -- the workflows ------------------------------------------------------------


RELEASE = ROOT / ".github" / "workflows" / "release.yml"
AUDIT = ROOT / ".github" / "workflows" / "dependency-audit.yml"


def _triggers(path: Path) -> dict[str, dict]:
    # YAML 1.1 reads the key "on" as true.
    return yaml.safe_load(path.read_text("utf-8"))[True]


def _commands(path: Path) -> str:
    return "\n".join(
        step.get("run", "")
        for job in _jobs(path).values()
        for step in job.get("steps", [])
    )


def _jobs(path: Path) -> dict[str, dict]:
    return yaml.safe_load(path.read_text("utf-8"))["jobs"]


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_actions_are_pinned_to_a_commit(path):
    used = re.findall(r"uses:\s*(\S+)", path.read_text("utf-8"))
    outside = [name for name in used if not name.startswith("./")]
    assert [n for n in outside if not re.search(r"@[0-9a-f]{40}$", n)] == []


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_workflows_only_read_unless_a_job_asks_for_more(path):
    assert yaml.safe_load(path.read_text("utf-8"))["permissions"] == {
        "contents": "read"
    }


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_checkouts_leave_no_key_behind(path):
    for job in _jobs(path).values():
        for step in job.get("steps", []):
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False


def test_only_the_publish_job_can_write_and_it_needs_a_pushed_tag():
    jobs = _jobs(RELEASE)
    writers = [
        name
        for name, job in jobs.items()
        if "write" in job.get("permissions", {}).values()
    ]
    assert writers == ["release"]
    # Not "the ref is a tag": a run by hand can name a tag too.
    assert jobs["release"]["if"] == "github.event_name == 'push'"
    assert _triggers(RELEASE)["push"] == {"tags": ["v*.*.*"]}
    # It handles finished files only: nothing from the repository runs there.
    assert not any("checkout" in s.get("uses", "") for s in jobs["release"]["steps"])


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_steps_fetch_nothing_themselves(path):
    """Outside programs come through fetch_tools.py, which checks them."""
    commands = _commands(path)
    assert not re.search(r"\b(curl|wget|Invoke-WebRequest)\b", commands)
    assert not re.search(r"pip install \S+(?<!\d)$", commands, re.MULTILINE)
    for install in re.findall(r"choco install .*", commands):
        assert "--version=" in install
    for sync in re.findall(r"uv sync.*", commands):
        assert "--locked" in sync


def test_installers_are_attested_before_they_are_published():
    steps = [s.get("uses", "") for s in _jobs(RELEASE)["release"]["steps"]]
    attest = next(i for i, s in enumerate(steps) if "attest-build-provenance" in s)
    publish = next(i for i, s in enumerate(steps) if "action-gh-release" in s)
    assert attest < publish


def test_installers_ship_the_python_the_tests_run_on():
    suite = ROOT / ".github" / "workflows" / "test-suite.yml"
    versions = {
        step["with"]["python-version"]
        for path in (RELEASE, suite)
        for job in _jobs(path).values()
        for step in job.get("steps", [])
        if step.get("uses", "").startswith("actions/setup-python@")
    }
    assert versions == {"3.14"}


def test_installers_ship_the_newest_patch_of_python():
    setups = [
        step["with"].get("check-latest")
        for job in _jobs(RELEASE).values()
        for step in job.get("steps", [])
        if step.get("uses", "").startswith("actions/setup-python@")
    ]
    assert setups == [True] * 3


def test_every_weekly_check_runs_even_if_another_fails():
    steps = _jobs(AUDIT)["audit"]["steps"]
    checks = [s for s in steps if re.search("audit|--check-age", s.get("run", ""))]
    assert len(checks) == 3
    assert all(step["if"] == "${{ !cancelled() }}" for step in checks)


def test_the_package_builder_is_fixed_to_a_version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    fixed = [
        *project["build-system"]["requires"],
        *project["tool"]["uv"]["build-constraint-dependencies"],
    ]
    assert all("==" in requirement for requirement in fixed)


def test_the_linux_app_is_built_on_the_oldest_system_it_promises():
    readme = (ROOT / "README.md").read_text("utf-8")
    promised = re.search(r"Linux \(Ubuntu ([\d.]+)", readme)
    assert promised is not None
    runner = _jobs(RELEASE)["build-linux"]["runs-on"]
    assert runner == f"ubuntu-{promised.group(1)}"


def test_the_uninstaller_deletes_only_what_was_installed():
    script = (ROOT / "installer" / "windows" / "FlowSnip.nsi").read_text("utf-8")
    assert re.findall(r"RMDir\s+/r\s+(.*)", script) == [r'"$INSTDIR\_internal"']
    installed = re.findall(r'File (?:/r )?"\.\.\\\.\.\\dist\\FlowSnip\\(.*)"', script)
    assert installed == ["${APP_EXE}", "_internal"]


# -- the server inside a build --------------------------------------------------


def test_every_build_starts_its_token_server_before_it_is_packed():
    builds = [job for name, job in _jobs(RELEASE).items() if name.startswith("build-")]
    assert len(builds) == 3
    for job in builds:
        commands = [step.get("run", "") for step in job["steps"]]
        built = next(i for i, c in enumerate(commands) if "pyinstaller " in c)
        assert commands[built + 1].endswith("python installer/check_pot_server.py")


@pytest.mark.parametrize(
    ("platform", "folder"),
    [
        ("linux", "FlowSnip/_internal"),
        ("win32", "FlowSnip/_internal"),
        ("darwin", "FlowSnip.app/Contents/Frameworks"),
    ],
)
def test_the_bundle_is_found_on_every_system(monkeypatch, platform, folder):
    monkeypatch.setattr(check_pot_server.sys, "platform", platform)
    assert check_pot_server.bundle_root(Path("dist")) == Path("dist") / folder


def test_a_build_whose_server_does_not_start_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(check_pot_server, "ROOT", tmp_path)
    monkeypatch.setattr(check_pot_server.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit, match="unusable: Node.js 22.12 or newer"):
        check_pot_server.main()


def test_a_build_whose_server_starts_is_accepted(monkeypatch, capsys):
    monkeypatch.setattr(check_pot_server, "check", lambda bundle: None)
    check_pot_server.main()
    assert "starts and answers" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("reached", "problem"),
    [(True, None), (False, "yt-dlp's plugin gets no answer from it")],
)
def test_a_build_is_checked_through_yt_dlps_plugin(
    monkeypatch, tmp_path, reached, problem
):
    server = MagicMock(unavailable_reason=None)
    server.base_url.return_value = "http://127.0.0.1:48123/5ec2e7"
    monkeypatch.setattr(check_pot_server.pot_server, "PotServer", lambda node: server)
    plugin = MagicMock(return_value=reached)
    monkeypatch.setattr(check_pot_server, "plugin_reaches", plugin)
    assert check_pot_server.check(tmp_path) == problem
    plugin.assert_called_once_with("http://127.0.0.1:48123/5ec2e7")
    server.stop.assert_called_once()
