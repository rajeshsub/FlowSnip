"""Tests for flowsnip/pot_server.py - the bundled PO token server (ADR 0004)."""

import io
import json
import os
import queue
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "installer"))

from check_pot_server import plugin_reaches  # noqa: E402

from flowsnip import pot_server  # noqa: E402
from flowsnip.pot_server import PotServer, server_dir  # noqa: E402

NODE = "/usr/bin/node"
REAL_SECRET = secrets.token_hex(32)


@pytest.fixture
def server_home(tmp_path):
    """A directory laid out like a built bgutil server."""
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "main.js").write_text("")
    return tmp_path


def _node_probe(version="v22.23.1", flags="--permission"):
    return subprocess.CompletedProcess([NODE, "-p"], 0, f"{version} {flags}\n", "")


def _process(output=b"PORT 48123\n"):
    proc = MagicMock()
    proc.poll.return_value = None
    proc.stdout = io.BytesIO(output)
    return proc


pytestmark = pytest.mark.usefixtures("known_secret")


def _server(home, node=NODE, **kwargs):
    return PotServer(lambda: node, home, startup_timeout=5.0, **kwargs)


@pytest.fixture
def known_secret():
    with patch.object(pot_server.secrets, "token_hex", return_value="5ec2e7"):
        yield


URL = "http://127.0.0.1:48123/5ec2e7"


# ---------------------------------------------------------------------------
# Unavailable: no URL, a reason for the activity log
# ---------------------------------------------------------------------------


def test_no_node_runtime_gives_no_url(server_home):
    server = _server(server_home, node=None)
    with patch("subprocess.Popen") as popen:
        assert server.base_url() is None
    popen.assert_not_called()
    assert "Node.js 22" in server.unavailable_reason


def test_node_older_than_the_minimum_gives_no_url(server_home):
    server = _server(server_home)
    with (
        patch("subprocess.run", return_value=_node_probe("v20.11.0")),
        patch("subprocess.Popen") as popen,
    ):
        assert server.base_url() is None
    popen.assert_not_called()
    assert "v20.11.0" in server.unavailable_reason
    assert "Node.js 22" in server.unavailable_reason


@pytest.mark.parametrize(
    ("version", "url"),
    [("v22.11.0", None), ("v22.12.0", URL), ("v23.0.0", URL)],
)
def test_node_from_22_12_on_is_used(server_home, version, url):
    assert _launch(_server(server_home), probe=_node_probe(version))[0] == url


@pytest.mark.parametrize(
    "outcome",
    [
        OSError("not executable"),
        subprocess.TimeoutExpired(NODE, 10),
        _node_probe("not a version"),
    ],
)
def test_unreadable_node_version_gives_no_url(server_home, outcome):
    server = _server(server_home)
    kwargs = {"side_effect": outcome} if isinstance(outcome, Exception) else {}
    with (
        patch("subprocess.run", return_value=outcome, **kwargs),
        patch("subprocess.Popen") as popen,
    ):
        assert server.base_url() is None
    popen.assert_not_called()
    assert "Node.js 22" in server.unavailable_reason


def test_missing_server_files_give_no_url(tmp_path):
    server = _server(tmp_path)
    with (
        patch("subprocess.run", return_value=_node_probe()),
        patch("subprocess.Popen") as popen,
    ):
        assert server.base_url() is None
    popen.assert_not_called()
    assert "not installed" in server.unavailable_reason


def test_permanent_failure_is_not_probed_again(server_home):
    server = _server(server_home)
    with patch("subprocess.run", return_value=_node_probe("v18.0.0")) as run:
        assert server.base_url() is None
        assert server.base_url() is None
    run.assert_called_once()


# ---------------------------------------------------------------------------
# Launching and reusing the server
# ---------------------------------------------------------------------------


def _launch(server, proc=None, probe=None, ping=True):
    """Start the server against a fake Node.js; return its URL and the Popen call."""
    with (
        patch("subprocess.run", return_value=probe or _node_probe()),
        patch("subprocess.Popen", return_value=proc or _process()) as popen,
        patch.object(pot_server, "_ping", return_value=ping) as pinged,
        patch.object(pot_server.atexit, "register"),
    ):
        url = server.base_url()
    return url, popen.call_args, pinged


