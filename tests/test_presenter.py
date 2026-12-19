"""Tests for flowsnip/presenter.py: what the window shows, without widgets."""

from pathlib import Path

import pytest

from flowsnip import presenter
from flowsnip.config import VIDEO_QUALITY_PRESETS
from flowsnip.download_manager import DownloadItem, DownloadStatus


def _item(status=DownloadStatus.PENDING, **fields):
    return DownloadItem(url="https://example.com/a", status=status, **fields)


# -- links box ---------------------------------------------------------------


def test_check_links_keeps_valid_links_in_order():
    check = presenter.check_links("https://a.example/1\nhttp://b.example/2\n")
    assert check.links == ("https://a.example/1", "http://b.example/2")
    assert check.problems == ()
    assert check.problem_text == ""


def test_check_links_ignores_blank_lines_and_surrounding_spaces():
    check = presenter.check_links("\n  https://a.example/1  \n\n")
    assert check.links == ("https://a.example/1",)


def test_check_links_keeps_a_repeated_link_once():
    check = presenter.check_links("https://a.example/1\nhttps://a.example/1")
    assert check.links == ("https://a.example/1",)


def test_check_links_reports_the_line_that_is_not_a_link():
    check = presenter.check_links("https://a.example/1\nlighthouses part 3")
    assert check.links == ("https://a.example/1",)
    assert check.problems == ((2, "lighthouses part 3"),)
    assert check.problem_text == (
        'Line 2 is not a link: "lighthouses part 3". Fix it or remove it.'
    )


def test_check_links_rejects_a_link_with_a_space_in_it():
    check = presenter.check_links("https://a.example/1 https://b.example/2")
    assert check.links == ()
    assert check.problems[0][0] == 1


@pytest.mark.parametrize(
    "text, line, column, step",
    [
        # A link pasted on the last line: start a new line for the next one.
        ("https://a.example/1", 1, 19, presenter.PASTE_NEW_LINE),
        # Trailing spaces after the link do not count as more text.
        ("https://a.example/1  ", 1, 19, presenter.PASTE_NEW_LINE),
        # A link pasted above other links: a new line opens below it.
        ("https://a.example/1\nhttps://b.example/2", 1, 19, presenter.PASTE_NEW_LINE),
        # The line below is already empty: go there instead of adding one.
        (
            "https://a.example/1\n\nhttps://b.example/2",
            1,
            19,
            presenter.PASTE_NEXT_LINE,
        ),
        ("https://a.example/1\n", 1, 19, presenter.PASTE_NEXT_LINE),
        # Several lines pasted at once: the line the cursor ends on decides.
        ("lighthouses\nhttps://a.example/1", 2, 19, presenter.PASTE_NEW_LINE),
        ("https://a.example/1\nlighthouses", 2, 11, presenter.PASTE_STAY),
        # Not a link: wait for the person to fix it.
        ("a.example/1", 1, 11, presenter.PASTE_STAY),
        ("https://a.example/1 part 2", 1, 26, presenter.PASTE_STAY),
        # Pasted in the middle of a line: leave the line alone.
        ("https://a.example/1", 1, 8, presenter.PASTE_STAY),
        # Pasted onto the end of a link already there: two links run together.
        ("https://a.example/1https://b.example/2", 1, 38, presenter.PASTE_STAY),
        # Pasted onto an empty line (the clipboard ended in a line break).
        ("https://a.example/1\n", 2, 0, presenter.PASTE_STAY),
    ],
)
def test_after_paste_moves_on_only_from_the_end_of_a_valid_link(
    text, line, column, step
):
    assert presenter.after_paste(text, line, column) == step


def test_is_link_matches_what_check_links_accepts():
    assert presenter.is_link("https://a.example/1")
    assert presenter.is_link("  http://a.example/1 ")
    assert not presenter.is_link("a.example/1")
    assert not presenter.is_link("https://a.example/1 x")
    # A link pasted onto the end of another is two links run together.
    assert not presenter.is_link("https://a.example/1https://b.example/2")
    assert not presenter.is_link("https://a.example/1http://b.example/2")
    assert not presenter.is_link("")


