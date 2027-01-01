"""
Download manager for FlowSnip.

Handles parallel downloads, queue management, and error handling for yt-dlp operations.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from queue import Empty, Queue
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import urlparse
from uuid import uuid4

from .config import (
    CUSTOM_VIDEO_QUALITY,
    VIDEO_CONTAINER,
    VIDEO_FORMAT_SORT,
    video_quality_display_name,
)
from .pot_server import PotServer, hide_secret

if TYPE_CHECKING:
    from .config import Config


def _find_program(name: str) -> str | None:
    """Full path of a program on PATH, never from the current folder.

    On Windows shutil.which tries the current folder before PATH, so a file
    named node.exe beside the user's downloads would be run.
    """
    if sys.platform == "win32":
        name += ".exe"
    for directory in os.get_exec_path():
        if os.path.isabs(directory):
            found = shutil.which(os.path.join(directory, name))
            if found:
                return found
    return None


def _find_js_runtime() -> dict | None:
    """Find a JS runtime for yt-dlp's n-challenge solver.

    Returns a js_runtimes dict suitable for yt-dlp (e.g. {"node": {"path": "..."}}),
    or None if no supported runtime is found.

    Set FLOWSNIP_NODE_PATH=/path/to/node to override automatic detection.
    """
    # Explicit override via environment variable
    explicit = os.environ.get("FLOWSNIP_NODE_PATH")
    if explicit and os.path.isfile(explicit):
        return {"node": {"path": explicit}}

    # Prefer Node.js - check PATH first, then common Windows install locations.
    node = _find_program("node") or _find_program("nodejs")
    if node:
        return {"node": {"path": node}}

    for candidate in [
        r"C:\Program Files\nodejs\node.exe",
        r"C:\Program Files (x86)\nodejs\node.exe",
        os.path.expanduser(r"~\AppData\Roaming\nvm\current\node.exe"),
    ]:
        if os.path.exists(candidate):
            return {"node": {"path": candidate}}

    # Deno as a fallback
    deno = _find_program("deno")
    if deno:
        return {"deno": {"path": deno}}

    return None


# Lazy accessors - avoid import-time cost of loading yt_dlp and probing the filesystem.
_UNSET = object()
_JS_RUNTIME = _UNSET  # populated on first download via _get_js_runtime()
_yt_dlp_module = None  # populated on first download via _get_yt_dlp()


def _get_yt_dlp() -> Any:
    """Return the yt_dlp module, importing it on the first call."""
    global _yt_dlp_module
    if _yt_dlp_module is None:
        import yt_dlp as _m

        _yt_dlp_module = _m
    return _yt_dlp_module


class _CookieText(io.StringIO):
    """A cookie file's text, which yt-dlp's error messages call by its path."""

    def __init__(self, path: str) -> None:
        self._path = os.path.expandvars(os.path.expanduser(path))
        # Not strict, so that yt-dlp is the one to say what is wrong with it.
        super().__init__(Path(self._path).read_text("utf-8", errors="replace"))

    def __repr__(self) -> str:
        return repr(self._path)


# yt-dlp loads its plugins when the first session opens, and two threads doing
# that at once can lose the PO token plugin.
_session_lock = threading.Lock()


def _new_session(opts: dict[str, Any]) -> Any:
    """Open a yt-dlp session that leaves the user's files alone.

    Given a cookie file's path, yt-dlp writes the session's cookies back to it
    on closing and creates a missing file, so a path chosen by someone else
    would be filled with cookies chosen by a website. Given the text, it writes
    nothing. A file that can't be read counts as no cookies, as yt-dlp treats it.

    Without js_runtimes yt-dlp looks for deno itself, on Windows in the current
    folder first.
    """
    opts = {"js_runtimes": {}, **opts}
    cookie_file = opts.pop("cookiefile", None)
    if cookie_file:
        with contextlib.suppress(OSError):
            opts["cookiefile"] = _CookieText(cookie_file)
    with _session_lock:
        return _get_yt_dlp().YoutubeDL(opts)


def _get_js_runtime() -> dict | None:
    """Return the JS runtime dict (or None), detecting it on the first call."""
    global _JS_RUNTIME
    if _JS_RUNTIME is _UNSET:
        _JS_RUNTIME = _find_js_runtime()
    return _JS_RUNTIME  # type: ignore[return-value]


def _node_path() -> str | None:
    """Path of the detected Node.js runtime; the PO token server needs Node."""
    runtime = _get_js_runtime() or {}
    path: str | None = runtime.get("node", {}).get("path")
    return path


_YOUTUBE_DOMAINS = ("youtube.com", "youtu.be", "youtube-nocookie.com")


def _is_youtube_url(url: str) -> bool:
    """True for yt hosts and their subdomains (www, m, music)."""
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith(f".{d}") for d in _YOUTUBE_DOMAINS)


def _bundled_ffmpeg_dir() -> str | None:
    """Directory holding the ffmpeg shipped inside a packaged build, if any.

    PyInstaller unpacks bundled data next to the app (sys._MEIPASS), which is
    not on PATH, so yt-dlp has to be told where ffmpeg is or every
    video+audio merge fails.
    """
    if not getattr(sys, "frozen", False):
        return None
    for directory in (getattr(sys, "_MEIPASS", None), os.path.dirname(sys.executable)):
        if directory and any(
            os.path.isfile(os.path.join(directory, name))
            for name in ("ffmpeg", "ffmpeg.exe")
        ):
            return directory
    return None


# Keywords that indicate a video requires authentication
_AUTH_KEYWORDS = frozenset(
    [
        "login required",
        "sign in",
        "sign-in",
        "private video",
        "members only",
        "age-restricted",
        "age restricted",
        "this video is private",
        "confirm your age",
        "requires payment",
        "join to watch",
        "not available",
        "unavailable",
    ]
)

MAX_HISTORY = 200  # max items kept in completed_downloads / failed_downloads

# Upper bound of DownloadConfig.max_parallel_downloads. The executor is sized
# to it so a limit raised in Settings takes effect without a restart; the
# queue thread enforces the configured limit.
MAX_PARALLEL = 10

QUEUE_POLL_SECONDS = 0.5  # how often the queue thread looks for work

# Titles are looked up a few at a time, after the links are already queued,
# so pasting many links never waits on one network call per link.
TITLE_LOOKUP_WORKERS = 3


class LoginRequiredError(Exception):
    """The video needs a signed-in session and no cookie source is configured.

    Trying again cannot succeed until the user changes a setting.
    """


# Substrings of a browser-cookie extraction failure (browser running, DB locked).
_COOKIE_DB_ERRORS = ("could not copy", "database", "locked")


def _selected_formats(info: dict[str, Any]) -> list[dict[str, Any]]:
    """The formats yt-dlp chose in a processed info dict, in merge order."""
    return info.get("requested_formats") or [info]


def _video_rank(info: dict[str, Any]) -> tuple[int, float, int, int, float]:
    """Rank a video selection the way VIDEO_FORMAT_SORT ranks single streams.

    Resolution, then fps, then source preference (yt Premium's enhanced
    streams), then direct streams, then total bitrate. HLS bitrates are peak
    values, not averages, so a selection with HLS parts can't be compared on
    bitrate with an all-direct one; the direct one wins the tie.
    """
    selected = _selected_formats(info)
    height = max(
        _display_height(f.get("height") or 0, f.get("width")) for f in selected
    )
    fps = max(f.get("fps") or 0 for f in selected)
    source = max(f.get("source_preference") or 0 for f in selected)
    direct = int(all(f.get("protocol") in ("https", "http") for f in selected))
    bitrate = sum(f.get("tbr") or 0 for f in selected)
    return height, fps, source, direct, bitrate


def _audio_rank(info: dict[str, Any]) -> tuple[int, float, int, int, float]:
    """Rank an audio-only selection: a pure audio stream first, then its bitrate.

    A mode without audio-only formats falls back to a combined video stream,
    whose resolution and bitrate say nothing about its audio.
    """
    selected = _selected_formats(info)
    pure_audio = all(f.get("vcodec") == "none" for f in selected)
    bitrate = max(f.get("abr") or f.get("tbr") or 0 for f in selected)
    return int(pure_audio), 0, 0, 0, bitrate


class _ModeLogger:
    """yt-dlp logger that names the access mode on errors.

    One mode failing is expected when another succeeds, so its error must not
    read as if the download failed.
    """

    def __init__(self, inner: Any, label: str) -> None:
        self._inner = inner
        self._label = label

    def debug(self, msg: str) -> None:
        self._inner.debug(msg)

    def info(self, msg: str) -> None:
        self._inner.info(msg)

    def warning(self, msg: str) -> None:
        self._inner.warning(msg)

    def error(self, msg: str) -> None:
        self._inner.error(f"[{self._label}] {msg.removeprefix('ERROR: ')}")


@dataclass
class _Candidate:
    """One access mode's extraction result, ready to download."""

    label: str
    mode_opts: dict[str, Any]
    session: Any
    info: dict[str, Any]
    rank: tuple[int, float, int, int, float]

    @property
    def is_playlist(self) -> bool:
        return self.info.get("_type") in ("playlist", "multi_video")


