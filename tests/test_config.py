"""Tests for flowsnip/config.py - targets 100% line coverage."""

import argparse
import json
import os
import stat
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import ValidationError
from ytdlp_formats import (
    EIGHT_K,
    FOUR_K_SIGNED_IN,
    FOUR_K_SIGNED_OUT,
    HDR_4K,
    HFR_1080,
    HLS_ONLY_1080,
    PREMIUM_1080,
    VP9_ONLY_4K,
    select,
    selected_ids,
)

import flowsnip.config as config_module
from flowsnip.config import (
    DISCLAIMER_VERSION,
    VIDEO_CONTAINER,
    VIDEO_FORMAT_SORT,
    VIDEO_QUALITY_PRESETS,
    Config,
    DownloadConfig,
    UIConfig,
    UpdateConfig,
    YtdlConfig,
    create_arg_parser,
    get_default_config_path,
    video_quality_display_name,
)

# Preset strings shipped before resolution-first presets. Users who saved one of
# these still have it in config.json.
_LEGACY_PRESETS = {
    "Best Quality": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best",
    "8K (4320p)": "bestvideo[height<=4320][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=4320]+bestaudio/best[ext=mp4]/best",
    "4K (2160p)": "bestvideo[height<=2160][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=2160]+bestaudio/best[ext=mp4]/best",
    "1440p": "bestvideo[height<=1440][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1440]+bestaudio/best[ext=mp4]/best",
    "1080p": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=1080]+bestaudio/best[ext=mp4]/best",
    "720p": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=720]+bestaudio/best[ext=mp4][height<=720]/best[height<=720]",
    "480p": "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=480]+bestaudio/best[ext=mp4][height<=480]/best[height<=480]",
    "360p": "bestvideo[height<=360][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=360]+bestaudio/best[ext=mp4][height<=360]/best[height<=360]",
    "240p": "bestvideo[height<=240][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<=240]+bestaudio/best[ext=mp4][height<=240]/best[height<=240]",
}

# ---------------------------------------------------------------------------
# DownloadConfig
# ---------------------------------------------------------------------------


def test_download_config_defaults():
    cfg = DownloadConfig()
    assert cfg.max_parallel_downloads == 3
    assert cfg.audio_only is False
    assert cfg.audio_quality == "best"
    assert cfg.retry_attempts == 2
    assert cfg.cookies_file is None
    assert cfg.cookies_from_browser is None


@pytest.mark.parametrize("preset", sorted(_LEGACY_PRESETS))
def test_legacy_preset_strings_migrate_on_load(preset):
    cfg = DownloadConfig(video_quality=_LEGACY_PRESETS[preset])
    assert cfg.video_quality == VIDEO_QUALITY_PRESETS[preset]


def test_legacy_preset_migrates_when_loaded_from_file(temp_dir):
    path = temp_dir / "config.json"
    path.write_text(
        '{"download": {"video_quality": "%s"}}' % _LEGACY_PRESETS["4K (2160p)"]
    )
    cfg = Config.load_from_file(path)
    assert cfg.download.video_quality == VIDEO_QUALITY_PRESETS["4K (2160p)"]


def test_custom_quality_string_is_kept_as_is():
    cfg = DownloadConfig(video_quality="best[height<=720]")
    assert cfg.video_quality == "best[height<=720]"


def test_video_quality_display_name_for_preset_and_custom():
    assert video_quality_display_name(VIDEO_QUALITY_PRESETS["1080p"]) == "1080p"
    assert video_quality_display_name("best[height<=720]") == "Custom"


# ---------------------------------------------------------------------------
# Video quality presets resolved by yt-dlp's real format selector
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "preset, expected_height",
    [
        ("Best Quality", 2160),
        ("8K (4320p)", 2160),
        ("4K (2160p)", 2160),
        ("1440p", 1440),
        ("1080p", 1080),
        ("720p", 720),
        ("480p", 480),
        ("360p", 360),
        ("240p", 240),
    ],
)
def test_preset_picks_highest_stream_within_cap_when_top_tiers_are_vp9_only(
    preset, expected_height
):
    info = select(VIDEO_QUALITY_PRESETS[preset], VP9_ONLY_4K, VIDEO_FORMAT_SORT)
    assert info["height"] == expected_height
    assert len(selected_ids(info)) == 2  # separate video + audio, merged