def test_problem_text_counts_one_further_bad_line():
    check = presenter.check_links("one\ntwo")
    assert check.problem_text.endswith("1 more line has the same problem.")


def test_problem_text_counts_several_further_bad_lines():
    check = presenter.check_links("one\ntwo\nthree")
    assert check.problem_text.endswith("2 more lines have the same problem.")


def test_problem_text_shortens_a_very_long_bad_line():
    check = presenter.check_links("x" * 200)
    assert '"' + "x" * 57 + '..."' in check.problem_text


@pytest.mark.parametrize(
    ("count", "label"),
    [(0, "Download"), (1, "Download 1 link"), (2, "Download 2 links")],
)
def test_download_button_label_says_how_many_links(count, label):
    assert presenter.download_button_label(count) == label


# -- small formatters ----------------------------------------------------------


@pytest.mark.parametrize(
    ("byte_count", "text"),
    [
        (1975684956, "1.84 GB"),
        (432013312, "412 MB"),
        (98304, "96 KB"),
        (0, "0 KB"),
    ],
)
def test_format_size(byte_count, text):
    assert presenter.format_size(byte_count) == text


def test_short_path_writes_the_home_folder_as_a_tilde():
    home = Path("/home/sam")
    shown = presenter.short_path(home / "Downloads" / "FlowSnip", home)
    assert shown == str(Path("~") / "Downloads" / "FlowSnip")


def test_short_path_leaves_a_folder_outside_home_alone():
    assert presenter.short_path("/mnt/media", Path("/home/sam")) == str(
        Path("/mnt/media")
    )


def test_short_path_uses_the_real_home_by_default():
    assert presenter.short_path(Path.home() / "x") == str(Path("~") / "x")


def test_fit_keeps_short_text_and_cuts_long_text():
    assert presenter.fit("short", 10) == "short"
    assert presenter.fit("a long title here", 10) == "a long..."
    assert len(presenter.fit("x" * 50, 10)) == 10


def test_row_text_widths_grow_with_the_window_and_never_vanish():
    narrow = presenter.row_text_widths(300)
    wide = presenter.row_text_widths(1200)
    assert narrow == (34, 69)
    assert wide[0] > narrow[0] and wide[1] > narrow[1]


def test_the_title_column_takes_what_the_fixed_columns_leave():
    fixed = sum(width for _, width in presenter.QUEUE_COLUMNS)
    assert presenter.title_column_width(1200) == 1200 - fixed - presenter.TABLE_CHROME
    assert presenter.title_column_width(300) == presenter.MIN_TITLE_WIDTH


def test_the_queue_table_names_its_columns_in_order():
    assert [heading for heading, _ in presenter.QUEUE_COLUMNS] == [
        "#",
        "Title",
        "Status",
        "Progress",
        "Size",
        "Speed",
        "Action",
    ]


def test_a_sign_in_failure_fits_whole_in_the_default_window():
    message = presenter.plain_error("ERROR: Sign in to confirm your age")
    _, detail_chars = presenter.row_text_widths(1200 - 308)
    assert len(message) <= detail_chars


@pytest.mark.parametrize(
    ("wanted", "window_height", "shown"),
    [
        (204, 800, 204),
        (1000, 800, 330),
        (10, 800, 64),
        (204, 700, 204),
        (204, 600, 130),
        (400, 600, 130),
        (204, 300, 64),
    ],
)
def test_the_links_box_height_leaves_room_for_the_table(wanted, window_height, shown):
    assert presenter.links_box_height(wanted, window_height) == shown


def test_key_for_finds_the_label_or_falls_back():
    assert presenter.key_for(presenter.BROWSER_CHOICES, "brave", "x") == "Brave"
    assert presenter.key_for(presenter.BROWSER_CHOICES, "netscape", "x") == "x"