def test_launches_on_loopback_and_returns_the_reported_port_with_the_secret(
    server_home,
):
    server = _server(server_home)
    url, launched, pinged = _launch(server)
    assert url == URL
    pinged.assert_called_once_with(URL)
    command = launched.args[0]
    script = str(server_home / "build" / "main.js")
    launcher = command.index(script) - 1
    assert command[0] == NODE
    assert Path(command[launcher]).name == "pot_launcher.mjs"
    assert Path(command[launcher]).is_file()
    assert command[launcher + 1 :] == [script, "-H", "127.0.0.1", "-p", "0"]
    assert launched.kwargs["cwd"] == str(server_home)
    assert server.unavailable_reason is None


def test_secret_goes_to_the_launcher_and_not_on_the_command_line(server_home):
    proc = _process()
    _, launched, _ = _launch(_server(server_home), proc)
    stdin = proc.stdin.__enter__.return_value
    stdin.write.assert_called_once_with(b"5ec2e7")
    proc.stdin.__exit__.assert_called_once()
    assert not any("5ec2e7" in part for part in launched.args[0])


def test_every_launch_has_its_own_secret(server_home):
    with patch.object(
        pot_server.secrets, "token_hex", side_effect=["one", "two"]
    ) as token:
        urls = {_launch(_server(server_home))[0] for _ in range(2)}
    assert urls == {"http://127.0.0.1:48123/one", "http://127.0.0.1:48123/two"}
    assert token.call_args.args[0] >= 32


@pytest.mark.parametrize(
    ("known", "used"),
    [
        ("--experimental-permission", ["--experimental-permission"]),
        ("--permission --experimental-permission", ["--permission"]),
        ("--permission --allow-net", ["--permission", "--allow-net"]),
    ],
)
def test_node_runs_the_server_with_the_limits_it_knows(server_home, known, used):
    _, launched, _ = _launch(_server(server_home), probe=_node_probe(flags=known))
    limits = [part for part in launched.args[0] if "perm" in part or "net" in part]
    assert limits == used


def test_node_without_limits_is_not_used(server_home):
    server = _server(server_home)
    url, launched, _ = _launch(server, probe=_node_probe(flags=""))
    assert url is None and launched is None
    assert "found v22.23.1" in server.unavailable_reason


def test_server_may_read_only_its_own_files_and_the_launcher(server_home):
    _, launched, _ = _launch(_server(server_home))
    command = launched.args[0]
    readable = [
        Path(part.partition("=")[2])
        for part in command
        if part.startswith("--allow-fs-read=")
    ]
    assert readable == [server_home.resolve(), pot_server._launcher()]
    allowed = {part.partition("=")[0] for part in command if "--allow" in part}
    assert allowed == {"--allow-fs-read", "--allow-addons"}


@pytest.mark.parametrize(
    ("platform", "bundle", "readable"),
    [
        ("linux", "_internal", "_internal"),
        ("darwin", "Contents/Frameworks", "Contents"),
    ],
)
def test_packaged_server_may_read_the_bundle(
    server_home, tmp_path, monkeypatch, platform, bundle, readable
):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / bundle), raising=False)
    monkeypatch.setattr(pot_server.sys, "platform", platform)
    assert pot_server._readable_paths(server_home) == [(tmp_path / readable).resolve()]


def test_second_call_reuses_running_server(server_home):
    server = _server(server_home)
    with (
        patch("subprocess.run", return_value=_node_probe()),
        patch("subprocess.Popen", return_value=_process()) as popen,
        patch.object(pot_server, "_ping", return_value=True),
        patch.object(pot_server.atexit, "register"),
    ):
        first = server.base_url()
        second = server.base_url()
    assert first == second == URL
    popen.assert_called_once()