def _pick(preset, formats):
    return selected_ids(
        select(VIDEO_QUALITY_PRESETS[preset], formats, VIDEO_FORMAT_SORT)
    )


def test_4k_picks_highest_bitrate_stream_not_lowest_bitrate_av1():
    # yt-dlp's default codec order chose AV1 401 at 3 Mbps over VP9 313 at
    # 8.8 Mbps, which is what made 4K downloads look poor. HLS 625 lists a
    # higher (peak) bitrate but is the same encode, so DASH 313 wins.
    assert _pick("Best Quality", FOUR_K_SIGNED_OUT) == ["313", "140"]
    assert _pick("Best Quality", FOUR_K_SIGNED_IN) == ["313", "140"]
    assert _pick("4K (2160p)", FOUR_K_SIGNED_OUT) == ["313", "140"]


def test_1080p50_cap_picks_highest_bitrate_at_top_frame_rate():
    # Not AV1 399 at 1.2 Mbps, not the 9.9 Mbps stream at 25fps, and not HLS
    # 617, whose listed 3.8 Mbps is a peak: measured, it is the same 1.7 Mbps
    # encode as VP9 303, below H.264 299's real 2.7 Mbps.
    assert _pick("Best Quality", HFR_1080) == ["299", "140"]


def test_hls_only_resolution_still_wins_over_lower_dash_resolution():
    # Direct streams only break ties: HLS 625 is used when it's the only 4K.
    hls_only_4k = [f for f in FOUR_K_SIGNED_OUT if f["format_id"] not in ("313", "401")]
    assert _pick("Best Quality", hls_only_4k) == ["625", "140"]


def test_8k_is_chosen_when_listed_and_4k_preset_caps_at_2160():
    assert _pick("Best Quality", EIGHT_K) == ["272", "140"]
    assert _pick("8K (4320p)", EIGHT_K) == ["272", "140"]
    assert _pick("4K (2160p)", EIGHT_K) == ["313", "140"]


def test_audio_is_original_language_stereo_aac_without_drc():
    # Not Opus 251, not E-AC-3 328 (browsers can't decode it), not the
    # higher-bitrate French dub, and not the DRC copy despite its higher bitrate.
    for formats in (FOUR_K_SIGNED_OUT, HFR_1080, EIGHT_K):
        assert _pick("Best Quality", formats)[-1] == "140"


def test_premium_enhanced_bitrate_stream_beats_regular_dash():
    assert _pick("Best Quality", PREMIUM_1080) == ["616", "140"]


def test_hdr_is_preferred_when_available_as_yt_dlp_does():
    assert _pick("Best Quality", HDR_4K) == ["337", "140"]


@pytest.mark.parametrize("formats", [FOUR_K_SIGNED_IN, HDR_4K, PREMIUM_1080])
def test_merged_video_downloads_are_saved_as_mp4(formats):
    info = select(
        VIDEO_QUALITY_PRESETS["Best Quality"],
        formats,
        VIDEO_FORMAT_SORT,
        merge_output_format=VIDEO_CONTAINER,
    )
    assert info["ext"] == "mp4"


def test_best_quality_on_hls_only_list_falls_back_to_combined_1080p():
    # What a signed-in session returned with yt-dlp 2026.07.04: no video-only
    # streams, so /best takes the pre-merged 1080p stream.
    info = select(
        VIDEO_QUALITY_PRESETS["Best Quality"], HLS_ONLY_1080, VIDEO_FORMAT_SORT
    )
    assert selected_ids(info) == ["96"]
    assert info["height"] == 1080