def _display_height(height: int, width: int | None = None) -> int:
    """Resolution class of a frame, independent of aspect ratio and orientation.

    A 1920x1012 cinemascope frame is 1080p and a 1080x1920 portrait frame is
    1080p: take the short side, or the 16:9 height implied by the long side if
    that is larger.
    """
    if not width:
        return height
    short_side, long_side = sorted((width, height))
    return max(short_side, round(long_side * 9 / 16))


def _height_to_label(height: int, width: int | None = None) -> str:
    """Convert a frame size to a human-readable resolution label."""
    height = _display_height(height, width)
    if height >= 4320:
        return "8K"
    if height >= 2160:
        return "4K"
    if height >= 1440:
        return "1440p"
    if height >= 1080:
        return "1080p"
    if height >= 720:
        return "720p"
    if height >= 480:
        return "480p"
    if height >= 360:
        return "360p"
    if height >= 240:
        return "240p"
    return f"{height}p"


class DownloadStatus(Enum):
    """Status of a download item."""

    PENDING = "pending"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    FAILED = "failed"
    PAUSED = "paused"
    CANCELLED = "cancelled"


@dataclass
class DownloadItem:
    """Represents a single download item."""

    id: str = field(default_factory=lambda: str(uuid4()))
    url: str = ""
    title: str = ""
    status: DownloadStatus = DownloadStatus.PENDING
    progress: float = 0.0
    speed: str = ""
    file_size: str = ""
    downloaded_bytes: int = 0
    total_bytes: int = 0
    error_message: str = ""
    retry_count: int = 0
    already_exists: bool = False
    resolution: str = ""
    output_path: Path | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    completed_at: float | None = None

    @property
    def name(self) -> str:
        """What to call the item: its title, or its link until that is known."""
        return self.title or self.url