# -- errors --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected_start"),
    [
        ("ERROR: Sign in to confirm your age", "Needs sign-in."),
        ("ERROR: ffmpeg not found", "ffmpeg was not found."),
        ("<urlopen error timed out>", "Could not reach the site."),
        ("ERROR: Unsupported URL: https://x", "This site or link is not supported."),
        ("OSError: [Errno 28] No space left on device", "The disk is full."),
        ("[Errno 13] Permission denied: '/root/x'", "FlowSnip may not write"),
    ],
)
def test_plain_error_explains_known_failures(raw, expected_start):
    assert presenter.plain_error(raw).startswith(expected_start)


def test_plain_error_keeps_an_unknown_reason_without_the_error_prefix():
    assert presenter.plain_error("ERROR: Video unavailable\nmore") == (
        "Video unavailable"
    )


def test_plain_error_shortens_a_very_long_reason():
    text = presenter.plain_error("y" * 500)
    assert len(text) == 160 and text.endswith("...")


def test_plain_error_says_so_when_there_is_no_reason():
    assert presenter.plain_error("  \n ") == (
        "The download failed and the site gave no reason. Retry it."
    )


# -- queue rows ----------------------------------------------------------------


def test_row_waiting_offers_cancel():
    view = presenter.row_view(_item(title="A talk"))
    assert (view.status, view.tone) == ("Waiting", presenter.TONE_MUTED)
    assert view.title == "A talk"
    assert view.actions == (presenter.ACTION_CANCEL,)
    assert view.detail == ""


def test_row_without_a_title_shows_the_link():
    assert presenter.row_view(_item()).title == "https://example.com/a"


def test_row_waiting_shows_paused_when_the_queue_is_paused():
    view = presenter.row_view(_item(), queue_paused=True)
    assert (view.status, view.tone) == ("Paused", presenter.TONE_WARN)


def test_row_waiting_after_a_failed_attempt_says_trying_again():
    assert presenter.row_view(_item(retry_count=1)).detail == "Trying again"
    assert presenter.row_view(_item(retry_count=1), queue_paused=True).detail == ""


def test_row_paused_status_reads_paused():
    assert presenter.row_view(_item(DownloadStatus.PAUSED)).status == "Paused"


def test_row_starting_has_no_percent_or_speed():
    view = presenter.row_view(_item(DownloadStatus.DOWNLOADING, speed="1.0 Mbps"))
    assert (view.status, view.percent, view.speed) == ("Starting", "", "")
    assert view.progress == 0.0


def test_row_downloading_shows_progress_size_and_speed():
    view = presenter.row_view(
        _item(
            DownloadStatus.DOWNLOADING,
            progress=62.4,
            speed="11.2 Mbps",
            resolution="2160p",
            downloaded_bytes=1224065679,
            total_bytes=1975684956,
        )
    )
    assert view.status == "Downloading"
    assert view.tone == presenter.TONE_ACCENT
    assert view.percent == "62%"
    assert view.progress == pytest.approx(0.624)
    assert view.speed == "11.2 Mbps"
    assert view.detail == "2160p"
    assert view.size == "1.14 GB of 1.84 GB"
    assert view.actions == (presenter.ACTION_CANCEL,)


def test_row_downloading_without_sizes_has_an_empty_detail():
    view = presenter.row_view(_item(DownloadStatus.DOWNLOADING, progress=10))
    assert (view.detail, view.size) == ("", "")


def test_row_at_full_progress_but_not_finished_reads_finishing():
    view = presenter.row_view(_item(DownloadStatus.DOWNLOADING, progress=100.0))
    assert (view.status, view.percent, view.speed) == ("Finishing", "", "")
    assert view.progress == 1.0