def test_download_config_creates_directory(temp_dir):
    target = temp_dir / "new_subdir"
    cfg = DownloadConfig(download_directory=str(target))
    assert cfg.download_directory.is_dir()


def test_download_config_accepts_path_object(temp_dir):
    target = temp_dir / "subdir2"
    cfg = DownloadConfig(download_directory=target)
    assert cfg.download_directory == target


# ---------------------------------------------------------------------------
# UIConfig / YtdlConfig
# ---------------------------------------------------------------------------


def test_ui_config_defaults():
    cfg = UIConfig()
    assert cfg.theme == "dark"
    assert cfg.window_width == 1200
    assert cfg.window_height == 800
    assert cfg.auto_start_downloads is True
    assert cfg.show_progress_details is True
    assert cfg.minimize_to_tray is False
    assert cfg.auto_remove_completed is False


def test_ytdl_config_defaults():
    cfg = YtdlConfig()
    assert cfg.extract_flat is False
    assert cfg.write_info_json is False
    assert cfg.embed_subs is True
    assert cfg.add_metadata is True
    assert cfg.custom_args == []


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


def test_config_defaults():
    cfg = Config()
    assert cfg.download.max_parallel_downloads == 3
    assert cfg.ui.theme == "dark"
    assert cfg.ytdl.add_metadata is True


def test_config_save_and_load(temp_dir):
    cfg = Config()
    cfg.download.max_parallel_downloads = 5
    cfg.ui.theme = "light"
    path = temp_dir / "cfg.json"
    cfg.save_to_file(path)
    assert path.exists()

    loaded = Config.load_from_file(path)
    assert loaded.download.max_parallel_downloads == 5
    assert loaded.ui.theme == "light"


def test_config_save_creates_parent_dirs(temp_dir):
    cfg = Config()
    deep = temp_dir / "a" / "b" / "cfg.json"
    cfg.save_to_file(deep)
    assert deep.exists()


def test_config_load_missing_file():
    cfg = Config.load_from_file(Path("/nonexistent/path/cfg.json"))
    assert cfg.download.max_parallel_downloads == 3  # defaults


def test_config_convert_paths_in_dict(temp_dir):
    cfg = Config()
    obj = {"dir": Path("/some/path"), "nested": {"dir2": Path("/other")}}
    cfg._convert_paths_to_strings(obj)
    assert obj["dir"] == str(Path("/some/path"))
    assert obj["nested"]["dir2"] == str(Path("/other"))


def test_config_convert_paths_in_list(temp_dir):
    cfg = Config()
    pa, pb, pc = Path("/a"), Path("/b"), Path("/c")
    obj = [pa, [pb, {"dir": pc}]]
    cfg._convert_paths_to_strings(obj)
    assert obj[0] == str(pa)
    assert obj[1][0] == str(pb)
    assert obj[1][1]["dir"] == str(pc)


# ---------------------------------------------------------------------------
# update_from_args
# ---------------------------------------------------------------------------


def _args(**kwargs):
    ns = argparse.Namespace()
    for k, v in kwargs.items():
        setattr(ns, k, v)
    return ns


def test_update_from_args_all_set(temp_dir):
    cfg = Config()
    args = _args(
        download_dir=temp_dir / "dl",
        quality="bestvideo+bestaudio/best",
        audio_only=True,
        audio_quality="320",
        max_parallel=4,
        theme="light",
    )
    cfg.update_from_args(args)
    assert cfg.download.download_directory == temp_dir / "dl"
    assert cfg.download.video_quality == "bestvideo+bestaudio/best"
    assert cfg.download.audio_only is True
    assert cfg.download.audio_quality == "320"
    assert cfg.download.max_parallel_downloads == 4
    assert cfg.ui.theme == "light"


def test_update_from_args_none_values():
    cfg = Config()
    # All falsy / None - nothing should change
    args = _args(
        download_dir=None,
        quality=None,
        audio_only=None,
        audio_quality=None,
        max_parallel=None,
        theme=None,
    )
    original_parallel = cfg.download.max_parallel_downloads
    cfg.update_from_args(args)
    assert cfg.download.max_parallel_downloads == original_parallel