def test_concurrent_first_calls_launch_once(server_home):
    server = _server(server_home)
    results = []
    gate = threading.Barrier(5)

    def worker():
        gate.wait()
        results.append(server.base_url())

    with (
        patch("subprocess.run", return_value=_node_probe()),
        patch("subprocess.Popen", return_value=_process()) as popen,
        patch.object(pot_server, "_ping", return_value=True),
        patch.object(pot_server.atexit, "register"),
    ):
        threads = [threading.Thread(target=worker) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert results == [URL] * 5
    popen.assert_called_once()


def test_crashed_server_is_relaunched(server_home):
    server = _server(server_home)
    first, second = _process(), _process(b"PORT 48124\n")
    with (
        patch("subprocess.run", return_value=_node_probe()),
        patch("subprocess.Popen", side_effect=[first, second]) as popen,
        patch.object(pot_server, "_ping", return_value=True),
        patch.object(pot_server.atexit, "register"),
    ):
        assert server.base_url() == URL
        first.poll.return_value = 1  # exited
        assert server.base_url() == "http://127.0.0.1:48124/5ec2e7"
    assert popen.call_count == 2


def _assert_failed_once(server, proc, ping=True):
    """The server is given up on, stopped, and not tried again."""
    with (
        patch("subprocess.run", return_value=_node_probe()),
        patch("subprocess.Popen", return_value=proc) as popen,
        patch.object(pot_server, "_ping", return_value=ping) as pinged,
        patch.object(pot_server.atexit, "register"),
    ):
        assert server.base_url() is None
        assert server.base_url() is None
    popen.assert_called_once()
    proc.terminate.assert_called_once()
    assert "did not start" in server.unavailable_reason
    return pinged


def test_server_that_never_answers_is_stopped_and_not_retried(server_home):
    _assert_failed_once(_server(server_home), _process(), ping=False)


def test_server_that_ends_without_a_port_is_not_retried(server_home):
    proc = _process(b"something else\n")
    _assert_failed_once(_server(server_home), proc).assert_not_called()


def test_server_that_never_reports_a_port_is_stopped(server_home):
    silent = threading.Event()
    proc = _process()
    proc.stdout = MagicMock()
    proc.stdout.__iter__.side_effect = lambda: iter(lambda: silent.wait() and b"", b"")
    server = PotServer(lambda: NODE, server_home, startup_timeout=0.05)
    _assert_failed_once(server, proc).assert_not_called()
    silent.set()


def test_node_that_dies_before_taking_the_secret_is_not_retried(server_home):
    proc = _process()
    proc.stdin.__enter__.return_value.write.side_effect = BrokenPipeError
    _assert_failed_once(_server(server_home), proc).assert_not_called()


def test_launch_error_gives_no_url(server_home):
    server = _server(server_home)
    with (
        patch("subprocess.run", return_value=_node_probe()),
        patch("subprocess.Popen", side_effect=OSError("exec format error")),
    ):
        assert server.base_url() is None
    assert "exec format error" in server.unavailable_reason


def test_windows_launch_hides_the_console(server_home):
    server = _server(server_home)
    with (
        patch.object(pot_server.sys, "platform", "win32"),
        patch.object(
            pot_server.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True
        ),
        patch("subprocess.run", return_value=_node_probe()) as run,
        patch("subprocess.Popen", return_value=_process()) as popen,
        patch.object(pot_server, "_ping", return_value=True),
        patch.object(pot_server.atexit, "register"),
    ):
        server.base_url()
    assert popen.call_args.kwargs["creationflags"] == 0x08000000
    assert run.call_args.kwargs["creationflags"] == 0x08000000


def test_frozen_launch_gives_node_the_system_library_path(server_home, monkeypatch):
    monkeypatch.setattr(sys, "_MEIPASS", str(server_home), raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/bundle/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/opt/lib")
    monkeypatch.setenv("DYLD_LIBRARY_PATH", "/bundle/_internal")
    monkeypatch.delenv("DYLD_LIBRARY_PATH_ORIG", raising=False)
    server = _server(server_home)
    with (
        patch("subprocess.run", return_value=_node_probe()) as run,
        patch("subprocess.Popen", return_value=_process()) as popen,
        patch.object(pot_server, "_ping", return_value=True),
        patch.object(pot_server.atexit, "register"),
    ):
        server.base_url()
    for call in (run.call_args, popen.call_args):
        env = call.kwargs["env"]
        assert env["LD_LIBRARY_PATH"] == "/opt/lib"
        assert "DYLD_LIBRARY_PATH" not in env
        assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"


def test_source_launch_passes_the_environment_through(server_home, monkeypatch):
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/lib")
    server = _server(server_home)
    with (
        patch("subprocess.run", return_value=_node_probe()),
        patch("subprocess.Popen", return_value=_process()) as popen,
        patch.object(pot_server, "_ping", return_value=True),
        patch.object(pot_server.atexit, "register"),
    ):
        server.base_url()
    env = popen.call_args.kwargs["env"]
    assert env["LD_LIBRARY_PATH"] == "/opt/lib"
    assert "PYINSTALLER_RESET_ENVIRONMENT" not in env


def test_first_launch_registers_stop_at_exit(server_home):
    server = _server(server_home)
    with (
        patch("subprocess.run", return_value=_node_probe()),
        patch("subprocess.Popen", side_effect=[_process(), _process()]),
        patch.object(pot_server, "_ping", return_value=True),
        patch.object(pot_server.atexit, "register") as register,
    ):
        server.base_url()
        server.stop()
        server.base_url()
    register.assert_called_once_with(server.stop)


# ---------------------------------------------------------------------------
# Stopping
# ---------------------------------------------------------------------------


def _running_server(server_home, proc):
    server = _server(server_home)
    with (
        patch("subprocess.run", return_value=_node_probe()),
        patch("subprocess.Popen", return_value=proc),
        patch.object(pot_server, "_ping", return_value=True),
        patch.object(pot_server.atexit, "register"),
    ):
        server.base_url()
    return server


def test_stop_terminates_the_server(server_home):
    proc = _process()
    server = _running_server(server_home, proc)
    server.stop()
    proc.terminate.assert_called_once()
    proc.wait.assert_called_once()
    proc.kill.assert_not_called()


def test_stop_kills_a_server_that_ignores_terminate(server_home):
    proc = _process()
    proc.wait.side_effect = [subprocess.TimeoutExpired(NODE, 5), 0]
    server = _running_server(server_home, proc)
    server.stop()
    proc.kill.assert_called_once()


def test_stop_skips_a_server_that_already_exited(server_home):
    proc = _process()
    server = _running_server(server_home, proc)
    proc.poll.return_value = 0
    server.stop()
    proc.terminate.assert_not_called()


def test_stop_without_a_server_is_a_no_op(server_home):
    _server(server_home).stop()


# ---------------------------------------------------------------------------
# Locating the server and talking to it
# ---------------------------------------------------------------------------


def test_server_dir_from_source_is_vendor_dir():
    expected = Path(pot_server.__file__).resolve().parent.parent / "vendor"
    assert server_dir() == expected / "bgutil-server"


def test_server_dir_when_frozen_is_bundle_root(tmp_path):
    with (
        patch.object(sys, "frozen", True, create=True),
        patch.object(sys, "_MEIPASS", str(tmp_path), create=True),
    ):
        assert server_dir() == tmp_path / "bgutil-server"


def test_default_directory_is_server_dir():
    assert PotServer(lambda: None).directory == server_dir()


def test_ping_true_when_server_answers():
    response = MagicMock()
    response.__enter__.return_value.status = 200
    opener = MagicMock()
    opener.open.return_value = response
    with patch.object(pot_server, "_OPENER", opener):
        assert pot_server._ping("http://127.0.0.1:48123") is True
    opener.open.assert_called_once_with(
        "http://127.0.0.1:48123/ping", timeout=pot_server._PING_TIMEOUT
    )


def test_ping_false_when_connection_refused():
    opener = MagicMock()
    opener.open.side_effect = OSError("refused")
    with patch.object(pot_server, "_OPENER", opener):
        assert pot_server._ping("http://127.0.0.1:48123") is False


def test_ping_reaches_loopback_despite_a_proxy_in_the_environment(monkeypatch):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/ping" else 404)
            self.end_headers()

        def log_message(self, *args):
            pass

    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    monkeypatch.setenv("no_proxy", "")
    with HTTPServer(("127.0.0.1", 0), Handler) as httpd:
        thread = threading.Thread(target=httpd.handle_request)
        thread.start()
        assert pot_server._ping(f"http://127.0.0.1:{httpd.server_port}") is True
        thread.join()


# ---------------------------------------------------------------------------
# The launcher, run by a real Node.js
# ---------------------------------------------------------------------------

_FAKE_SERVER = """
import http from "node:http";
const attempt = (action) => { try { action(); return "allowed"; }
                              catch (error) { return error.code; } };
const app = (request, response) => {
  const builtin = process.getBuiltinModule;
  response.end(JSON.stringify({
    version: "2.0.2",
    url: request.url,
    args: process.argv.slice(2),
    program: attempt(() => builtin("child_process").execFileSync(process.execPath)),
    write: attempt(() => builtin("fs").writeFileSync(process.argv[1] + ".new", "")),
    read: attempt(() => builtin("fs").readFileSync(process.execPath)),
  }));
};
http.createServer(app).listen({ host: "127.0.0.1", port: "0" });
"""


def _real_node():
    node = shutil.which("node")
    usable = node and pot_server._probe_node(node)[0] >= pot_server.MIN_NODE
    return node if usable else None


@pytest.fixture
def real_server(server_home):
    node = _real_node()
    if node is None:
        assert "CI" not in os.environ, "these tests must not be skipped in CI"
        pytest.skip("needs Node.js 22.12 or newer")
    (server_home / "package.json").write_text('{"type": "module"}')
    (server_home / "build" / "main.js").write_text(_FAKE_SERVER)
    server = PotServer(lambda: node, server_home)
    yield server
    server.stop()


def _get(url):
    try:
        with pot_server._OPENER.open(url, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_server_answers_only_with_the_secret(real_server):
    url = real_server.base_url()
    assert url is not None, real_server.unavailable_reason
    origin = url.removesuffix("/5ec2e7")
    status, body = _get(f"{url}/get_pot?x=1")
    assert status == 200
    assert json.loads(body)["url"] == "/get_pot?x=1"
    for path in ("", "/", "/ping", "/5ec2e/ping", "/5ec2e77/ping", "//5ec2e7/ping"):
        assert _get(f"{origin}{path}") == (403, b"")


def test_server_cannot_start_programs_or_touch_other_files(real_server):
    _, body = _get(f"{real_server.base_url()}/")
    answer = json.loads(body)
    assert answer["args"] == ["-H", "127.0.0.1", "-p", "0"]
    assert {answer[key] for key in ("program", "write", "read")} == {
        "ERR_ACCESS_DENIED"
    }


def test_the_secret_survives_yt_dlps_plugin(server_home, real_server):
    """yt-dlp lowercases the URL on its way to the plugin."""
    with patch.object(pot_server.secrets, "token_hex", return_value=REAL_SECRET):
        url = real_server.base_url()
    assert url is not None, real_server.unavailable_reason
    assert plugin_reaches(url)
    assert not plugin_reaches(url[:-1])


def test_server_starts_when_its_folder_is_reached_through_a_link(
    real_server, server_home, tmp_path_factory
):
    link = tmp_path_factory.mktemp("linked") / "server"
    link.symlink_to(server_home, target_is_directory=True)
    server = PotServer(real_server._node_path, link)
    assert server.base_url() is not None, server.unavailable_reason
    server.stop()


def test_server_output_is_read_to_the_end():
    output = io.BytesIO(b"PORT 48123\nmore\nand more\n")
    ports = queue.Queue()
    pot_server._report_port(output, ports)
    assert output.read() == b""
    assert [ports.get_nowait(), ports.get_nowait()] == [48123, None]


def test_hide_secret_takes_it_out_of_server_urls_only():
    url = f"http://127.0.0.1:48123/{REAL_SECRET}/ping"
    other = f"https://example.com/{'a' * 64}"
    assert (
        pot_server.hide_secret(f"Error reaching GET {url} for {other}")
        == f"Error reaching GET http://127.0.0.1:48123/.../ping for {other}"
    )