def test_row_progress_is_kept_between_empty_and_full():
    assert presenter.row_view(_item(progress=-5)).progress == 0.0
    over = presenter.row_view(_item(DownloadStatus.DOWNLOADING, progress=140))
    assert over.progress == 1.0


def test_row_done_shows_resolution_and_file_name_with_the_size_apart():
    view = presenter.row_view(
        _item(
            DownloadStatus.COMPLETED,
            resolution="1080p",
            total_bytes=1181116006,
            output_path=Path("/tmp/Keynote.mp4"),
        )
    )
    assert (view.status, view.tone) == ("Done", presenter.TONE_GOOD)
    assert view.detail == "1080p · Keynote.mp4"
    assert view.size == "1.10 GB"
    assert view.actions == (presenter.ACTION_REMOVE,)
    assert view.progress == 1.0


def test_row_done_falls_back_to_the_reported_size_text():
    view = presenter.row_view(_item(DownloadStatus.COMPLETED, file_size="12 MiB"))
    assert (view.detail, view.size) == ("", "12 MiB")


def test_row_done_with_nothing_known_has_an_empty_detail():
    view = presenter.row_view(_item(DownloadStatus.COMPLETED))
    assert (view.detail, view.size) == ("", "")


def test_row_skipped_says_the_file_is_already_there():
    view = presenter.row_view(_item(DownloadStatus.SKIPPED))
    assert (view.status, view.detail) == ("Skipped", "Already in the folder")
    assert view.actions == (presenter.ACTION_REMOVE,)


def test_row_failed_explains_and_offers_retry_then_remove():
    view = presenter.row_view(
        _item(DownloadStatus.FAILED, error_message="ERROR: Sign in to confirm")
    )
    assert (view.status, view.tone) == ("Failed", presenter.TONE_BAD)
    assert view.detail.startswith("Needs sign-in.")
    assert view.actions == (presenter.ACTION_RETRY, presenter.ACTION_REMOVE)


def test_row_cancelled_has_no_actions():
    view = presenter.row_view(_item(DownloadStatus.CANCELLED))
    assert (view.status, view.actions) == ("Cancelled", ())


def test_every_action_has_a_label():
    assert set(presenter.ACTION_LABELS) == {
        presenter.ACTION_CANCEL,
        presenter.ACTION_RETRY,
        presenter.ACTION_REMOVE,
    }


def test_sort_puts_failed_first_then_running_waiting_and_finished():
    done = _item(DownloadStatus.COMPLETED, created_at=1)
    waiting = _item(DownloadStatus.PENDING, created_at=2)
    running = _item(DownloadStatus.DOWNLOADING, created_at=3)
    failed = _item(DownloadStatus.FAILED, created_at=4)
    older_waiting = _item(DownloadStatus.PENDING, created_at=0)
    ordered = sorted(
        [done, waiting, running, failed, older_waiting], key=presenter.sort_key
    )
    assert ordered == [failed, running, older_waiting, waiting, done]


def test_every_status_has_a_place_in_the_queue_order():
    for status in DownloadStatus:
        assert isinstance(presenter.sort_key(_item(status))[0], int)


# -- counts and controls -------------------------------------------------------


def test_count_items_groups_statuses():
    counts = presenter.count_items(
        [
            _item(DownloadStatus.DOWNLOADING),
            _item(DownloadStatus.PENDING),
            _item(DownloadStatus.PAUSED),
            _item(DownloadStatus.COMPLETED),
            _item(DownloadStatus.SKIPPED),
            _item(DownloadStatus.FAILED),
            _item(DownloadStatus.CANCELLED),
        ]
    )
    assert counts == presenter.Counts(downloading=1, waiting=2, done=2, failed=1)
    assert counts.total == 6


def test_summary_lists_only_the_states_in_use():
    counts = presenter.Counts(downloading=3, waiting=2, failed=1)
    assert counts.summary == "3 downloading · 2 waiting · 1 failed · 6 in all"