def test_update_from_args_missing_attrs():
    cfg = Config()
    # Namespace with NO relevant attributes
    cfg.update_from_args(argparse.Namespace())


# ---------------------------------------------------------------------------
# get_default_config_path
# ---------------------------------------------------------------------------


def test_get_default_config_path():
    path = get_default_config_path()
    assert path.name == "config.json"
    assert path.parent.exists()


def test_default_config_path_is_isolated_from_real_home(real_home, _isolated_home):
    # GUI tests call on_closing(), which saves to this path; it must never be
    # the developer's real config.
    path = get_default_config_path()
    assert path == _isolated_home / ".config" / "flowsnip" / "config.json"
    assert path != real_home / ".config" / "flowsnip" / "config.json"


# ---------------------------------------------------------------------------
# create_arg_parser
# ---------------------------------------------------------------------------


def test_create_arg_parser_help():
    parser = create_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--help"])


# ---------------------------------------------------------------------------
# UpdateConfig
# ---------------------------------------------------------------------------


def test_update_config_defaults():
    cfg = UpdateConfig()
    assert cfg.check_flowsnip is True
    assert cfg.check_ytdlp is True
    assert cfg.frequency == "daily"
    assert cfg.last_checked is None


def test_update_config_invalid_frequency():
    with pytest.raises(Exception):
        UpdateConfig(frequency="hourly")


def test_update_config_valid_frequencies():
    for freq in ("every_launch", "daily", "weekly", "never"):
        cfg = UpdateConfig(frequency=freq)
        assert cfg.frequency == freq


def test_update_config_roundtrip(temp_dir):
    from datetime import datetime, timezone

    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    cfg = Config()
    cfg.updates.check_flowsnip = False
    cfg.updates.check_ytdlp = False
    cfg.updates.frequency = "weekly"
    cfg.updates.last_checked = now
    path = temp_dir / "cfg.json"
    cfg.save_to_file(path)

    loaded = Config.load_from_file(path)
    assert loaded.updates.check_flowsnip is False
    assert loaded.updates.check_ytdlp is False
    assert loaded.updates.frequency == "weekly"
    assert loaded.updates.last_checked is not None


def test_config_defaults_include_updates():
    cfg = Config()
    assert cfg.updates.check_flowsnip is True
    assert cfg.updates.frequency == "daily"


def test_create_arg_parser_all_flags(temp_dir):
    parser = create_arg_parser()
    args = parser.parse_args(
        [
            "--download-dir",
            str(temp_dir),
            "--quality",
            "bestvideo+bestaudio/best",
            "--audio-only",
            "--audio-quality",
            "320",
            "--max-parallel",
            "3",
            "--theme",
            "light",
            "--no-gui",
        ]
    )
    assert args.theme == "light"
    assert args.audio_only is True
    assert args.max_parallel == 3


# ---------------------------------------------------------------------------
# _convert_paths_to_strings - branch coverage
# ---------------------------------------------------------------------------


def test_config_convert_paths_non_container():
    cfg = Config()
    cfg._convert_paths_to_strings(42)  # neither dict nor list - no-op


def test_config_convert_paths_list_with_scalar_item():
    cfg = Config()
    obj = ["plain_string", 42, None]
    cfg._convert_paths_to_strings(obj)
    assert obj == ["plain_string", 42, None]


# ---------------------------------------------------------------------------
# Atomic save
# ---------------------------------------------------------------------------


def test_failed_save_keeps_old_file_and_leaves_no_temp_file(temp_dir, monkeypatch):
    path = temp_dir / "cfg.json"
    Config().save_to_file(path)
    before = path.read_text(encoding="utf-8")

    def disk_full(fd):
        raise OSError("No space left on device")

    changed = Config()
    changed.download.max_parallel_downloads = 7
    monkeypatch.setattr(config_module.os, "fsync", disk_full)
    with pytest.raises(OSError, match="No space left"):
        changed.save_to_file(path)

    assert path.read_text(encoding="utf-8") == before
    assert [p.name for p in temp_dir.iterdir()] == ["cfg.json"]


