"""
What the window shows, worked out without any widgets.

Every piece of text, count and choice on screen is decided here from plain
data, so it can be tested without a display. The GUI module only places
widgets and forwards clicks.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from .config import (
    MIN_LINKS_BOX_HEIGHT,
    VIDEO_QUALITY_PRESETS,
    Config,
    video_quality_display_name,
)
from .download_manager import DownloadItem, DownloadStatus

# One link: http(s)://, no spaces, and no second link run on after it.
_LINK = re.compile(r"^https?://(?!.*https?://)\S+$")
_MAX_DETAIL = 160

ACTION_CANCEL = "cancel"
ACTION_RETRY = "retry"
ACTION_REMOVE = "remove"

ACTION_LABELS: Mapping[str, str] = MappingProxyType(
    {ACTION_CANCEL: "Cancel", ACTION_RETRY: "Retry", ACTION_REMOVE: "Remove"}
)

TONE_ACCENT = "accent"
TONE_GOOD = "good"
TONE_WARN = "warn"
TONE_BAD = "bad"
TONE_MUTED = "muted"

NOT_SET = "Not set"

BROWSER_CHOICES: Mapping[str, str | None] = MappingProxyType(
    {
        NOT_SET: None,
        "Brave": "brave",
        "Chrome": "chrome",
        "Chromium": "chromium",
        "Edge": "edge",
        "Firefox": "firefox",
        "Opera": "opera",
    }
)

AUDIO_QUALITY_CHOICES: Mapping[str, str] = MappingProxyType(
    {
        "Best quality": "best",
        "320 kbps": "320",
        "256 kbps": "256",
        "192 kbps": "192",
        "128 kbps": "128",
        "96 kbps": "96",
    }
)

THEME_CHOICES: Mapping[str, str] = MappingProxyType(
    {"Follow system": "system", "Light": "light", "Dark": "dark"}
)

FREQUENCY_CHOICES: Mapping[str, str] = MappingProxyType(
    {
        "Every launch": "every_launch",
        "Daily": "daily",
        "Weekly": "weekly",
        "Never": "never",
    }
)

FORMAT_VIDEO = "Video"
FORMAT_AUDIO = "Audio"

# Sort order of the queue: what needs the person first, finished work last.
_GROUP_ORDER: Mapping[DownloadStatus, int] = MappingProxyType(
    {
        DownloadStatus.FAILED: 0,
        DownloadStatus.DOWNLOADING: 1,
        DownloadStatus.PAUSED: 2,
        DownloadStatus.PENDING: 2,
        DownloadStatus.COMPLETED: 3,
        DownloadStatus.SKIPPED: 3,
        DownloadStatus.CANCELLED: 3,
    }
)

# (text to look for in a yt-dlp error, what to tell the person instead)
_KNOWN_ERRORS: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("sign in", "login required", "log in", "cookies", "members-only"),
        "Needs sign-in. Choose your browser under Sign-in, then retry.",
    ),
    (
        ("ffmpeg", "ffprobe"),
        "ffmpeg was not found. Install ffmpeg, then retry.",
    ),
    (
        (
            "urlopen error",
            "timed out",
            "name resolution",
            "getaddrinfo",
            "connection reset",
            "network is unreachable",
        ),
        "Could not reach the site. Check your connection, then retry.",
    ),
    (
        ("unsupported url",),
        "This site or link is not supported.",
    ),
    (
        ("no space left",),
        "The disk is full. Free some space, then retry.",
    ),
    (
        ("permission denied",),
        "FlowSnip may not write to that folder. Choose another under Save to.",
    ),
)


def key_for(choices: Mapping[str, str | None], value: str | None, default: str) -> str:
    """Return the label shown for a stored value, or ``default`` if unknown."""
    for label, stored in choices.items():
        if stored == value:
            return label
    return default


@dataclass(frozen=True)
class LinkCheck:
    """The links box, split into what can be downloaded and what cannot."""

    links: tuple[str, ...]
    problems: tuple[tuple[int, str], ...]

    @property
    def problem_text(self) -> str:
        """One sentence naming the first bad line, or "" when all lines are fine."""
        if not self.problems:
            return ""
        line, text = self.problems[0]
        shown = text if len(text) <= 60 else text[:57] + "..."
        message = f'Line {line} is not a link: "{shown}". Fix it or remove it.'
        more = len(self.problems) - 1
        if more:
            message += f" {more} more {_plural(more, 'line has', 'lines have')} "
            message += "the same problem."
        return message


def _plural(count: int, one: str, many: str) -> str:
    return one if count == 1 else many


def check_links(text: str) -> LinkCheck:
    """Split pasted text into links and the lines that are not links.

    A link is a line starting with http:// or https:// and holding no spaces.
    Repeated links are kept once, in the order first seen.
    """
    links: list[str] = []
    problems: list[tuple[int, str]] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if is_link(line):
            if line not in links:
                links.append(line)
        else:
            problems.append((number, line))
    return LinkCheck(tuple(links), tuple(problems))


# What the links box does after a paste (see after_paste).
PASTE_NEW_LINE = "new_line"
PASTE_NEXT_LINE = "next_line"
PASTE_STAY = "stay"


def is_link(text: str) -> bool:
    """True for a line check_links would queue: http(s)://, no spaces."""
    return bool(_LINK.match(text.strip()))


