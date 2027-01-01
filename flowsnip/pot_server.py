"""
Local PO token server for yt downloads (ADR 0004).

yt withholds most adaptive streams from web clients unless each request
carries a GVS PO token minted by Google's BotGuard script. The bundled bgutil
server mints them in Node.js; its yt-dlp plugin fetches one per video from the
URL this module hands out.

The server runs whatever script a caller points it at, and other accounts on
the computer can reach loopback ports. So it is started through
pot_launcher.mjs, which answers only requests that carry this session's secret,
and under Node's permission model, which stops it from starting programs and
writing files.
"""

from __future__ import annotations

import atexit
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from typing import IO, Any, Callable

# The first version that can load the server's packages.
MIN_NODE = (22, 12)
_MIN_NODE_TEXT = "Node.js 22.12 or newer"
SERVER_DIR_NAME = "bgutil-server"
_HOST = "127.0.0.1"
_STOP_TIMEOUT = 5.0
_PROBE_TIMEOUT = 10.0
_PING_TIMEOUT = 10.0

# Prints the version and which of these flags this Node.js knows: the
# permission model left its experimental name in 22.13 and 23.5, and limits
# the network too from 25 on.
_NODE_PROBE = (
    "process.version + ' ' + "
    "['--permission', '--experimental-permission', '--allow-net']"
    ".filter((flag) => process.allowedNodeEnvironmentFlags.has(flag)).join(' ')"
)

_SECRET_BYTES = 32
_SECRET_IN_URL = re.compile(
    rf"(http://127\.0\.0\.1:\d+/)[0-9a-f]{{{2 * _SECRET_BYTES}}}"
)