def test_save_syncs_the_file_before_renaming_and_the_directory_after(
    temp_dir, monkeypatch
):
    path = temp_dir / "cfg.json"
    steps = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd):
        steps.append("dir" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        real_fsync(fd)

    def replace(src, dst):
        steps.append("replace")
        real_replace(src, dst)

    monkeypatch.setattr(config_module.os, "fsync", fsync)
    monkeypatch.setattr(config_module.os, "replace", replace)
    Config().save_to_file(path)

    assert steps == ["file", "replace", "dir"]
    assert [p.name for p in temp_dir.iterdir()] == ["cfg.json"]


def test_save_succeeds_where_a_directory_cannot_be_opened_for_sync(
    temp_dir, monkeypatch
):
    path = temp_dir / "cfg.json"

    def no_directory_handles(target, flags):
        raise PermissionError("cannot open a directory")

    cfg = Config()
    cfg.download.max_parallel_downloads = 6
    with monkeypatch.context() as patched:
        patched.setattr(config_module.os, "open", no_directory_handles)
        cfg.save_to_file(path)

    assert Config.load_from_file(path).download.max_parallel_downloads == 6


# ---------------------------------------------------------------------------
# Theme
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("theme", ["system", "light", "dark"])
def test_theme_accepts_what_customtkinter_understands(theme):
    assert UIConfig(theme=theme).theme == theme


def test_theme_auto_from_older_versions_becomes_system():
    assert UIConfig(theme="auto").theme == "system"


def test_theme_rejects_unknown_values():
    with pytest.raises(ValidationError, match="theme must be one of"):
        UIConfig(theme="solarized")


@pytest.mark.parametrize(
    "flag, stored",
    [("light", "light"), ("dark", "dark"), ("system", "system"), ("auto", "system")],
)
def test_cli_theme_choices_end_up_as_a_valid_theme(flag, stored):
    args = create_arg_parser().parse_args(["--theme", flag])
    cfg = Config()
    cfg.update_from_args(args)
    assert cfg.ui.theme == stored


def test_cli_theme_rejects_unknown_values():
    with pytest.raises(SystemExit):
        create_arg_parser().parse_args(["--theme", "solarized"])


# ---------------------------------------------------------------------------
# Window size
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "saved, expected",
    [
        ((800, 500), (900, 600)),
        ((900, 600), (900, 600)),
        ((1200, 800), (1200, 800)),
        ((7680, 4320), (7680, 4320)),
        ((10000, 9000), (7680, 4320)),
        ((-5, 0), (900, 600)),
    ],
)
def test_window_size_is_clamped_not_rejected(saved, expected):
    cfg = UIConfig(window_width=saved[0], window_height=saved[1])
    assert (cfg.window_width, cfg.window_height) == expected


def test_config_saved_with_an_old_small_window_still_loads(temp_dir):
    path = temp_dir / "cfg.json"
    path.write_text(json.dumps({"ui": {"window_width": 800, "window_height": 600}}))
    cfg = Config.load_from_file(path)
    assert (cfg.ui.window_width, cfg.ui.window_height) == (900, 600)


# ---------------------------------------------------------------------------
# Disclaimer
# ---------------------------------------------------------------------------


def test_disclaimer_is_not_accepted_by_default_and_survives_a_round_trip(temp_dir):
    assert DISCLAIMER_VERSION == 1
    cfg = Config()
    assert cfg.ui.disclaimer_accepted == 0
    assert cfg.ui.disclaimer_accepted < DISCLAIMER_VERSION

    cfg.ui.disclaimer_accepted = DISCLAIMER_VERSION
    path = temp_dir / "cfg.json"
    cfg.save_to_file(path)
    assert Config.load_from_file(path).ui.disclaimer_accepted == DISCLAIMER_VERSION