def after_paste(text: str, line: int, column: int) -> str:
    """Where the cursor goes after a paste, so the next link can follow at once.

    ``text`` is the whole box; ``line`` (from 1) and ``column`` (from 0) are
    the cursor. Only a valid link with the cursor at its end moves on: to an
    empty line already below it, or else to a new line. Anything else stays
    put for the person to fix.
    """
    lines = text.split("\n")
    current = lines[line - 1] if 0 < line <= len(lines) else ""
    if current[column:].strip() or not is_link(current):
        return PASTE_STAY
    if line < len(lines) and not lines[line].strip():
        return PASTE_NEXT_LINE
    return PASTE_NEW_LINE


def download_button_label(link_count: int) -> str:
    """Label of the main button: it says how many links it will take."""
    if link_count <= 0:
        return "Download"
    return f"Download {link_count} {_plural(link_count, 'link', 'links')}"


def format_size(byte_count: int) -> str:
    """Bytes as a short size, e.g. 1.84 GB, 412 MB, 96 KB."""
    if byte_count >= 1024**3:
        return f"{byte_count / 1024**3:.2f} GB"
    if byte_count >= 1024**2:
        return f"{byte_count / 1024**2:.0f} MB"
    return f"{byte_count / 1024:.0f} KB"


def short_path(path: Path | str, home: Path | None = None) -> str:
    """A folder path with the home folder written as ~."""
    path = Path(path)
    home = home or Path.home()
    try:
        return str(Path("~") / path.relative_to(home))
    except ValueError:
        return str(path)


def plain_error(message: str) -> str:
    """Turn a yt-dlp error into what happened and what to do next."""
    lowered = message.lower()
    for needles, advice in _KNOWN_ERRORS:
        if any(needle in lowered for needle in needles):
            return advice
    first_line = next(
        (line.strip() for line in message.splitlines() if line.strip()), ""
    )
    first_line = re.sub(r"^ERROR:\s*", "", first_line)
    if not first_line:
        return "The download failed and the site gave no reason. Retry it."
    if len(first_line) > _MAX_DETAIL:
        first_line = first_line[: _MAX_DETAIL - 3] + "..."
    return first_line


def fit(text: str, max_chars: int) -> str:
    """Shorten text to ``max_chars`` characters, ending in ... when cut."""
    if len(text) <= max_chars:
        return text
    return text[: max(max_chars - 3, 0)].rstrip() + "..."


# The queue table: each column's heading and fixed width. The title column
# has no width of its own; it takes what the others leave.
QUEUE_COLUMNS: tuple[tuple[str, int], ...] = (
    ("#", 36),
    ("Title", 0),
    ("Status", 96),
    ("Progress", 130),
    ("Size", 124),
    ("Speed", 78),
    ("Action", 134),
)
# Padding, grid lines and the scrollbar around the table.
TABLE_CHROME = 64
MIN_TITLE_WIDTH = 140
# What the window needs besides the links box: the buttons and a few table rows.
ROOM_BELOW_LINKS_BOX = 470