class DownloadManager:
    """Manages download operations with queue and parallel processing."""

    @staticmethod
    def is_valid_url(url: str) -> bool:
        """Basic URL validation: only check for http(s) scheme, allow all domains."""
        import re

        return bool(re.match(r"^https?://", url))

    def _extract_title(self, url: str) -> str:
        """Extract video title. Returns '__error__:message' on failure."""
        # Attempt 1: browser cookies (signed in, so restricted videos resolve)
        if self.config.download.cookies_from_browser:
            try:
                opts: dict[str, Any] = {
                    "quiet": True,
                    "cookiesfrombrowser": (
                        self.config.download.cookies_from_browser,
                        None,
                        None,
                        None,
                    ),
                }
                opts["remote_components"] = ["ejs:github"]
                if _get_js_runtime():
                    opts["js_runtimes"] = _get_js_runtime()
                with _new_session(opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                    return info.get("title", "") or ""
            except Exception:
                pass

        # Attempt 2: default yt-dlp with optional cookie file (works for public videos)
        try:
            opts2: dict[str, Any] = {"quiet": True}
            opts2["remote_components"] = ["ejs:github"]
            if _get_js_runtime():
                opts2["js_runtimes"] = _get_js_runtime()
            if self.config.download.cookies_file:
                opts2["cookiefile"] = self.config.download.cookies_file
            with _new_session(opts2) as ydl:
                info = ydl.extract_info(url, download=False)
                return info.get("title", "") or ""
        except Exception as e:
            return f"__error__:Failed to fetch info: {e}"

    def __init__(
        self,
        config: Config,
        progress_callback: Callable[[str, Any], None] | None = None,
    ):
        """Initialize the download manager."""
        self.config = config
        self.progress_callback = progress_callback

        # Download queues
        self.pending_queue: Queue[DownloadItem] = Queue()
        self.active_downloads: dict[str, DownloadItem] = {}
        self.completed_downloads: list[DownloadItem] = []
        self.failed_downloads: list[DownloadItem] = []

        # Threading. The queue thread, the UI thread and whichever thread adds
        # downloads all touch the collections above and download_tasks; _lock
        # guards them. Callbacks are never invoked while it is held.
        self._lock = threading.RLock()
        self.executor = ThreadPoolExecutor(max_workers=MAX_PARALLEL)
        self.download_tasks: dict[str, Any] = {}
        # Links waiting for a title lookup, worked through by daemon threads
        # started on first use: a lookup stuck in yt-dlp never delays exit.
        self._titles: Queue[DownloadItem] = Queue()
        self._title_workers: list[threading.Thread] = []
        self._closing = False

        # Control flags
        self.is_running = False
        self.is_paused = False
        self._stop_event = threading.Event()
        self._force_shutdown = False

        # Background thread for queue management
        self.queue_thread: threading.Thread | None = None

        # PO token server for yt, started on first use (ADR 0004)
        self.pot_server = PotServer(_node_path)
        self._pot_hint_lock = threading.Lock()
        self._pot_hint_logged = False

    def add_download(self, url: str) -> str:
        """Queue a link at once; its title is looked up in the background."""
        if not self.is_valid_url(url):
            self._log(f"Invalid or unsupported URL: {url}")
            return ""

        download_item = DownloadItem(url=url)
        self.pending_queue.put(download_item)
        self._emit("download_added", download_item)
        self._queue_title_lookup(download_item)
        return download_item.id

    def _queue_title_lookup(self, download_item: DownloadItem) -> None:
        with self._lock:
            if not self._title_workers:
                self._title_workers = [
                    threading.Thread(
                        target=self._title_worker,
                        name=f"flowsnip-title-{number}",
                        daemon=True,
                    )
                    for number in range(TITLE_LOOKUP_WORKERS)
                ]
                for worker in self._title_workers:
                    worker.start()
        self._titles.put(download_item)

    def _title_worker(self) -> None:
        """Background thread: look up titles until the process ends."""
        while True:
            download_item = self._titles.get()
            try:
                if not self._closing:
                    self._look_up_title(download_item)
            except Exception as e:
                with contextlib.suppress(Exception):
                    self._log(f"Could not look up {download_item.url}: {e}")
            finally:
                self._titles.task_done()

    def _look_up_title(self, download_item: DownloadItem) -> None:
        """Name a queued item, unless its download got there first."""
        # A started download names the item from its own probe; a cancelled
        # one needs no name.
        if download_item.title or download_item.status != DownloadStatus.PENDING:
            return
        title = self._extract_title(download_item.url)
        if title.startswith("__error__:"):
            # The row keeps showing the link, and the download's own probe
            # may still find the title.
            self._log(title[10:])
            return
        self._set_title(download_item, title)

    def _set_title(self, download_item: DownloadItem, title: str) -> None:
        """Name an item that has no title yet; the first name found wins."""
        with self._lock:
            if download_item.title or not title:
                return
            download_item.title = title
        self._emit("download_titled", download_item)

    def add_multiple_downloads(self, urls: list[str]) -> list[str]:
        """Add multiple downloads to the queue after validating URLs."""
        download_ids = []
        for url in urls:
            download_id = self.add_download(url)
            if download_id:
                download_ids.append(download_id)
        return download_ids

    def start_downloads(self) -> None:
        """Start the download manager."""
        with self._lock:
            if self.is_running:
                return

            self.is_running = True
            self.is_paused = False
            self._force_shutdown = False
            # A fresh event per run: a queue thread from before the last stop
            # keeps seeing its own event set and cannot be revived by this.
            self._stop_event = stop_event = threading.Event()

            self.queue_thread = threading.Thread(
                target=self._queue_manager, args=(stop_event,), daemon=True
            )
            self.queue_thread.start()

    def pause_downloads(self) -> None:
        """Pause all downloads."""
        self.is_paused = True
        if self.progress_callback:
            self.progress_callback("downloads_paused", None)

    def resume_downloads(self) -> None:
        """Resume paused downloads."""
        self.is_paused = False
        if self.progress_callback:
            self.progress_callback("downloads_resumed", None)

    def stop_downloads(self) -> None:
        """Stop all downloads; items still waiting stay queued."""
        with self._lock:
            self.is_running = False
            self._stop_event.set()
            self._force_shutdown = True

            # Marking the items cancelled is what makes their workers give up
            # (see _aborted); a running future cannot be cancelled.
            cancelled = list(self.active_downloads.values())
            for download_item in cancelled:
                download_item.status = DownloadStatus.CANCELLED
            for future in self.download_tasks.values():
                future.cancel()
            self.download_tasks.clear()
            self.active_downloads.clear()

            stopped_executor = self.executor
            self.executor = ThreadPoolExecutor(max_workers=MAX_PARALLEL)

        stopped_executor.shutdown(wait=False)

        for download_item in cancelled:
            self._emit("download_cancelled", download_item)
        self._emit("downloads_stopped", None)

    def shutdown(self) -> None:
        """Stop everything for app exit. Safe to call in any state; never raises."""
        self.is_running = False
        self._stop_event.set()
        for download_id in list(self.active_downloads):
            with contextlib.suppress(Exception):
                self.cancel_download(download_id)
        with contextlib.suppress(Exception):
            self.executor.shutdown(wait=False)
        # Lookups still waiting are skipped; one already running ends with
        # the process, as its thread is a daemon.
        self._closing = True
        with contextlib.suppress(Exception):
            self.close()

    def cancel_download(self, download_id: str) -> None:
        """Cancel a download that is running or still waiting in the queue."""
        with self._lock:
            download_item = self.active_downloads.pop(download_id, None)
            future = self.download_tasks.pop(download_id, None)
            if future is not None:
                future.cancel()
            if download_item is None:
                download_item = self._take_pending(download_id)
            if download_item is None:
                return
            download_item.status = DownloadStatus.CANCELLED

        self._emit("download_cancelled", download_item)

    def _take_pending(self, download_id: str) -> DownloadItem | None:
        """Remove and return a waiting item, or None if it is not in the queue."""
        with self.pending_queue.mutex:
            waiting: deque[DownloadItem] = self.pending_queue.queue
            for download_item in waiting:
                if download_item.id == download_id:
                    waiting.remove(download_item)
                    return download_item
        return None

    def retry_download(self, download_id: str) -> None:
        """Retry a failed download."""
        with self._lock:
            download_item = next(
                (item for item in self.failed_downloads if item.id == download_id),
                None,
            )
            if download_item is None:
                return
            self.failed_downloads.remove(download_item)

            download_item.status = DownloadStatus.PENDING
            download_item.progress = 0.0
            download_item.error_message = ""
            download_item.retry_count = 0
            self.pending_queue.put(download_item)

        self._log(f"Retrying download: {download_item.name}")
        self._emit("download_retried", download_item)

    def remove_download(self, download_id: str, from_queue: str = "failed") -> None:
        """Remove a download from the specified queue."""
        with self._lock:
            if from_queue == "failed":
                self.failed_downloads = [
                    item for item in self.failed_downloads if item.id != download_id
                ]
            elif from_queue == "completed":
                self.completed_downloads = [
                    item for item in self.completed_downloads if item.id != download_id
                ]

        self._emit("download_removed", {"id": download_id, "queue": from_queue})

    def get_queue_status(self) -> dict[str, Any]:
        """Get a snapshot of all queues."""
        with self._lock:
            return {
                "pending_count": self.pending_queue.qsize(),
                "active_count": len(self.active_downloads),
                "completed_count": len(self.completed_downloads),
                "failed_count": len(self.failed_downloads),
                "is_running": self.is_running,
                "is_paused": self.is_paused,
                "active_downloads": list(self.active_downloads.values()),
                "failed_downloads": list(self.failed_downloads),
                "completed_downloads": list(self.completed_downloads),
            }

    def _queue_manager(self, stop_event: threading.Event | None = None) -> None:
        """Background thread that manages the download queue until stopped."""
        stop_event = stop_event or self._stop_event
        while self.is_running and not stop_event.is_set() and not self._force_shutdown:
            try:
                self._start_next_download(stop_event)
                self._process_completed_tasks()
            except Exception as e:
                self._log(f"Error in queue manager: {e}")
            stop_event.wait(timeout=QUEUE_POLL_SECONDS)

    def _start_next_download(self, stop_event: threading.Event) -> None:
        """Start the next waiting item if a download slot is free."""
        with self._lock:
            # Checked under the lock stop_downloads takes, so an item is never
            # taken off the queue once a stop has been requested.
            if (
                stop_event.is_set()
                or self.is_paused
                or len(self.active_downloads)
                >= self.config.download.max_parallel_downloads
            ):
                return
            try:
                download_item = self.pending_queue.get_nowait()
            except Empty:
                return
            self._start_download(download_item)

        self._emit("download_started", download_item)
        self._log(f"Starting download: {download_item.name}")

    def _process_completed_tasks(self) -> None:
        """Move finished download futures into completed or failed lists."""
        events: list[tuple[str, Any]] = []
        with self._lock:
            finished = [
                download_id
                for download_id, future in self.download_tasks.items()
                if future.done()
            ]
            for download_id in finished:
                future = self.download_tasks.pop(download_id)
                # A cancelled or stopped item is no longer active: whatever
                # its worker ended with is not reported.
                download_item = self.active_downloads.pop(download_id, None)
                if download_item is not None:
                    events.extend(self._settle(download_item, future))

        for event, payload in events:
            self._emit(event, payload)

    def _settle(
        self, download_item: DownloadItem, future: Any
    ) -> list[tuple[str, Any]]:
        """Record how a finished download ended; return the events to announce."""
        try:
            # Raises whatever the worker raised.
            future.result()
        except Exception as e:
            download_item.error_message = str(e)
            download_item.retry_count += 1

            if (
                not isinstance(e, LoginRequiredError)
                and download_item.retry_count <= self.config.download.retry_attempts
            ):
                download_item.status = DownloadStatus.PENDING
                download_item.progress = 0.0
                self.pending_queue.put(download_item)
                return [("download_retrying", download_item)]

            download_item.status = DownloadStatus.FAILED
            self.failed_downloads.append(download_item)
            del self.failed_downloads[:-MAX_HISTORY]
            message = (
                f"Download failed: {download_item.name} - {download_item.error_message}"
            )
            return [
                ("download_failed", download_item),
                ("log_message", {"message": message}),
            ]

        download_item.status = (
            DownloadStatus.SKIPPED
            if download_item.already_exists
            else DownloadStatus.COMPLETED
        )
        download_item.completed_at = time.time()
        self.completed_downloads.append(download_item)
        del self.completed_downloads[:-MAX_HISTORY]
        res = f" [{download_item.resolution}]" if download_item.resolution else ""
        message = f"Download completed: {download_item.name}{res}"
        return [
            ("download_completed", download_item),
            ("log_message", {"message": message}),
        ]

    def _start_download(self, download_item: DownloadItem) -> None:
        """Mark an item active and hand it to a worker thread."""
        with self._lock:
            download_item.status = DownloadStatus.DOWNLOADING
            download_item.started_at = time.time()
            self.active_downloads[download_item.id] = download_item
            self.download_tasks[download_item.id] = self.executor.submit(
                self._download_worker, download_item
            )

    def _make_ydl_logger(self, download_item: DownloadItem | None = None) -> Any:
        """Create a yt-dlp compatible logger object."""
        last_logged_percent = [-1]  # list used as mutable container for closure

        def logger(_: Any, msg: str | None) -> None:
            """Capture yt-dlp log output (yt-dlp passes self as first arg)."""
            if msg:
                import re

                ansi_escape = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
                clean_msg = hide_secret(ansi_escape.sub("", msg).strip())

                # Strip ETA from yt-dlp progress lines
                clean_msg = re.sub(r"\s+ETA\s+[\d:]+", "", clean_msg)

                # Convert speed units in log messages from MiB/s to Mbps
                if "MiB/s" in clean_msg:
                    try:
                        speed_match = re.search(r"(\d+\.?\d*)\s*MiB/s", clean_msg)
                        if speed_match:
                            speed_value = float(speed_match.group(1))
                            speed_mbps = speed_value * 8.388608
                            clean_msg = clean_msg.replace(
                                f"{speed_value}MiB/s", f"{speed_mbps:.1f}Mbps"
                            )
                            clean_msg = clean_msg.replace(
                                f"{speed_value} MiB/s", f"{speed_mbps:.1f} Mbps"
                            )
                    except Exception:  # pragma: no cover
                        clean_msg = clean_msg.replace("MiB/s", "Mbps")
                elif "KiB/s" in clean_msg:
                    try:
                        speed_match = re.search(r"(\d+\.?\d*)\s*KiB/s", clean_msg)
                        if speed_match:
                            speed_value = float(speed_match.group(1))
                            speed_mbps = speed_value * 0.008192
                            clean_msg = clean_msg.replace(
                                f"{speed_value}KiB/s", f"{speed_mbps:.1f}Mbps"
                            )
                            clean_msg = clean_msg.replace(
                                f"{speed_value} KiB/s", f"{speed_mbps:.1f} Mbps"
                            )
                    except Exception:  # pragma: no cover
                        clean_msg = clean_msg.replace("KiB/s", "Kbps")

                if download_item and "has already been downloaded" in clean_msg:
                    download_item.already_exists = True

                # Filter out excessive download progress lines - only log every 5%
                if clean_msg.startswith("[download]") and "%" in clean_msg:
                    try:
                        percent_str = clean_msg.split("%")[0].split()[-1]
                        current_percent = int(float(percent_str))
                        if (
                            current_percent % 5 == 0
                            and current_percent != last_logged_percent[0]
                        ):
                            last_logged_percent[0] = current_percent
                            if self.progress_callback:
                                self.progress_callback(
                                    "log_message", {"message": clean_msg}
                                )
                    except (ValueError, IndexError):
                        if self.progress_callback:
                            self.progress_callback(
                                "log_message", {"message": clean_msg}
                            )
                else:
                    if self.progress_callback:
                        self.progress_callback("log_message", {"message": clean_msg})

        log_obj = type(
            "Logger",
            (),
            {"debug": logger, "info": logger, "warning": logger, "error": logger},
        )()
        return log_obj

    def _make_progress_hook(
        self, download_item: DownloadItem
    ) -> Callable[[dict[str, Any]], None]:
        """Create a yt-dlp progress hook for the given download item."""
        last_milestone = [-1]  # mutable container for closure

        def progress_hook(d: dict[str, Any]) -> None:
            if self._aborted(download_item):
                # The only point at which a running yt-dlp download can be
                # interrupted; without it a cancelled item downloads to the end.
                from yt_dlp.utils import DownloadCancelled

                raise DownloadCancelled("cancelled")

            if d["status"] == "downloading":
                fragment_index = d.get("fragment_index")
                fragment_count = d.get("fragment_count")

                if (
                    fragment_index is not None
                    and fragment_count is not None
                    and fragment_count > 0
                ):
                    download_item.progress = (fragment_index / fragment_count) * 100.0
                else:
                    # Parsed before assigning: the UI thread reads this field.
                    try:
                        download_item.progress = float(
                            d.get("_percent_str", "0%").replace("%", "")
                        )
                    except (ValueError, TypeError):
                        download_item.progress = 0.0

                import re

                ansi_escape = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

                speed_str = d.get("_speed_str", "")
                speed_str = ansi_escape.sub("", speed_str).strip()

                if speed_str and "MiB/s" in speed_str:
                    try:
                        speed_value = float(speed_str.replace("MiB/s", "").strip())
                        speed_mbps = speed_value * 8.388608
                        download_item.speed = f"{speed_mbps:.1f} Mbps"
                    except (ValueError, TypeError):
                        download_item.speed = speed_str.replace("MiB/s", "Mbps")
                elif speed_str and "KiB/s" in speed_str:
                    try:
                        speed_value = float(speed_str.replace("KiB/s", "").strip())
                        speed_mbps = speed_value * 0.008192
                        download_item.speed = f"{speed_mbps:.1f} Mbps"
                    except (ValueError, TypeError):
                        download_item.speed = speed_str.replace("KiB/s", "Kbps")
                else:
                    download_item.speed = speed_str

                download_item.downloaded_bytes = d.get("downloaded_bytes", 0)
                download_item.total_bytes = d.get("total_bytes", 0) or d.get(
                    "total_bytes_estimate", 0
                )

                # Log progress at 25% milestones to the activity log
                pct = int(download_item.progress)
                milestone = (pct // 25) * 25
                if milestone > 0 and milestone != last_milestone[0]:
                    last_milestone[0] = milestone
                    speed_info = (
                        f" @ {download_item.speed}" if download_item.speed else ""
                    )
                    if self.progress_callback:
                        self.progress_callback(
                            "log_message",
                            {
                                "message": f"[{milestone}%] {download_item.name}{speed_info}"
                            },
                        )

                if self.progress_callback:
                    self.progress_callback("download_progress", download_item)

            elif d["status"] == "finished":
                download_item.progress = 100.0
                download_item.output_path = Path(d.get("filename", ""))
                info_dict = d.get("info_dict") or {}
                height = info_dict.get("height") or 0
                if height:
                    download_item.resolution = _height_to_label(
                        height, info_dict.get("width")
                    )

                if self.progress_callback:
                    self.progress_callback("download_progress", download_item)

        return progress_hook

    def _build_base_opts(
        self, download_item: DownloadItem, progress_hook: Any, log_obj: Any
    ) -> dict[str, Any]:
        """Assemble the base yt-dlp options dict shared across all download strategies."""
        base_opts: dict[str, Any] = {
            "outtmpl": str(
                self.config.download.download_directory / "%(title)s [%(id)s].%(ext)s"
            ),
            "progress_hooks": [progress_hook],
            "no_warnings": False,
            "logger": log_obj,
            "socket_timeout": 60,
            "retries": 2,
            "sleep_interval": 1,
            "max_sleep_interval": 5,
            "concurrent_fragment_downloads": 1,
            "nooverwrites": True,
        }
        # Required for harder n-challenges (e.g. members-only content).
        # Without this, yt-dlp falls back to clients that don't honour browser cookies.
        base_opts["remote_components"] = ["ejs:github"]
        if _get_js_runtime():
            base_opts["js_runtimes"] = _get_js_runtime()
        # Without a PO token, videos requiring login are capped far below
        # their best formats (ADR 0004).
        if _is_youtube_url(download_item.url):
            pot_url = self._po_token_server_url()
            if pot_url:
                base_opts["extractor_args"] = {
                    "youtubepot-bgutilhttp": {"base_url": [pot_url]}
                }

        if self.config.download.audio_only:
            quality = self.config.download.audio_quality
            # Only a number is a cap; yt-dlp refuses a filter on a word.
            capped = quality.isdecimal()
            cap = f"bestaudio[abr<={quality}]/" if capped else ""
            base_opts["format"] = f"{cap}bestaudio/best"
            base_opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    # "0" is the best variable bitrate. Given no number, ffmpeg
                    # makes 128 kbps, worse than the 320 kbps choice.
                    "preferredquality": quality if capped else "0",
                }
            ]
        else:
            video_quality = self.config.download.video_quality
            base_opts["format"] = video_quality
            # A custom format string is the user's own choice: leave its
            # ranking and container to yt-dlp's defaults.
            if video_quality_display_name(video_quality) != CUSTOM_VIDEO_QUALITY:
                base_opts["format_sort"] = list(VIDEO_FORMAT_SORT)
                base_opts["merge_output_format"] = VIDEO_CONTAINER

        if self.config.ytdl.write_info_json:
            base_opts["writeinfojson"] = True
        if self.config.ytdl.write_description:
            base_opts["writedescription"] = True
        if self.config.ytdl.embed_subs:
            base_opts["writesubtitles"] = True
            base_opts["writeautomaticsub"] = True
        if self.config.ytdl.add_metadata:
            base_opts["addmetadata"] = True

        ffmpeg_dir = _bundled_ffmpeg_dir()
        if ffmpeg_dir:
            base_opts["ffmpeg_location"] = ffmpeg_dir

        return base_opts

    def _po_token_server_url(self) -> str | None:
        """The PO token server's URL; says once per session why there is none."""
        url = self.pot_server.base_url()
        if url is None:
            with self._pot_hint_lock:
                if self._pot_hint_logged:
                    return None
                self._pot_hint_logged = True
            self._log(
                f"No yt PO token ({self.pot_server.unavailable_reason}): "
                "videos requiring login may download below their best quality."
            )
        return url

    def close(self) -> None:
        """Release session resources when the app exits."""
        self.pot_server.stop()

    def _emit(self, event: str, payload: Any) -> None:
        """Send an event to the listener, if there is one."""
        if self.progress_callback:
            self.progress_callback(event, payload)

    def _log(self, message: str) -> None:
        """Send a line to the activity log, if anyone is listening."""
        self._emit("log_message", {"message": message})

    def _aborted(self, download_item: DownloadItem) -> bool:
        """True once the item was cancelled or all downloads were stopped."""
        return (
            download_item.status == DownloadStatus.CANCELLED
            or self._stop_event.is_set()
        )

    def _close_quietly(self, session: Any) -> None:
        """Close a yt-dlp session without letting cleanup fail a finished download."""
        try:
            session.close()
        except Exception as e:
            self._log(f"Could not close a yt-dlp session cleanly: {e}")

    def _access_modes(self) -> list[tuple[str, dict[str, Any]]]:
        """Every configured way to reach a video, in tie-break order."""
        browser = self.config.download.cookies_from_browser
        cookie_file = self.config.download.cookies_file
        modes: list[tuple[str, dict[str, Any]]] = []
        if browser:
            modes.append(
                (
                    f"signed in via {browser}",
                    {"cookiesfrombrowser": (browser, None, None, None)},
                )
            )
        modes.append(("signed out", {}))
        if cookie_file:
            modes.append(("cookie file", {"cookiefile": cookie_file}))
        return modes

    def _rank(self, info: dict[str, Any]) -> tuple[int, float, int, int, float]:
        """Rank one access mode's format selection for the current download type."""
        if self.config.download.audio_only:
            return _audio_rank(info)
        return _video_rank(info)

    def _probe_access_modes(
        self,
        download_item: DownloadItem,
        base_opts: dict[str, Any],
        sessions: contextlib.ExitStack,
    ) -> tuple[list[_Candidate], list[tuple[str, str]]]:
        """Extract the video once per access mode; a failing mode never blocks the rest.

        yt serves signed-in and signed-out sessions through different player
        clients, and which of them can see the top resolutions changes over time,
        so each mode's own format selection is kept for comparison (ADR 0003).
        """
        candidates: list[_Candidate] = []
        failures: list[tuple[str, str]] = []
        modes = self._access_modes()
        for label, mode_opts in modes:
            if self._aborted(download_item):
                break
            # Playlist entries stay unresolved here, so a playlist URL isn't
            # extracted in full once per mode before anything downloads.
            probe_opts = {**base_opts, **mode_opts, "extract_flat": "in_playlist"}
            if len(modes) > 1:
                probe_opts["logger"] = _ModeLogger(base_opts["logger"], label)
            try:
                session = _new_session(probe_opts)
                sessions.callback(self._close_quietly, session)
                info = session.extract_info(download_item.url, download=False)
                if not info:
                    raise Exception("yt-dlp returned no video information")
                rank = self._rank(info)
            except Exception as e:
                failures.append((label, str(e)))
                if "cookiesfrombrowser" in mode_opts and any(
                    marker in str(e).lower() for marker in _COOKIE_DB_ERRORS
                ):
                    self._log(
                        f"Could not extract cookies from "
                        f"{self.config.download.cookies_from_browser} "
                        "(close the browser and try again). Falling back..."
                    )
                continue
            candidates.append(_Candidate(label, mode_opts, session, info, rank))
        return candidates, failures

    def _no_access_error(self, failures: list[tuple[str, str]]) -> Exception:
        """Build the error raised when no access mode could extract the video."""
        has_cookie_source = bool(
            self.config.download.cookies_from_browser
            or self.config.download.cookies_file
        )
        if not has_cookie_source and any(
            keyword in message.lower()
            for _, message in failures
            for keyword in _AUTH_KEYWORDS
        ):
            return LoginRequiredError(
                "This video requires yt login. "
                "Set a browser in Settings > Browser Cookies (recommended), "
                "or export a cookies.txt file."
            )
        return self._ytdlp_error(failures)

    @staticmethod
    def _ytdlp_error(failures: list[tuple[str, str]]) -> Exception:
        """Combine per-mode failures into one error, naming modes only if several."""
        if len(failures) == 1:
            return Exception(f"yt-dlp error: {failures[0][1]}")
        return Exception(
            "yt-dlp error: "
            + "; ".join(f"{label}: {message}" for label, message in failures)
        )

    def _rank_candidates(self, candidates: list[_Candidate]) -> list[_Candidate]:
        """Order candidates best first; equal ranks keep the configured mode order."""
        playlists = [c for c in candidates if c.is_playlist]
        if playlists:
            # Entries aren't resolved, so there is nothing to compare, and a mode
            # that sees the playlist beats one that fell back to a single video.
            return playlists
        # sorted() is stable, so equal ranks keep the configured mode order.
        ranked = sorted(candidates, key=lambda c: c.rank, reverse=True)
        if not self.config.download.audio_only:
            self._report_mode_disagreement(candidates, ranked[0])
        return ranked

    def _report_mode_disagreement(
        self, candidates: list[_Candidate], best: _Candidate
    ) -> None:
        """Say so when access modes offer different resolutions, so a gap is never silent."""
        if len({c.rank[0] for c in candidates}) < 2:
            return
        offers = "; ".join(
            f"{c.label} offers {_height_to_label(c.rank[0])}" for c in candidates
        )
        self._log(f"Quality check: {offers} - using {best.label}")

    @staticmethod
    def _output_video_height(session: Any, result: dict[str, Any] | None) -> int:
        """Resolution class of the video actually written to disk; 0 if unknown.

        Read with ffprobe from the finished file, not from yt-dlp's format
        metadata, so a mismatch between the two can be noticed.
        """
        paths = [
            d.get("filepath") for d in (result or {}).get("requested_downloads") or []
        ]
        paths = [path for path in paths if path and os.path.isfile(path)]
        if not paths:
            return 0
        from yt_dlp.postprocessor import FFmpegPostProcessor

        ffprobe = FFmpegPostProcessor(session)
        if not ffprobe.probe_available:
            return 0
        height = 0
        for path in paths:
            try:
                streams = ffprobe.get_metadata_object(path).get("streams") or []
            except Exception:
                continue
            for stream in streams:
                if stream.get("codec_type") != "video":
                    continue
                if (stream.get("disposition") or {}).get("attached_pic"):
                    continue  # embedded cover art, not the video
                height = max(
                    height,
                    _display_height(stream.get("height") or 0, stream.get("width")),
                )
        return height

    def _check_delivered_quality(
        self,
        download_item: DownloadItem,
        candidate: _Candidate,
        result: dict[str, Any] | None,
    ) -> None:
        """Warn if the file on disk is below the resolution that was selected."""
        if self.config.download.audio_only or candidate.is_playlist:
            return
        selected = candidate.rank[0]
        delivered = self._output_video_height(candidate.session, result)
        if delivered and delivered < selected:
            self._log(
                f"Quality warning: {download_item.name} was delivered at "
                f"{_height_to_label(delivered)} but {_height_to_label(selected)} "
                "was selected"
            )

    def _download_candidate(
        self,
        download_item: DownloadItem,
        candidate: _Candidate,
        base_opts: dict[str, Any],
        attempt: int,
    ) -> dict[str, Any] | None:
        """Download one access mode's result; return yt-dlp's processed info."""
        if candidate.is_playlist:
            # Let yt-dlp resolve and download entries one at a time, as before.
            opts = {**base_opts, **candidate.mode_opts}
            ydl = _new_session(opts)
            try:
                ydl.download([download_item.url])
            finally:
                self._close_quietly(ydl)
            return None
        result: dict[str, Any] | None
        if attempt == 0:
            # Reuses the probe's session and info dict: no second extraction.
            result = candidate.session.process_ie_result(candidate.info, download=True)
        else:
            # A fallback starts after an earlier attempt ran for a while; extract
            # again so its signed media URLs haven't expired.
            result = candidate.session.extract_info(download_item.url, download=True)
        return result

    def _download_best(
        self,
        download_item: DownloadItem,
        ranked: list[_Candidate],
        base_opts: dict[str, Any],
    ) -> None:
        """Download the best-ranked candidate, falling back down the ranking on failure."""
        from yt_dlp.utils import YoutubeDLError

        failures: list[tuple[str, str]] = []
        for index, candidate in enumerate(ranked):
            # A failed attempt may have flagged or labelled a different file.
            download_item.already_exists = False
            download_item.resolution = ""
            try:
                result = self._download_candidate(
                    download_item, candidate, base_opts, index
                )
            except YoutubeDLError as e:
                if self._aborted(download_item):
                    return
                failures.append((candidate.label, str(e)))
                if index + 1 < len(ranked):
                    self._log(
                        f"Download via {candidate.label} failed - trying "
                        f"{ranked[index + 1].label}"
                    )
                continue
            self._check_delivered_quality(download_item, candidate, result)
            return
        raise self._ytdlp_error(failures)

    def _name_from_probe(
        self, download_item: DownloadItem, candidate: _Candidate
    ) -> None:
        """Give an item still waiting for its title the one its probe found."""
        self._set_title(download_item, candidate.info.get("title") or "")

    def _download_worker(self, download_item: DownloadItem) -> None:
        """Probe every access mode, then download the one offering the best quality."""
        log_obj = self._make_ydl_logger(download_item)
        progress_hook = self._make_progress_hook(download_item)
        base_opts = self._build_base_opts(download_item, progress_hook, log_obj)

        with contextlib.ExitStack() as sessions:
            candidates, failures = self._probe_access_modes(
                download_item, base_opts, sessions
            )
            if self._aborted(download_item):
                return
            if not candidates:
                raise self._no_access_error(failures)
            self._name_from_probe(download_item, candidates[0])
            ranked = self._rank_candidates(candidates)
            self._download_best(download_item, ranked, base_opts)

    def __del__(self) -> None:
        """Cleanup when the manager is destroyed."""
        if hasattr(self, "is_running") and self.is_running:
            self._force_shutdown = True
            self._stop_event.set()
            if hasattr(self, "executor"):
                self.executor.shutdown(wait=False)