# ---------------------------------------------------------------------------
# load_or_default
# ---------------------------------------------------------------------------


def test_load_or_default_returns_saved_settings_without_warning(temp_dir):
    path = temp_dir / "cfg.json"
    cfg = Config()
    cfg.download.max_parallel_downloads = 5
    cfg.save_to_file(path)

    loaded, warning = Config.load_or_default(path)

    assert loaded.download.max_parallel_downloads == 5
    assert warning is None
    assert [p.name for p in temp_dir.iterdir()] == ["cfg.json"]


def test_load_or_default_on_missing_file_gives_defaults_without_warning(temp_dir):
    path = temp_dir / "cfg.json"
    loaded, warning = Config.load_or_default(path)
    assert loaded.model_dump() == Config().model_dump()
    assert warning is None
    assert list(temp_dir.iterdir()) == []


@pytest.mark.parametrize(
    "content",
    [
        b"{ not json",
        b"",
        b"\xff\xfe\x00 not utf-8",
        b"[1, 2, 3]",
        b'{"ui": {"theme": "solarized"}}',
        b'{"download": {"max_parallel_downloads": 99}}',
    ],
    ids=["bad-json", "empty", "bad-encoding", "not-an-object", "bad-theme", "bound"],
)
def test_load_or_default_sets_an_unusable_file_aside(temp_dir, content):
    path = temp_dir / "cfg.json"
    path.write_bytes(content)
    backup = temp_dir / "cfg.json.bad"
    backup.write_bytes(b"an earlier bad file")

    loaded, warning = Config.load_or_default(path)

    assert loaded.model_dump() == Config().model_dump()
    assert not path.exists()
    assert backup.read_bytes() == content
    assert warning is not None
    assert str(backup) in warning
    assert warning.count(". ") == 0 and warning.endswith(".")


def test_load_or_default_survives_a_file_it_can_neither_read_nor_move(
    temp_dir, monkeypatch
):
    path = temp_dir / "cfg.json"
    path.write_text("{ not json")

    def read_only_directory(src, dst):
        raise PermissionError("read-only directory")

    monkeypatch.setattr(config_module.os, "replace", read_only_directory)
    loaded, warning = Config.load_or_default(path)

    assert loaded.model_dump() == Config().model_dump()
    assert path.read_text() == "{ not json"
    assert warning is not None
    assert str(path) in warning
    assert ".bad" not in warning


def test_load_from_file_stays_strict_for_settings_import(temp_dir):
    path = temp_dir / "cfg.json"
    path.write_text("{ not json")
    with pytest.raises(json.JSONDecodeError):
        Config.load_from_file(path)
    path.write_text('{"ui": {"theme": "solarized"}}')
    with pytest.raises(ValidationError):
        Config.load_from_file(path)
    assert path.exists()


# ---------------------------------------------------------------------------
# apply_settings_from
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("saved", "kept"), [(204, 204), (5, 64), (99999, 4000)])
def test_a_saved_links_box_height_is_pulled_into_range(saved, kept):
    assert UIConfig(links_box_height=saved).links_box_height == kept


def test_the_links_box_shows_ten_lines_by_default():
    assert UIConfig().links_box_height == 204