def title_column_width(main_width: int) -> int:
    """The width left for the title column of the queue table."""
    fixed = sum(width for _, width in QUEUE_COLUMNS)
    return max(MIN_TITLE_WIDTH, main_width - fixed - TABLE_CHROME)


def row_text_widths(main_width: int) -> tuple[int, int]:
    """How many characters of a row's title and detail fit in the queue.

    Both sit in the title column and wrap: the title over two lines, the
    detail under it over three.
    """
    width = title_column_width(main_width)
    return 2 * (width // 8), 3 * (width // 6)


def links_box_height(wanted: int, window_height: int) -> int:
    """The links box height to show: what was asked for, if the window has room."""
    most = max(MIN_LINKS_BOX_HEIGHT, window_height - ROOM_BELOW_LINKS_BOX)
    return max(MIN_LINKS_BOX_HEIGHT, min(wanted, most))


@dataclass(frozen=True)
class RowView:
    """Everything one queue row shows."""

    status: str
    tone: str
    title: str
    detail: str
    progress: float
    percent: str
    speed: str
    actions: tuple[str, ...]
    size: str = ""


def _progress_size(item: DownloadItem) -> str:
    if item.total_bytes <= 0:
        return ""
    return f"{format_size(item.downloaded_bytes)} of {format_size(item.total_bytes)}"


def _done_detail(item: DownloadItem) -> str:
    parts: list[str] = []
    if item.resolution:
        parts.append(item.resolution)
    if item.output_path is not None and item.output_path.name:
        parts.append(item.output_path.name)
    return " · ".join(parts)


def _done_size(item: DownloadItem) -> str:
    if item.total_bytes > 0:
        return format_size(item.total_bytes)
    return item.file_size


def row_view(item: DownloadItem, queue_paused: bool = False) -> RowView:
    """Work out what a queue row shows for a download in its current state."""
    title = item.title or item.url
    fraction = min(max(item.progress / 100.0, 0.0), 1.0)
    status = item.status

    if status == DownloadStatus.DOWNLOADING:
        if item.progress >= 100:
            label, percent = "Finishing", ""
        elif item.progress > 0:
            label, percent = "Downloading", f"{item.progress:.0f}%"
        else:
            label, percent = "Starting", ""
        return RowView(
            label,
            TONE_ACCENT,
            title,
            item.resolution,
            fraction,
            percent,
            item.speed if 0 < item.progress < 100 else "",
            (ACTION_CANCEL,),
            _progress_size(item),
        )
    if status == DownloadStatus.COMPLETED:
        return RowView(
            "Done",
            TONE_GOOD,
            title,
            _done_detail(item),
            1.0,
            "",
            "",
            (ACTION_REMOVE,),
            _done_size(item),
        )
    if status == DownloadStatus.SKIPPED:
        return RowView(
            "Skipped",
            TONE_MUTED,
            title,
            "Already in the folder",
            1.0,
            "",
            "",
            (ACTION_REMOVE,),
        )
    if status == DownloadStatus.FAILED:
        return RowView(
            "Failed",
            TONE_BAD,
            title,
            plain_error(item.error_message),
            0.0,
            "",
            "",
            (ACTION_RETRY, ACTION_REMOVE),
        )
    if status == DownloadStatus.CANCELLED:
        return RowView("Cancelled", TONE_MUTED, title, "", 0.0, "", "", ())
    paused = queue_paused or status == DownloadStatus.PAUSED
    detail = "Trying again" if item.retry_count and not paused else ""
    return RowView(
        "Paused" if paused else "Waiting",
        TONE_WARN if paused else TONE_MUTED,
        title,
        detail,
        0.0,
        "",
        "",
        (ACTION_CANCEL,),
    )


def sort_key(item: DownloadItem) -> tuple[int, float]:
    """Queue order: failed first, then running, waiting, finished; oldest first."""
    return (_GROUP_ORDER[item.status], item.created_at)


@dataclass(frozen=True)
class Counts:
    """How many downloads are in each state."""

    downloading: int = 0
    waiting: int = 0
    done: int = 0
    failed: int = 0

    @property
    def total(self) -> int:
        return self.downloading + self.waiting + self.done + self.failed

    @property
    def summary(self) -> str:
        """The status line, e.g. "3 downloading · 2 waiting · 8 in all"."""
        if self.total == 0:
            return "Nothing in the queue"
        parts = [
            f"{count} {word}"
            for count, word in (
                (self.downloading, "downloading"),
                (self.waiting, "waiting"),
                (self.done, "done"),
                (self.failed, "failed"),
            )
            if count
        ]
        parts.append(f"{self.total} in all")
        return " · ".join(parts)

    @property
    def title_suffix(self) -> str:
        """The part of the window title after the app name."""
        if self.downloading:
            return f"{self.downloading} downloading"
        return "Media Downloader"


def count_items(items: Iterable[DownloadItem]) -> Counts:
    """Count downloads by the four states the status line reports."""
    downloading = waiting = done = failed = 0
    for item in items:
        if item.status == DownloadStatus.DOWNLOADING:
            downloading += 1
        elif item.status in (DownloadStatus.PENDING, DownloadStatus.PAUSED):
            waiting += 1
        elif item.status in (DownloadStatus.COMPLETED, DownloadStatus.SKIPPED):
            done += 1
        elif item.status == DownloadStatus.FAILED:
            failed += 1
    return Counts(downloading, waiting, done, failed)


def queue_button(is_running: bool, is_paused: bool, counts: Counts) -> tuple[str, bool]:
    """Label and enabled state of the one button that starts or pauses the queue."""
    if not is_running:
        return ("Start queue", counts.waiting > 0)
    if is_paused:
        return ("Resume queue", True)
    return ("Pause queue", True)


def quality_choices(audio_only: bool, current_video: str) -> list[str]:
    """The Quality list: bitrates for audio, resolutions for video.

    A video format set outside the presets (for example with --quality) is
    listed as "Custom" so the list can show what is in force.
    """
    if audio_only:
        return list(AUDIO_QUALITY_CHOICES)
    names = list(VIDEO_QUALITY_PRESETS)
    current = video_quality_display_name(current_video)
    if current not in names:
        names.append(current)
    return names


def quality_label(config: Config) -> str:
    """The Quality choice in force for the selected format."""
    if config.download.audio_only:
        return key_for(
            AUDIO_QUALITY_CHOICES, config.download.audio_quality, "Best quality"
        )
    return video_quality_display_name(config.download.video_quality)


def options_summary(config: Config, home: Path | None = None) -> str:
    """One line naming the options in force, shown when the rail is hidden."""
    download = config.download
    parts = [
        FORMAT_AUDIO if download.audio_only else FORMAT_VIDEO,
        quality_label(config),
        "Subtitles on" if config.ytdl.embed_subs else "Subtitles off",
        short_path(download.download_directory, home),
    ]
    browser = key_for(BROWSER_CHOICES, download.cookies_from_browser, NOT_SET)
    if browser != NOT_SET:
        parts.append(f"Cookies from {browser}")
    if download.cookies_file:
        parts.append(f"Cookie file {Path(download.cookies_file).name}")
    return " · ".join(parts)


def ytdlp_status(
    version: str, state: str, new_version: str = "", detail: str = ""
) -> str:
    """The quiet yt-dlp line in the status bar.

    ``state`` is one of: idle, off, checking, up_to_date, updated,
    updated_next_start, failed.
    """
    if state == "off":
        return f"yt-dlp {version}, automatic updates are off"
    if state == "checking":
        return f"yt-dlp {version}, checking for updates"
    if state == "up_to_date":
        return f"yt-dlp {version}, up to date"
    if state == "updated":
        return f"yt-dlp {new_version}, updated automatically just now"
    if state == "updated_next_start":
        return (
            f"yt-dlp {version}. Version {new_version} is ready and will be used "
            "the next time FlowSnip starts"
        )
    if state == "failed":
        reason = detail or "no reason given"
        return f"yt-dlp {version}. Could not update: {reason}"
    return f"yt-dlp {version}"