def test_summary_for_an_empty_queue():
    assert presenter.Counts().summary == "Nothing in the queue"


def test_title_suffix_counts_running_downloads():
    assert presenter.Counts(downloading=2).title_suffix == "2 downloading"
    assert presenter.Counts(done=2).title_suffix == "Media Downloader"


def test_queue_button_starts_only_when_something_waits():
    waiting = presenter.Counts(waiting=1)
    assert presenter.queue_button(False, False, waiting) == ("Start queue", True)
    assert presenter.queue_button(False, False, presenter.Counts()) == (
        "Start queue",
        False,
    )


def test_queue_button_pauses_and_resumes_a_running_queue():
    counts = presenter.Counts()
    assert presenter.queue_button(True, False, counts) == ("Pause queue", True)
    assert presenter.queue_button(True, True, counts) == ("Resume queue", True)


# -- options -------------------------------------------------------------------


def test_quality_choices_for_video_are_the_presets():
    choices = presenter.quality_choices(False, VIDEO_QUALITY_PRESETS["1080p"])
    assert choices == list(VIDEO_QUALITY_PRESETS)


def test_quality_choices_list_a_custom_video_format():
    choices = presenter.quality_choices(False, "bestvideo[fps>30]")
    assert choices[-1] == "Custom"
    assert choices[:-1] == list(VIDEO_QUALITY_PRESETS)


def test_quality_choices_for_audio_are_bitrates():
    choices = presenter.quality_choices(True, "anything")
    assert choices == list(presenter.AUDIO_QUALITY_CHOICES)


def test_quality_label_follows_the_format(test_config):
    test_config.download.video_quality = VIDEO_QUALITY_PRESETS["720p"]
    assert presenter.quality_label(test_config) == "720p"
    test_config.download.audio_only = True
    test_config.download.audio_quality = "320"
    assert presenter.quality_label(test_config) == "320 kbps"


def test_options_summary_names_what_is_in_force(test_config):
    test_config.download.download_directory = Path("/home/sam/Downloads/FlowSnip")
    test_config.download.cookies_from_browser = "brave"
    test_config.ytdl.embed_subs = True
    summary = presenter.options_summary(test_config, Path("/home/sam"))
    folder = str(Path("~") / "Downloads" / "FlowSnip")
    assert summary == (
        f"Video · Best Quality · Subtitles on · {folder} · Cookies from Brave"
    )


def test_options_summary_for_audio_with_a_cookie_file(test_config):
    test_config.download.audio_only = True
    test_config.download.audio_quality = "best"
    test_config.download.cookies_file = "/home/sam/cookies.txt"
    test_config.ytdl.embed_subs = False
    summary = presenter.options_summary(test_config)
    assert summary.startswith("Audio · Best quality · Subtitles off · ")
    assert summary.endswith("Cookie file cookies.txt")
    assert "Cookies from" not in summary


# -- yt-dlp status line --------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("idle", "yt-dlp 2026.12.06"),
        ("off", "yt-dlp 2026.12.06, automatic updates are off"),
        ("checking", "yt-dlp 2026.12.06, checking for updates"),
        ("up_to_date", "yt-dlp 2026.12.06, up to date"),
        ("updated", "yt-dlp 2026.12.08, updated automatically just now"),
        (
            "updated_next_start",
            "yt-dlp 2026.12.06. Version 2026.12.08 is ready and will be used "
            "the next time FlowSnip starts",
        ),
        ("failed", "yt-dlp 2026.12.06. Could not update: PyPI did not answer"),
    ],
)
def test_ytdlp_status_lines(state, expected):
    text = presenter.ytdlp_status(
        "2026.12.06", state, new_version="2026.12.08", detail="PyPI did not answer"
    )
    assert text == expected


def test_ytdlp_status_failed_without_a_reason_says_so():
    assert presenter.ytdlp_status("1", "failed") == (
        "yt-dlp 1. Could not update: no reason given"
    )