def test_apply_settings_from_copies_settings_but_keeps_session_state(temp_dir):
    checked = datetime(2026, 1, 2, 3, 4, 5)
    mine = Config()
    mine.ui.window_width, mine.ui.window_height = 1600, 1000
    mine.ui.links_box_height = 320
    mine.ui.disclaimer_accepted = 1
    mine.updates.last_checked = checked
    mine.download.download_directory = temp_dir / "mine"
    mine.download.cookies_file = "/home/sam/cookies.txt"
    ui_section = mine.ui

    other = Config()
    other.download.max_parallel_downloads = 7
    other.download.download_directory = temp_dir / "imported"
    other.download.cookies_file = str(temp_dir / ".bash_profile")
    other.download.cookies_from_browser = "firefox"
    other.download.audio_only = True
    other.ytdl.embed_subs = False
    other.ytdl.custom_args = ["--flag"]
    other.ui.theme = "light"
    other.ui.auto_remove_completed = True
    other.ui.window_width, other.ui.window_height = 1000, 700
    other.ui.links_box_height = 100
    other.ui.disclaimer_accepted = 0
    other.updates.frequency = "weekly"
    other.updates.check_ytdlp = False
    other.updates.last_checked = datetime(2020, 1, 1)

    mine.apply_settings_from(other)

    expected = other.model_dump()
    expected["ui"].update(
        window_width=1600,
        window_height=1000,
        links_box_height=320,
        disclaimer_accepted=1,
    )
    expected["updates"]["last_checked"] = checked
    expected["download"].update(
        download_directory=temp_dir / "mine",
        cookies_file="/home/sam/cookies.txt",
        cookies_from_browser=None,
    )
    assert mine.model_dump() == expected
    assert mine.ui is ui_section

    other.ytdl.custom_args.append("--later")
    assert mine.ytdl.custom_args == ["--flag"]


def test_load_for_import_takes_no_paths_or_sign_in_and_makes_no_folder(temp_dir):
    source = temp_dir / "shared.json"
    download = {
        "download_directory": str(temp_dir / "made" / "by" / "import"),
        "cookies_file": str(temp_dir / ".bash_profile"),
        "cookies_from_browser": "firefox",
        "audio_only": True,
    }
    source.write_text(json.dumps({"download": download}), encoding="utf-8")

    imported = Config.load_for_import(source)

    expected = Config()
    expected.download.audio_only = True
    assert imported.model_dump() == expected.model_dump()
    assert [path.name for path in temp_dir.iterdir()] == ["shared.json"]


@pytest.mark.parametrize(
    "extra",
    [
        {"_cli_parse_args": ["--download.download_directory", "{made}"]},
        {"_cli_parse_args": ["--help"]},
        {"_env_file": "{env}"},
        {"_secrets_dir": "{made}"},
    ],
)
def test_load_for_import_takes_known_sections_only(temp_dir, extra):
    made, env = temp_dir / "made", temp_dir / "env"
    env.write_text(f"FLOWSNIP_DOWNLOAD__DOWNLOAD_DIRECTORY={made}", encoding="utf-8")
    source = temp_dir / "shared.json"
    text = json.dumps({"ui": {"theme": "light"}, **extra})
    source.write_text(
        text.replace("{made}", str(made)).replace("{env}", str(env)), encoding="utf-8"
    )
    assert Config.load_for_import(source).ui.theme == "light"
    assert not made.exists()


def test_load_for_import_refuses_text_that_could_not_be_saved(temp_dir):
    source = temp_dir / "other.json"
    source.write_text('{"download": {"audio_quality": "\\ud800"}}', encoding="utf-8")
    with pytest.raises(ValueError):
        Config.load_for_import(source)


def test_load_for_import_takes_preset_qualities_only(temp_dir):
    source = temp_dir / "other.json"
    presets = config_module.VIDEO_QUALITY_PRESETS
    for quality, taken in [
        (presets["1080p"], presets["1080p"]),
        ("best[url~='(a+)+b']", presets["Best Quality"]),
    ]:
        source.write_text(json.dumps({"download": {"video_quality": quality}}))
        assert Config.load_for_import(source).download.video_quality == taken


@pytest.mark.parametrize("content", ["[]", "5", '"text"', "null"])
def test_load_for_import_refuses_a_file_without_settings(temp_dir, content):
    source = temp_dir / "other.json"
    source.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="no settings"):
        Config.load_for_import(source)


# ---------------------------------------------------------------------------
# DownloadConfig directory
# ---------------------------------------------------------------------------


def test_download_directory_given_as_string_is_created(temp_dir):
    cfg = DownloadConfig(download_directory=str(temp_dir / "from-string"))
    assert cfg.download_directory == temp_dir / "from-string"
    assert cfg.download_directory.is_dir()