# Loopback only: a proxy from the environment must never see these requests.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def server_dir() -> Path:
    """Where the built server lives: the bundle root when frozen, else vendor/."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS")) / SERVER_DIR_NAME
    return Path(__file__).resolve().parent.parent / "vendor" / SERVER_DIR_NAME


def hide_secret(text: str) -> str:
    """The text with the secret taken out of any server URL, for logs."""
    return _SECRET_IN_URL.sub(r"\1...", text)


def _launcher() -> Path:
    """The script that guards the server; a data file beside this module."""
    return Path(__file__).resolve().with_name("pot_launcher.mjs")


def _readable_paths(directory: Path) -> list[Path]:
    """What the server may read: its own files and the launcher.

    A packaged build is allowed as a whole. On macOS PyInstaller spreads the
    server over Contents/Frameworks and Contents/Resources, linked to each
    other, and Node checks where a link leads.
    """
    if getattr(sys, "frozen", False):
        bundle = Path(getattr(sys, "_MEIPASS")).resolve()
        return [bundle.parent if sys.platform == "darwin" else bundle]
    return [directory, _launcher()]


def _ping(base_url: str) -> bool:
    """True if the server answers its health check."""
    try:
        with _OPENER.open(f"{base_url}/ping", timeout=_PING_TIMEOUT) as response:
            return bool(response.status == 200)
    except OSError:
        return False


def _child_options() -> dict[str, Any]:
    """Popen/run keyword arguments for launching the system's Node.js.

    A frozen build points the library search path at its own bundled
    libraries, which break the system Node (an older libstdc++ on Linux), so
    the user's original path is restored, as yt-dlp does for its own children.
    On Windows the console window is hidden.
    """
    env = os.environ.copy()
    if hasattr(sys, "_MEIPASS"):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        for key in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
            original = env.get(f"{key}_ORIG")
            if original is None:
                env.pop(key, None)
            else:
                env[key] = original
    options: dict[str, Any] = {"env": env}
    if sys.platform == "win32":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW
    return options


def _probe_node(node: str) -> tuple[tuple[int, ...], str, list[str]]:
    """Version, raw version and permission flags of a Node.js executable.

    The version is empty if it can't be read.
    """
    try:
        result = subprocess.run(
            [node, "-p", _NODE_PROBE],
            capture_output=True,
            text=True,
            timeout=_PROBE_TIMEOUT,
            **_child_options(),
        )
    except (OSError, subprocess.SubprocessError):
        return (), "", []
    version, *flags = result.stdout.split() or [""]
    try:
        number = tuple(int(part) for part in version.lstrip("v").split(".")[:2])
    except ValueError:
        return (), version, []
    if "--permission" in flags and "--experimental-permission" in flags:
        flags.remove("--experimental-permission")
    return number, version, flags


def _report_port(stdout: IO[bytes], ports: queue.Queue[int | None]) -> None:
    """Pass on the port the launcher prints; None once the output ends.

    Reads to the end, because output that nobody reads piles up in the server's
    memory.
    """
    for line in stdout:
        if line.startswith(b"PORT "):
            ports.put(int(line.split()[1]))
    ports.put(None)


def _terminate(process: subprocess.Popen[bytes]) -> None:
    """Stop a server process, killing it if it ignores the request."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=_STOP_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class PotServer:
    """Starts the bgutil server on first use and keeps it for the session.

    Failures that cannot fix themselves within a session (no Node, old Node,
    missing server files, a server that never comes up) are remembered, so a
    download never waits on them twice. A server that crashed after starting
    is relaunched.
    """

    def __init__(
        self,
        node_path: Callable[[], str | None],
        directory: Path | None = None,
        *,
        startup_timeout: float = 30.0,
    ) -> None:
        self._node_path = node_path
        # Resolved, because Node checks where a path leads, not what it says.
        self.directory = (directory or server_dir()).resolve()
        self._startup_timeout = startup_timeout
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._url: str | None = None
        self._exit_hook_registered = False
        self.unavailable_reason: str | None = None

    def base_url(self) -> str | None:
        """URL of a running server, launching it if needed; None if unavailable.

        The URL holds the session's secret, so it must not be logged.
        """
        with self._lock:
            if self.unavailable_reason is not None:
                return None
            if self._process is not None and self._process.poll() is None:
                return self._url
            self._process = None
            self._url = None
            self.unavailable_reason = self._launch()
            return self._url

    def stop(self) -> None:
        """Stop the server if it is running."""
        with self._lock:
            process, self._process, self._url = self._process, None, None
        if process is not None:
            _terminate(process)

    def _launch(self) -> str | None:
        """Start the server; return why it is unavailable, or None on success."""
        node = self._node_path()
        if not node:
            return f"{_MIN_NODE_TEXT} was not found"
        number, version, limits = _probe_node(node)
        if number < MIN_NODE or not limits:
            found = f" (found {version})" if version else ""
            return f"{_MIN_NODE_TEXT} is required{found}"
        script = self.directory / "build" / "main.js"
        if not script.is_file():
            return f"the PO token server is not installed ({self.directory})"

        command = [node, *limits, "--allow-addons"]
        command += [
            f"--allow-fs-read={path}" for path in _readable_paths(self.directory)
        ]
        command += [str(_launcher()), str(script), "-H", _HOST, "-p", "0"]
        # Lower case, because yt-dlp lowercases what it passes to its plugins.
        secret = secrets.token_hex(_SECRET_BYTES)
        try:
            process = subprocess.Popen(
                command,
                cwd=str(self.directory),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                **_child_options(),
            )
        except OSError as e:
            return f"the PO token server could not be launched: {e}"
        if not self._exit_hook_registered:
            atexit.register(self.stop)
            self._exit_hook_registered = True

        url = self._wait_until_ready(process, secret)
        if url is None:
            _terminate(process)
            return "the PO token server did not start"
        self._process, self._url = process, url
        return None

    def _wait_until_ready(
        self, process: subprocess.Popen[bytes], secret: str
    ) -> str | None:
        """Hand over the secret; return the server's URL once it answers."""
        assert process.stdin is not None and process.stdout is not None
        try:
            with process.stdin as stdin:
                stdin.write(secret.encode())
        except OSError:
            return None
        ports: queue.Queue[int | None] = queue.Queue()
        threading.Thread(
            target=_report_port, args=(process.stdout, ports), daemon=True
        ).start()
        try:
            port = ports.get(timeout=self._startup_timeout)
        except queue.Empty:
            return None
        if port is None:
            return None
        url = f"http://{_HOST}:{port}/{secret}"
        return url if _ping(url) else None
