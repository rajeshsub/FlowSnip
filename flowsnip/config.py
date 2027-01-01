"""
Configuration management for FlowSnip.

Handles loading, saving, and validation of application settings using Pydantic.
Supports both file-based configuration and command-line overrides.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import json
import os
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings

CUSTOM_VIDEO_QUALITY = "Custom"

# Bump when the disclaimer text changes; the GUI asks for agreement again
# while UIConfig.disclaimer_accepted is below this.
DISCLAIMER_VERSION = 1

# The appearance modes CustomTkinter understands.
THEMES: tuple[str, ...] = ("system", "light", "dark")
_LEGACY_THEMES: dict[str, str] = {"auto": "system"}

MIN_WINDOW_WIDTH, MAX_WINDOW_WIDTH = 900, 7680
MIN_WINDOW_HEIGHT, MAX_WINDOW_HEIGHT = 600, 4320
# The links box: three lines at least, ten by default.
MIN_LINKS_BOX_HEIGHT, MAX_LINKS_BOX_HEIGHT = 64, 4000
DEFAULT_LINKS_BOX_HEIGHT = 204


def _capped_preset(height: int, fallback_to_best: bool) -> str:
    """Highest stream at or below ``height``, whatever its codec or container."""
    spec = f"bestvideo[height<={height}]+bestaudio/best[height<={height}]"
    return f"{spec}/best" if fallback_to_best else spec


# Resolution decides first; VIDEO_FORMAT_SORT picks among streams of equal
# resolution. Filtering on container (e.g. [ext=mp4]) ahead of resolution
# silently capped VP9-only 4K and 1440p uploads at 1080p.
VIDEO_QUALITY_PRESETS: Mapping[str, str] = MappingProxyType(
    {
        "Best Quality": "bestvideo+bestaudio/best",
        "8K (4320p)": _capped_preset(4320, fallback_to_best=True),
        "4K (2160p)": _capped_preset(2160, fallback_to_best=True),
        "1440p": _capped_preset(1440, fallback_to_best=True),
        "1080p": _capped_preset(1080, fallback_to_best=True),
        "720p": _capped_preset(720, fallback_to_best=False),
        "480p": _capped_preset(480, fallback_to_best=False),
        "360p": _capped_preset(360, fallback_to_best=False),
        "240p": _capped_preset(240, fallback_to_best=False),
    }
)


def _legacy_mp4_first_preset(height: int, fallback_to_best: bool) -> str:
    """Preset strings shipped up to v0.1.4, still present in saved configs."""
    mp4_first = (
        f"bestvideo[height<={height}][ext=mp4]+bestaudio[ext=m4a]"
        f"/bestvideo[height<={height}]+bestaudio"
    )
    if fallback_to_best:
        return f"{mp4_first}/best[ext=mp4]/best"
    return f"{mp4_first}/best[ext=mp4][height<={height}]/best[height<={height}]"


_LEGACY_VIDEO_QUALITY: dict[str, str] = {
    "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best": (
        VIDEO_QUALITY_PRESETS["Best Quality"]
    ),
    **{
        _legacy_mp4_first_preset(height, fallback): VIDEO_QUALITY_PRESETS[name]
        for name, height, fallback in (
            ("8K (4320p)", 4320, True),
            ("4K (2160p)", 2160, True),
            ("1440p", 1440, True),
            ("1080p", 1080, True),
            ("720p", 720, False),
            ("480p", 480, False),
            ("360p", 360, False),
            ("240p", 240, False),
        )
    },
}


# How yt-dlp ranks streams for preset video downloads, most important first:
#   lang        original-language audio, before any dub
#   res, fps    highest resolution, then frame rate
#   hdr:12      HDR over SDR when both exist (yt-dlp's own default)
#   acodec:aac  stereo AAC over Opus and E-AC-3: native to MP4 and playable
#               everywhere (browsers can't decode E-AC-3)
#   source      yt Premium's enhanced-bitrate streams over regular ones
#   proto       direct (https) streams over HLS, whose listed bitrates are
#               peaks: an HLS VP9 stream listed at 3.8 Mbps was the same
#               1.7 Mbps encode as its DASH twin
#   quality     yt's quality class, which ranks DRC audio below normal
#   br          then the highest bitrate, whatever the codec
# yt-dlp's default ranks codec (AV1 > VP9 > H.264) above bitrate, which picks
# yt's AV1 encode even when it is a fraction of the VP9 or H.264 bitrate
# at the same resolution and visibly worse.
VIDEO_FORMAT_SORT: tuple[str, ...] = (
    "lang",
    "res",
    "fps",
    "hdr:12",
    "acodec:aac",
    "source",
    "proto",
    "quality",
    "br",
)

# Merged preset video downloads are saved as MP4; VP9 and AV1 are copied in
# as-is. A single pre-merged stream keeps its own container.
VIDEO_CONTAINER = "mp4"


def video_quality_display_name(format_string: str) -> str:
    """Return the preset name for a format string, or "Custom" if none matches."""
    for name, preset in VIDEO_QUALITY_PRESETS.items():
        if preset == format_string:
            return name
    return CUSTOM_VIDEO_QUALITY


def normalize_theme(theme: str) -> str:
    """Map a theme name from an older version to its current name."""
    return _LEGACY_THEMES.get(theme, theme)


# Download settings an import leaves alone. They say where FlowSnip reads and
# writes on this computer and whose sign-in it uses, so someone else's file
# must not set them.
NOT_IMPORTED = frozenset({"download_directory", "cookies_file", "cookies_from_browser"})


class DownloadConfig(BaseModel):
    """Configuration for download behavior."""

    max_parallel_downloads: int = Field(default=3, ge=1, le=10)
    download_directory: Path = Field(default=Path.home() / "Downloads" / "FlowSnip")
    video_quality: str = Field(default=VIDEO_QUALITY_PRESETS["Best Quality"])
    audio_only: bool = Field(default=False)
    audio_quality: str = Field(default="best")
    retry_attempts: int = Field(default=2, ge=1, le=5)
    cookies_file: str | None = Field(default=None)
    cookies_from_browser: str | None = Field(default=None)

    @field_validator("video_quality")
    @classmethod
    def migrate_legacy_video_quality(cls, v: str) -> str:
        """Replace preset strings saved by older versions with their current form."""
        return _LEGACY_VIDEO_QUALITY.get(v, v)

    @field_validator("download_directory")
    @classmethod
    def validate_download_directory(cls, v: Path) -> Path:
        """Ensure download directory exists."""
        v.mkdir(parents=True, exist_ok=True)
        return v


class UIConfig(BaseModel):
    """Configuration for UI appearance and behavior."""

    theme: str = Field(default="dark")
    window_width: int = Field(default=1200)
    window_height: int = Field(default=800)
    links_box_height: int = Field(default=DEFAULT_LINKS_BOX_HEIGHT)
    auto_start_downloads: bool = Field(default=True)
    show_progress_details: bool = Field(default=True)
    minimize_to_tray: bool = Field(default=False)
    auto_remove_completed: bool = Field(default=False)
    disclaimer_accepted: int = Field(default=0)

    @field_validator("theme")
    @classmethod
    def validate_theme(cls, v: str) -> str:
        """Accept the supported themes, mapping names saved by older versions."""
        v = normalize_theme(v)
        if v not in THEMES:
            raise ValueError(f"theme must be one of {THEMES}")
        return v

    @field_validator("window_width")
    @classmethod
    def clamp_window_width(cls, v: int) -> int:
        """Pull a saved width into range instead of refusing to start."""
        return max(MIN_WINDOW_WIDTH, min(MAX_WINDOW_WIDTH, v))

    @field_validator("window_height")
    @classmethod
    def clamp_window_height(cls, v: int) -> int:
        """Pull a saved height into range instead of refusing to start."""
        return max(MIN_WINDOW_HEIGHT, min(MAX_WINDOW_HEIGHT, v))

    @field_validator("links_box_height")
    @classmethod
    def clamp_links_box_height(cls, v: int) -> int:
        """Pull a saved links box height into range instead of refusing to start."""
        return max(MIN_LINKS_BOX_HEIGHT, min(MAX_LINKS_BOX_HEIGHT, v))


class YtdlConfig(BaseModel):
    """Configuration for yt-dlp specific options."""

    extract_flat: bool = Field(default=False)
    write_info_json: bool = Field(default=False)
    write_description: bool = Field(default=False)
    embed_subs: bool = Field(default=True)
    add_metadata: bool = Field(default=True)
    custom_args: list[str] = Field(default_factory=list)


class UpdateConfig(BaseModel):
    """Configuration for the auto-updater."""

    check_flowsnip: bool = Field(default=True)
    check_ytdlp: bool = Field(default=True)
    frequency: str = Field(default="daily")
    last_checked: datetime | None = Field(default=None)

    @field_validator("frequency")
    @classmethod
    def validate_frequency(cls, v: str) -> str:
        allowed = {"every_launch", "daily", "weekly", "never"}
        if v not in allowed:
            raise ValueError(f"frequency must be one of {allowed}")
        return v


class Config(BaseSettings):
    """Main configuration class for FlowSnip."""

    download: DownloadConfig = Field(default_factory=DownloadConfig)
    ui: UIConfig = Field(default_factory=UIConfig)
    ytdl: YtdlConfig = Field(default_factory=YtdlConfig)
    updates: UpdateConfig = Field(default_factory=UpdateConfig)

    model_config = {
        "env_prefix": "FLOWSNIP_",
        "env_nested_delimiter": "__",
        "case_sensitive": False,
    }

    def save_to_file(self, config_path: str | Path) -> None:
        """Save configuration to a JSON file, replacing it atomically.

        The new content goes to a temporary file beside the target and is
        renamed over it, so a crash or a full disk mid-write leaves the old
        file intact instead of a truncated one.
        """
        config_path = Path(config_path)
        config_path.parent.mkdir(parents=True, exist_ok=True)

        # Convert to dict and handle Path objects
        config_dict = self.model_dump(mode="json")
        self._convert_paths_to_strings(config_dict)

        temp_path = config_path.with_name(f".{config_path.name}.{uuid4().hex}.tmp")
        try:
            with open(temp_path, "x", encoding="utf-8") as f:
                json.dump(config_dict, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, config_path)
        except BaseException:
            with contextlib.suppress(OSError):
                temp_path.unlink()
            raise
        _fsync_directory(config_path.parent)

    @classmethod
    def load_from_file(cls, config_path: str | Path) -> Config:
        """Load configuration from a JSON file."""
        config_path = Path(config_path)

        if not config_path.exists():
            return cls()

        with open(config_path, "r", encoding="utf-8") as f:
            config_data = json.load(f)

        return cls(**config_data)

    @classmethod
    def load_for_import(cls, config_path: str | Path) -> Config:
        """Load an exported settings file, without the settings in NOT_IMPORTED.

        They are dropped before validation, because validating a download
        directory creates it. Only known sections are taken, because
        BaseSettings also accepts arguments that read other files.
        """
        with open(config_path, "r", encoding="utf-8") as f:
            config_data = json.load(f)
        if not isinstance(config_data, dict):
            raise ValueError("no settings in it")
        download = config_data.get("download")
        if isinstance(download, dict):
            for name in NOT_IMPORTED:
                download.pop(name, None)
        known = {
            name: config_data[name] for name in cls.model_fields if name in config_data
        }
        # Raises ValueError for text that could be read but never saved again.
        json.dumps(known, ensure_ascii=False).encode("utf-8")
        imported = cls(**known)
        quality = imported.download.video_quality
        if video_quality_display_name(quality) == CUSTOM_VIDEO_QUALITY:
            # A hostile format string can hang yt-dlp, and the window with it.
            imported.download.video_quality = DownloadConfig().video_quality
        return imported

    @classmethod
    def load_or_default(cls, config_path: str | Path) -> tuple[Config, str | None]:
        """Load configuration, falling back to defaults if the file is unusable.

        Returns the configuration and, if the file had to be set aside, a
        one-sentence warning for the user. A file that cannot be read, is not
        valid JSON or fails validation is renamed to ``<name>.bad``.
        """
        config_path = Path(config_path)
        try:
            return cls.load_from_file(config_path), None
        except (OSError, ValueError, TypeError):
            pass

        backup_path = config_path.with_name(f"{config_path.name}.bad")
        try:
            os.replace(config_path, backup_path)
        except OSError:
            return cls(), (
                f"Your settings file {config_path} could not be read or moved "
                "aside, so FlowSnip is using default settings."
            )
        return cls(), (
            "Your settings file could not be read, so FlowSnip is using default "
            f"settings and kept the old file as {backup_path}."
        )

    def apply_settings_from(self, other: Config) -> None:
        """Adopt another configuration's settings, keeping this installation's own.

        Window size, disclaimer agreement and the time of the last update
        check describe this installation, not a preference, so they stay. So do
        the settings in NOT_IMPORTED.
        """
        kept = {
            "download": NOT_IMPORTED,
            "ui": {
                "window_width",
                "window_height",
                "links_box_height",
                "disclaimer_accepted",
            },
            "updates": {"last_checked"},
        }
        for section_name in ("download", "ytdl", "ui", "updates"):
            mine = getattr(self, section_name)
            theirs = getattr(other, section_name)
            for field_name in type(mine).model_fields:
                if field_name not in kept.get(section_name, ()):
                    setattr(
                        mine, field_name, copy.deepcopy(getattr(theirs, field_name))
                    )

    def _convert_paths_to_strings(self, obj: dict | list | Any) -> None:
        """Recursively convert Path objects to strings for JSON serialization."""
        if isinstance(obj, dict):
            for key, value in obj.items():
                if isinstance(value, Path):
                    obj[key] = str(value)
                elif isinstance(value, (dict, list)):
                    self._convert_paths_to_strings(value)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                if isinstance(item, Path):
                    obj[i] = str(item)
                elif isinstance(item, (dict, list)):
                    self._convert_paths_to_strings(item)

    def update_from_args(self, args: argparse.Namespace) -> None:
        """Update configuration from command line arguments."""
        if hasattr(args, "download_dir") and args.download_dir:
            self.download.download_directory = Path(args.download_dir)

        if hasattr(args, "quality") and args.quality:
            self.download.video_quality = args.quality

        if hasattr(args, "audio_only") and args.audio_only is not None:
            self.download.audio_only = args.audio_only

        if hasattr(args, "audio_quality") and args.audio_quality:
            self.download.audio_quality = args.audio_quality

        if hasattr(args, "max_parallel") and args.max_parallel:
            self.download.max_parallel_downloads = args.max_parallel

        if hasattr(args, "theme") and args.theme:
            self.ui.theme = normalize_theme(args.theme)


def _fsync_directory(directory: Path) -> None:
    """Make a rename inside ``directory`` durable, where the platform allows.

    Windows cannot open a directory for this and some filesystems refuse to
    sync one; the rename itself has already happened either way.
    """
    with contextlib.suppress(OSError):
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def get_default_config_path() -> Path:
    """Get the default configuration file path."""
    config_dir = Path.home() / ".config" / "flowsnip"
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir / "config.json"


def create_arg_parser() -> argparse.ArgumentParser:
    """Create and configure the command line argument parser."""
    parser = argparse.ArgumentParser(
        description="FlowSnip: A modern GUI wrapper for yt-dlp",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  flowsnip                                  # Start with default settings
  flowsnip --config my-config.json          # Use custom config file
  flowsnip --download-dir ~/Videos          # Override download directory
  flowsnip --quality "bestvideo[height<=720]+bestaudio/best"    # Set video quality
  flowsnip --audio-only --audio-quality 320 # Audio-only downloads
  flowsnip --max-parallel 5                 # Set max parallel downloads
        """,
    )

    parser.add_argument(
        "--config",
        "-c",
        type=Path,
        help="Path to configuration file (default: ~/.config/flowsnip/config.json)",
    )

    parser.add_argument(
        "--download-dir", "-d", type=Path, help="Download directory path"
    )

    parser.add_argument(
        "--quality",
        "-q",
        type=str,
        help="Video quality selector (e.g., 'bestvideo[height<=1080]+bestaudio/best')",
    )

    parser.add_argument(
        "--audio-only", "-a", action="store_true", help="Download audio only"
    )

    parser.add_argument(
        "--audio-quality", type=str, help="Audio quality (e.g., 'best', '320', '192')"
    )

    parser.add_argument(
        "--max-parallel", "-p", type=int, help="Maximum number of parallel downloads"
    )

    parser.add_argument(
        "--theme",
        "-t",
        choices=[*THEMES, *_LEGACY_THEMES],
        help="UI theme (auto is the old name for system)",
    )

    parser.add_argument(
        "--no-gui",
        action="store_true",
        help="Run in command-line mode (not implemented yet)",
    )

    return parser
