"""Tests for flowsnip/gui.py, driven through the recording widget fakes."""

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import customtkinter as ctk
import pytest

from flowsnip import gui as gui_module
from flowsnip import presenter, theme
from flowsnip.config import DISCLAIMER_VERSION, VIDEO_QUALITY_PRESETS, Config
from flowsnip.download_manager import DownloadItem, DownloadStatus
from flowsnip.gui import (
    MAX_LOG_LINES,
    TAB_LOG,
    FlowSnipGUI,
    _last_checked_text,
    _window_title,
)

NOW = datetime(2026, 12, 12, 14, 2, 8)


def press(widget):
    """Click a button (or any widget with a command)."""
    return widget.options["command"]()


def flush(widget):
    """Run everything the code scheduled on a widget with after()."""
    calls, widget.after_calls = widget.after_calls, []
    for _ms, callback, args in calls:
        callback(*args)


class InlineThread:
    """Stands in for threading.Thread and runs the target on start()."""

    def __init__(self, target, args=(), daemon=None):
        self._target = target
        self._args = args

    def start(self):
        self._target(*self._args)


@pytest.fixture
def manager():
    fake = MagicMock()
    fake.is_running = False
    fake.is_paused = False
    return fake


@pytest.fixture
def settings_file(tmp_path):
    return tmp_path / "settings.json"


@pytest.fixture
def app(test_config, manager, settings_file):
    test_config.ui.disclaimer_accepted = DISCLAIMER_VERSION
    test_config.ui.auto_start_downloads = False
    with (
        patch("flowsnip.gui.DownloadManager", return_value=manager),
        patch("flowsnip.gui.ytdlp_update.current_version", return_value="2026.12.06"),
        patch("flowsnip.gui.threading.Thread", InlineThread),
    ):
        yield FlowSnipGUI(test_config, settings_file, clock=lambda: NOW)


def _item(status=DownloadStatus.PENDING, **fields):
    fields.setdefault("title", "How lighthouses work")
    return DownloadItem(url="https://example.com/a", status=status, **fields)


def _add(app, status=DownloadStatus.PENDING, **fields):
    item = _item(status, **fields)
    app.handle_event("download_added", item)
    return item


def _saved(settings_file):
    return Config.load_from_file(settings_file)


# -- window ------------------------------------------------------------------


def test_window_title_carries_the_version():
    with patch.object(gui_module, "__version__", "0.1.5"):
        assert _window_title("2 downloading") == "FlowSnip v0.1.5 - 2 downloading"


def test_window_title_hides_an_unknown_version():
    with patch.object(gui_module, "__version__", "unknown"):
        assert _window_title("Media Downloader") == "FlowSnip - Media Downloader"


def test_window_opens_at_the_saved_size_and_allows_900_by_600(app):
    assert app.root.geometry_text == "1200x800"
    assert app.root.min_size == (900, 600)


def test_window_applies_the_saved_theme(test_config, manager, settings_file):
    test_config.ui.theme = "light"
    ctk.set_appearance_mode.reset_mock()
    with (
        patch("flowsnip.gui.DownloadManager", return_value=manager),
        patch("flowsnip.gui.ytdlp_update.current_version", return_value="1"),
    ):
        FlowSnipGUI(test_config, settings_file)
    ctk.set_appearance_mode.assert_called_with("light")


def test_window_uses_the_default_settings_file_when_none_is_given(test_config, manager):
    with (
        patch("flowsnip.gui.DownloadManager", return_value=manager),
        patch("flowsnip.gui.ytdlp_update.current_version", return_value="1"),
    ):
        built = FlowSnipGUI(test_config)
    assert built.config_path == gui_module.get_default_config_path()


def test_auto_start_starts_the_queue_at_launch(test_config, manager, settings_file):
    test_config.ui.auto_start_downloads = True
    with (
        patch("flowsnip.gui.DownloadManager", return_value=manager),
        patch("flowsnip.gui.ytdlp_update.current_version", return_value="1"),
    ):
        FlowSnipGUI(test_config, settings_file)
    manager.start_downloads.assert_called_once_with()


def test_without_auto_start_the_queue_waits(app, manager):
    manager.start_downloads.assert_not_called()


def test_icon_on_windows_uses_the_ico_file(app, tmp_path):
    ico = tmp_path / "icon.ico"
    ico.write_bytes(b"x")
    app.root.wm_iconbitmap = MagicMock()
    with (
        patch("flowsnip.gui.platform.system", return_value="Windows"),
        patch("flowsnip.gui._resource_path", return_value=ico),
    ):
        app._set_window_icon()
    app.root.wm_iconbitmap.assert_called_once_with(str(ico))


def test_icon_elsewhere_uses_the_png_file(app, tmp_path):
    png = tmp_path / "icon.png"
    png.write_bytes(b"x")
    pil = MagicMock()
    app.root.iconphoto = MagicMock()
    with (
        patch("flowsnip.gui.platform.system", return_value="Linux"),
        patch("flowsnip.gui._resource_path", return_value=png),
        patch.dict(sys.modules, {"PIL": pil}),
    ):
        app._set_window_icon()
    app.root.iconphoto.assert_called_once_with(True, pil.ImageTk.PhotoImage())


@pytest.mark.parametrize("system", ["Windows", "Linux"])
def test_a_missing_icon_file_is_skipped(app, tmp_path, system):
    app.root.wm_iconbitmap = MagicMock()
    app.root.iconphoto = MagicMock()
    with (
        patch("flowsnip.gui.platform.system", return_value=system),
        patch("flowsnip.gui._resource_path", return_value=tmp_path / "absent"),
        patch.dict(sys.modules, {"PIL": MagicMock()}),
    ):
        app._set_window_icon()
    app.root.wm_iconbitmap.assert_not_called()
    app.root.iconphoto.assert_not_called()


def test_an_icon_error_does_not_stop_the_window(app):
    with patch("flowsnip.gui.platform.system", side_effect=RuntimeError("boom")):
        app._set_window_icon()


def test_resource_path_points_into_the_bundle_when_frozen(tmp_path):
    with patch.object(sys, "_MEIPASS", str(tmp_path), create=True):
        assert gui_module._resource_path("assets/icon.png") == (
            tmp_path / "assets/icon.png"
        )


def test_run_enters_the_main_loop(app):
    app.root.mainloop = MagicMock()
    app.run()
    app.root.mainloop.assert_called_once_with()


# -- legal terms ---------------------------------------------------------------


def test_terms_are_scheduled_after_the_window_draws(app):
    assert (150, app.check_terms, ()) in app.root.after_calls


def test_terms_already_agreed_are_not_asked_again(app):
    with patch("flowsnip.gui.dialogs.ask_terms") as ask:
        app.check_terms()
    ask.assert_not_called()


def test_agreeing_to_the_terms_is_remembered(app, settings_file):
    app.config.ui.disclaimer_accepted = 0
    with patch("flowsnip.gui.dialogs.ask_terms", return_value=True):
        app.check_terms()
    assert _saved(settings_file).ui.disclaimer_accepted == DISCLAIMER_VERSION
    assert not app.root.destroyed


def test_refusing_the_terms_closes_the_app(app, manager):
    app.config.ui.disclaimer_accepted = 0
    with patch("flowsnip.gui.dialogs.ask_terms", return_value=False):
        app.check_terms()
    assert app.root.destroyed
    assert app.config.ui.disclaimer_accepted == 0
    manager.shutdown.assert_called_once_with()


# -- links box -----------------------------------------------------------------


def test_the_download_button_counts_the_links_typed(app):
    app.links_box.text = "https://a.example/1\nhttps://b.example/2\n"
    app.links_box.bindings["<KeyRelease>"](None)
    assert app.download_button.options["text"] == "Download 2 links"


def test_a_bad_line_is_reported_on_leaving_the_box_not_while_typing(app):
    app.links_box.text = "https://a.example/1\nlighthouses part 3"
    app.links_edited()
    assert app.problem_label.options["text"].startswith("")
    app.links_box.bindings["<FocusOut>"](None)
    assert app.problem_label.options["text"] == (
        'Line 2 is not a link: "lighthouses part 3". Fix it or remove it.'
    )
    assert app.links_box.options["border_color"] == theme.BAD


def test_fixing_the_bad_line_clears_the_message_at_once(app):
    app.links_box.text = "nope"
    app.links_left()
    app.links_box.text = "https://a.example/1"
    app.links_edited()
    assert app.problem_label.options["text"] == ""
    assert app.links_box.options["border_color"] == theme.FIELD_BORDER


def test_download_with_an_empty_box_asks_for_a_link(app, manager):
    app.download()
    assert app.problem_label.options["text"] == "Paste at least one link first."
    manager.add_multiple_downloads.assert_not_called()


def test_download_with_only_bad_lines_names_the_bad_line(app, manager):
    app.links_box.text = "nope"
    app.download()
    assert app.problem_label.options["text"].startswith("Line 1 is not a link")
    assert app.links_box.text == "nope"
    manager.add_multiple_downloads.assert_not_called()


def test_download_queues_valid_links_and_keeps_the_bad_lines(app, manager):
    app.links_box.text = "https://a.example/1\nnope\nhttps://b.example/2"
    press(app.download_button)
    manager.add_multiple_downloads.assert_called_once_with(
        ["https://a.example/1", "https://b.example/2"]
    )
    assert app.links_box.text == "nope"
    assert app.problem_label.options["text"].startswith("Line 2 is not a link")


def test_download_empties_the_box_when_every_line_was_a_link(app):
    app.links_box.text = "https://a.example/1"
    app.download()
    assert app.links_box.text == ""
    assert app.problem_label.options["text"] == ""


def test_the_button_stays_ready_so_a_second_batch_is_added_at_once(app, manager):
    app.links_box.text = "https://a.example/1\nhttps://a.example/2"
    app.download()
    assert app.download_button.options["text"] == "Download"
    app.links_box.text = "https://b.example/3"
    app.links_edited()
    assert app.download_button.options["text"] == "Download 1 link"
    app.download()
    assert manager.add_multiple_downloads.call_args_list == [
        ((["https://a.example/1", "https://a.example/2"],),),
        ((["https://b.example/3"],),),
    ]


def test_download_starts_the_queue_when_auto_start_is_on(app, manager):
    app.config.ui.auto_start_downloads = True
    app.links_box.text = "https://a.example/1"
    app.download()
    manager.start_downloads.assert_called_once_with()


def test_download_leaves_the_queue_stopped_when_auto_start_is_off(app, manager):
    app.links_box.text = "https://a.example/1"
    app.download()
    manager.start_downloads.assert_not_called()


def test_control_return_in_the_box_downloads(app, manager):
    app.links_box.text = "https://a.example/1"
    result = app.links_box.bindings["<Control-Return>"](None)
    assert result == "break"
    manager.add_multiple_downloads.assert_called_once()


def _paste(app, before, after, cursor):
    """Paste into the box: it held ``before``, then ``after`` with the cursor."""
    app.links_box.text = before
    result = app.links_box.bindings["<<Paste>>"](None)
    app.links_box.text = after
    app.links_box.cursor = cursor
    flush(app.root)
    return result


def test_pasting_a_link_starts_a_new_line_for_the_next_one(app):
    result = _paste(app, "", "https://a.example/1", "1.19")
    assert result is None  # the paste itself still happens
    assert app.links_box.text == "https://a.example/1\n"
    assert app.links_box.cursor == "2.0"
    assert app.download_button.options["text"] == "Download 1 link"
    assert app.problem_label.options["text"] == ""


def test_pasting_a_link_above_other_links_opens_a_line_below_it(app):
    _paste(
        app, "\nhttps://b.example/2", "https://a.example/1\nhttps://b.example/2", "1.19"
    )
    assert app.links_box.text == "https://a.example/1\n\nhttps://b.example/2"
    assert app.links_box.cursor == "2.0"


def test_pasting_a_link_above_an_empty_line_moves_to_it(app):
    _paste(
        app,
        "\n\nhttps://b.example/2",
        "https://a.example/1\n\nhttps://b.example/2",
        "1.19",
    )
    assert app.links_box.text == "https://a.example/1\n\nhttps://b.example/2"
    assert app.links_box.cursor == "2.0"


def test_pasting_something_that_is_not_a_link_waits_to_be_fixed(app):
    _paste(app, "https://a.example/1\n", "https://a.example/1\nlighthouses", "2.11")
    assert app.links_box.text == "https://a.example/1\nlighthouses"
    assert app.links_box.cursor == "2.11"
    assert app.problem_label.options["text"].startswith("Line 2 is not a link")


def test_pasting_a_link_onto_the_end_of_another_is_named_as_a_problem(app):
    joined = "https://a.example/1https://b.example/2"
    _paste(app, "https://a.example/1", joined, "1.38")
    assert app.links_box.text == joined
    assert app.problem_label.options["text"].startswith("Line 1 is not a link")


def test_pasting_into_the_middle_of_a_line_adds_nothing(app):
    _paste(app, "https://a.example/", "https://a.example/1", "1.8")
    assert app.links_box.text == "https://a.example/1"
    assert app.links_box.cursor == "1.8"


def test_a_paste_that_pasted_nothing_adds_no_line(app):
    _paste(app, "https://a.example/1", "https://a.example/1", "1.19")
    assert app.links_box.text == "https://a.example/1"
    assert app.links_box.cursor == "1.19"


def test_middle_click_paste_is_handled_the_same_way(app):
    app.links_box.text = ""
    app.links_box.bindings["<<PasteSelection>>"](None)
    app.links_box.text = "https://a.example/1"
    app.links_box.cursor = "1.19"
    flush(app.root)
    assert app.links_box.text == "https://a.example/1\n"


def test_a_found_title_replaces_the_link_in_the_row(app):
    item = DownloadItem(url="https://a.example/1")
    app.handle_event("download_added", item)
    assert app.rows[item.id].title_label.options["text"] == "https://a.example/1"
    item.title = "How lighthouses work"
    app.handle_event("download_titled", item)
    assert app.rows[item.id].title_label.options["text"] == "How lighthouses work"


# -- queue rows ----------------------------------------------------------------


def test_an_empty_queue_explains_what_to_do(app):
    assert app.empty_label.visible
    assert app.empty_label.options["text"].startswith("Nothing in the queue yet")
    assert app.counts_label.options["text"] == "Nothing in the queue"


def test_an_added_download_gets_a_row_and_is_counted(app):
    item = _add(app)
    row = app.rows[item.id]
    assert row.title_label.options["text"] == "How lighthouses work"
    assert row.status_label.options["text"] == "Waiting"
    assert not app.empty_label.visible
    assert app.tabs.value == "Queue 1"
    assert app.counts_label.options["text"] == "1 waiting · 1 in all"


def test_adding_the_same_download_twice_keeps_one_row(app):
    item = _add(app)
    app.handle_event("download_added", item)
    assert len(app.rows) == 1


def test_progress_updates_the_row(app):
    item = _add(app)
    item.status = DownloadStatus.DOWNLOADING
    item.progress = 62.0
    item.speed = "11.2 Mbps"
    item.resolution = "2160p"
    app.handle_event("download_progress", item)
    row = app.rows[item.id]
    assert row.status_label.options["text"] == "Downloading"
    assert row.status_label.options["text_color"] == theme.ACCENT
    assert row.percent_label.options["text"] == "62%"
    assert row.progress_bar.value == pytest.approx(0.62)
    assert row.detail_label.options["text"] == "2160p"
    assert row.speed_label.options["text"] == "11.2 Mbps"


def test_a_started_download_shows_in_the_title_and_counts(app):
    item = _add(app)
    item.status = DownloadStatus.DOWNLOADING
    app.handle_event("download_started", item)
    assert app.root.title_text.endswith("1 downloading")
    assert app.stop_button.options["state"] == "normal"


def test_a_failed_download_sorts_first_and_offers_retry_and_remove(app):
    first = _add(app, created_at=1)
    second = _add(app, created_at=2)
    second.status = DownloadStatus.FAILED
    second.error_message = "ERROR: Sign in to confirm"
    app.handle_event("download_failed", second)
    assert app.rows[second.id].layout["row"] == 1
    assert app.rows[first.id].layout["row"] == 2
    assert app.rows[second.id].number_label.options["text"] == "1"
    assert app.rows[first.id].number_label.options["text"] == "2"
    row = app.rows[second.id]
    assert row.detail_label.options["text"].startswith("Needs sign-in.")
    assert list(row.action_buttons) == [
        presenter.ACTION_RETRY,
        presenter.ACTION_REMOVE,
    ]
    assert [b.options["text"] for b in row.action_buttons.values()] == [
        "Retry",
        "Remove",
    ]


def test_action_buttons_are_replaced_when_the_state_changes(app):
    item = _add(app)
    row = app.rows[item.id]
    cancel = row.action_buttons[presenter.ACTION_CANCEL]
    item.status = DownloadStatus.COMPLETED
    app.handle_event("download_completed", item)
    assert cancel.destroyed
    assert list(row.action_buttons) == [presenter.ACTION_REMOVE]


def test_an_event_for_an_unknown_download_is_ignored(app):
    app.handle_event("download_progress", _item())
    app.handle_event("download_removed", {"id": "missing", "queue": "failed"})
    assert app.rows == {}


def test_a_cancelled_download_leaves_the_queue(app):
    item = _add(app)
    row = app.rows[item.id]
    app.handle_event("download_cancelled", item)
    assert app.rows == {} and app.items == {}
    assert row.destroyed
    assert app.empty_label.visible


def test_a_removed_download_leaves_the_queue(app):
    item = _add(app, DownloadStatus.COMPLETED)
    app.handle_event("download_removed", {"id": item.id, "queue": "completed"})
    assert app.rows == {}
    assert app.tabs.value == "Queue 0"


def test_finished_downloads_stay_unless_auto_remove_is_on(app, manager):
    item = _add(app)
    item.status = DownloadStatus.COMPLETED
    app.root.after_calls.clear()
    app.handle_event("download_completed", item)
    assert app.root.after_calls == []
    assert app.rows[item.id].status_label.options["text"] == "Done"


def test_auto_remove_takes_a_finished_download_out_shortly_after(app, manager):
    app.config.ui.auto_remove_completed = True
    item = _add(app)
    item.status = DownloadStatus.COMPLETED
    app.root.after_calls.clear()
    app.handle_event("download_completed", item)
    assert app.root.after_calls[0][0] == gui_module.AUTO_REMOVE_MS
    flush(app.root)
    manager.remove_download.assert_called_once_with(item.id, "completed")


def test_pausing_the_queue_marks_waiting_rows_paused(app, manager):
    item = _add(app)
    manager.is_running = True
    manager.is_paused = True
    app.handle_event("downloads_paused", None)
    assert app.rows[item.id].status_label.options["text"] == "Paused"
    assert app.queue_button.options["text"] == "Resume queue"


def test_a_retried_download_goes_back_to_waiting(app):
    item = _add(app, DownloadStatus.FAILED)
    item.status = DownloadStatus.PENDING
    app.handle_event("download_retried", item)
    assert app.rows[item.id].status_label.options["text"] == "Waiting"


def test_long_titles_are_cut_to_fit_and_refit_when_the_window_changes(app):
    item = _add(app, title="A" * 300)
    row = app.rows[item.id]
    before = row.title_label.options["text"]
    assert before.endswith("...") and len(before) < 300
    app._on_configure(SimpleNamespace(widget=app.root, width=1900, height=800))
    after = row.title_label.options["text"]
    assert len(after) > len(before)


def test_setting_the_text_width_of_an_undrawn_row_waits_for_its_first_view(app):
    row = gui_module.QueueRow(app.queue_frame, _item(), app.row_action)
    row.set_text_width(10, 10, 100)
    assert row.title_label.options["text"] == ""


# -- row actions -----------------------------------------------------------------


def test_cancel_on_a_row_cancels_that_download(app, manager):
    item = _add(app)
    press(app.rows[item.id].action_buttons[presenter.ACTION_CANCEL])
    manager.cancel_download.assert_called_once_with(item.id)


def test_retry_on_a_failed_row_retries_it(app, manager):
    item = _add(app, DownloadStatus.FAILED)
    press(app.rows[item.id].action_buttons[presenter.ACTION_RETRY])
    manager.retry_download.assert_called_once_with(item.id)


def test_remove_on_a_failed_row_removes_it_from_the_failed_list(app, manager):
    item = _add(app, DownloadStatus.FAILED)
    press(app.rows[item.id].action_buttons[presenter.ACTION_REMOVE])
    manager.remove_download.assert_called_once_with(item.id, "failed")


def test_remove_on_a_finished_row_removes_it_from_the_finished_list(app, manager):
    item = _add(app, DownloadStatus.COMPLETED)
    press(app.rows[item.id].action_buttons[presenter.ACTION_REMOVE])
    manager.remove_download.assert_called_once_with(item.id, "completed")


# -- queue controls --------------------------------------------------------------


def test_start_queue_is_disabled_until_something_waits(app):
    assert app.queue_button.options["text"] == "Start queue"
    assert app.queue_button.options["state"] == "disabled"
    _add(app)
    assert app.queue_button.options["state"] == "normal"


def test_the_queue_button_starts_a_stopped_queue(app, manager):
    press(app.queue_button)
    manager.start_downloads.assert_called_once_with()


def test_the_queue_button_pauses_a_running_queue(app, manager):
    manager.is_running = True
    app.toggle_queue()
    manager.pause_downloads.assert_called_once_with()


def test_the_queue_button_resumes_a_paused_queue(app, manager):
    manager.is_running = True
    manager.is_paused = True
    app.toggle_queue()
    manager.resume_downloads.assert_called_once_with()


def test_stop_all_is_disabled_when_nothing_is_downloading(app):
    assert app.stop_button.options["state"] == "disabled"


def test_stop_all_says_what_it_will_do_and_stops_on_agreement(app, manager):
    _add(app, DownloadStatus.DOWNLOADING)
    _add(app, DownloadStatus.DOWNLOADING)
    with patch("flowsnip.gui.dialogs.ask", return_value=True) as ask:
        press(app.stop_button)
    title, message, confirm, cancel = ask.call_args.args[1:5]
    assert title == "Stop 2 downloads?"
    assert "waiting stay in the queue" in message
    assert (confirm, cancel) == ("Stop 2 downloads", "Keep downloading")
    assert ask.call_args.kwargs == {"danger": True}
    manager.stop_downloads.assert_called_once_with()
    assert app.stop_button.options["text"] == "Stopping..."
    flush(app.root)
    assert app.stop_button.options["text"] == "Stop all"


def test_stop_all_for_one_download_uses_the_singular(app):
    _add(app, DownloadStatus.DOWNLOADING)
    with patch("flowsnip.gui.dialogs.ask", return_value=False) as ask:
        app.stop_all()
    assert ask.call_args.args[1] == "Stop 1 download?"


def test_stop_all_does_nothing_when_the_person_keeps_downloading(app, manager):
    _add(app, DownloadStatus.DOWNLOADING)
    with patch("flowsnip.gui.dialogs.ask", return_value=False):
        app.stop_all()
    manager.stop_downloads.assert_not_called()
    assert app.stop_button.options["text"] == "Stop all"


def test_stop_all_with_nothing_running_stops_without_asking(app, manager):
    with patch("flowsnip.gui.dialogs.ask") as ask:
        app.stop_all()
    ask.assert_not_called()
    manager.stop_downloads.assert_called_once_with()


@pytest.mark.parametrize(
    ("system", "opener"),
    [
        ("Windows", os.path.join("C:", "explorer.exe")),
        ("Darwin", "open"),
        ("Linux", "xdg-open"),
    ],
)
def test_open_folder_uses_the_system_file_manager(app, system, opener, monkeypatch):
    monkeypatch.setenv("SystemRoot", "C:")
    with (
        patch("flowsnip.gui.platform.system", return_value=system),
        patch("flowsnip.gui.subprocess.Popen") as popen,
    ):
        app.open_folder()
    popen.assert_called_once_with([opener, str(app.config.download.download_directory)])


def test_open_folder_failure_says_what_happened(app):
    with (
        patch("flowsnip.gui.subprocess.Popen", side_effect=OSError(2, "No such file")),
        patch("flowsnip.gui.messagebox.showerror") as showerror,
    ):
        app.open_folder()
    title, message = showerror.call_args.args
    assert title == "Folder not opened"
    assert "No such file" in message and "still saved there" in message


# -- tabs and activity log -------------------------------------------------------


def test_the_queue_is_shown_first(app):
    assert app.queue_frame.visible and not app.log_frame.visible


def test_the_activity_log_tab_swaps_the_queue_for_the_log(app):
    app.show_tab(TAB_LOG)
    assert app.log_frame.visible and not app.queue_frame.visible
    assert app.tabs.value == TAB_LOG
    _add(app)
    assert app.tabs.value == TAB_LOG
    assert app.tabs.options["values"] == ["Queue 1", TAB_LOG]
    app.show_tab("Queue 1")
    assert app.queue_frame.visible and not app.log_frame.visible


def test_log_lines_carry_the_time(app):
    app.handle_event("log_message", {"message": "Starting download: A talk"})
    assert app.log_box.text == "14:02:08  Starting download: A talk\n"
    assert app.log_box.options["state"] == "disabled"


def test_the_log_drops_its_oldest_lines_past_the_limit(app):
    for number in range(MAX_LOG_LINES + 1):
        app.log_message(f"line {number}")
    lines = app.log_box.text.splitlines()
    assert len(lines) == MAX_LOG_LINES + 1 - gui_module.LOG_TRIM_LINES
    assert lines[0].endswith(f"line {gui_module.LOG_TRIM_LINES}")
    assert lines[-1].endswith(f"line {MAX_LOG_LINES}")


def test_copy_all_puts_the_log_on_the_clipboard_and_says_so(app):
    app.log_message("one")
    press(app.copy_log_button)
    assert app.root.clipboard == "14:02:08  one\n"
    assert app.copy_log_button.options["text"] == "Copied"
    flush(app.root)
    assert app.copy_log_button.options["text"] == "Copy all"


def test_clear_empties_the_log(app):
    app.log_message("one")
    app.clear_log()
    assert app.log_box.text == ""
    assert app._log_line_count == 0


# -- events from download threads ------------------------------------------------


def test_progress_events_are_throttled_per_download(app):
    item = _item()
    app.root.after_calls.clear()
    with patch("flowsnip.gui.time.monotonic", side_effect=[100.0, 100.05, 100.2]):
        app.progress_callback("download_progress", item)
        app.progress_callback("download_progress", item)
        app.progress_callback("download_progress", item)
    assert len(app.root.after_calls) == 2


def test_other_events_are_always_handed_to_the_window(app):
    app.root.after_calls.clear()
    app.progress_callback("log_message", {"message": "hello"})
    assert app.root.after_calls == [
        (0, app.handle_event, ("log_message", {"message": "hello"}))
    ]


# -- options rail visibility -----------------------------------------------------


def test_the_rail_is_shown_at_the_default_width(app):
    assert app.rail.visible and not app.summary_bar.visible


def test_hiding_the_rail_shows_a_summary_of_the_options(app):
    press(app.rail.hide_button)
    assert not app.rail.visible and app.summary_bar.visible
    assert app.summary_label.options["text"] == presenter.options_summary(app.config)


def test_showing_the_rail_again_hides_the_summary(app):
    app.set_rail_visible(False)
    app.set_rail_visible(True)
    assert app.rail.visible and not app.summary_bar.visible


def test_a_row_with_no_progress_yet_shows_no_progress_bar(app):
    item = _add(app)
    assert not app.rows[item.id].progress_bar.visible

    item.status = DownloadStatus.DOWNLOADING
    item.progress = 40
    app.handle_event("download_started", item)
    assert app.rows[item.id].progress_bar.visible

    item.status = DownloadStatus.PENDING
    item.progress = 0
    app.handle_event("download_retried", item)
    assert not app.rows[item.id].progress_bar.visible


def test_a_resize_that_arrives_while_the_window_is_being_built_is_harmless(
    test_config, manager, settings_file
):
    import flowsnip.gui as gui_module

    real_rail = gui_module.OptionsRail

    def rail_built_during_a_resize(master, *args, **kwargs):
        handler = master.bindings.get("<Configure>")
        if handler:
            handler(SimpleNamespace(widget=master, width=900, height=600))
        return real_rail(master, *args, **kwargs)

    with (
        patch("flowsnip.gui.DownloadManager", return_value=manager),
        patch("flowsnip.gui.OptionsRail", rail_built_during_a_resize),
    ):
        app = FlowSnipGUI(test_config, settings_file)

    app.root.bindings["<Configure>"](
        SimpleNamespace(widget=app.root, width=900, height=600)
    )
    assert not app.rail.visible
    assert app.summary_bar.visible


def test_a_window_saved_narrow_opens_with_the_rail_folded(
    test_config, manager, settings_file
):
    test_config.ui.window_width = 900
    with patch("flowsnip.gui.DownloadManager", return_value=manager):
        app = FlowSnipGUI(test_config, settings_file)
    assert not app.rail.visible
    assert app.summary_bar.visible


def test_the_fold_width_follows_the_display_scaling(app):
    app.root._get_window_scaling = lambda: 2.0
    app._on_configure(SimpleNamespace(widget=app.root, width=1900, height=800))
    assert not app.rail.visible
    app._on_configure(SimpleNamespace(widget=app.root, width=2100, height=800))
    assert app.rail.visible


def test_a_narrow_window_folds_the_rail_and_a_wide_one_brings_it_back(app):
    app._on_configure(SimpleNamespace(widget=app.root, width=950, height=800))
    assert not app.rail.visible
    app._on_configure(SimpleNamespace(widget=app.root, width=940, height=800))
    assert not app.rail.visible
    app._on_configure(SimpleNamespace(widget=app.root, width=1100, height=800))
    assert app.rail.visible


def test_a_manual_choice_holds_until_the_width_crosses_the_threshold(app):
    app._on_configure(SimpleNamespace(widget=app.root, width=950, height=800))
    app.set_rail_visible(True)
    app._on_configure(SimpleNamespace(widget=app.root, width=960, height=800))
    assert app.rail.visible


def test_resize_events_of_child_widgets_are_ignored(app):
    app._on_configure(SimpleNamespace(widget=app.links_box, width=100, height=800))
    assert app.rail.visible


# -- status bar ------------------------------------------------------------------


def test_the_status_bar_shows_the_yt_dlp_version(app):
    assert app.ytdlp_label.options["text"] == "yt-dlp 2026.12.06"


def test_the_status_bar_says_when_automatic_updates_are_off(app):
    app.rail.ytdlp_var.set(False)
    app.rail.set_update_ytdlp()
    assert app.ytdlp_label.options["text"] == (
        "yt-dlp 2026.12.06, automatic updates are off"
    )


def test_set_ytdlp_status_replaces_the_line(app):
    app.set_ytdlp_status("yt-dlp 2026.12.08, updated automatically just now")
    assert app.ytdlp_label.options["text"].endswith("updated automatically just now")


def test_a_new_flowsnip_version_is_a_link_not_a_banner(app):
    assert not app.flowsnip_button.visible
    app.show_flowsnip_update("v0.1.6", "https://example.com/release")
    assert app.flowsnip_button.visible
    assert app.flowsnip_button.options["text"] == "FlowSnip 0.1.6 is available"
    with patch("flowsnip.gui.webbrowser.open") as opened:
        press(app.flowsnip_button)
    opened.assert_called_once_with("https://example.com/release")


def test_recording_an_update_check_saves_and_shows_the_time(app, settings_file):
    when = datetime(2026, 12, 12, 9, 14, tzinfo=timezone.utc)
    app.record_update_check(when)
    assert _saved(settings_file).updates.last_checked == when
    assert app.rail.last_checked_label.options["text"].startswith("Last checked ")


def test_a_notice_shows_in_the_status_bar_and_the_log_then_clears(app):
    app.notify("Settings exported to /tmp/x.json")
    assert app.counts_label.options["text"] == "Settings exported to /tmp/x.json"
    assert "Settings exported to /tmp/x.json" in app.log_box.text
    _add(app)
    assert app.counts_label.options["text"] == "Settings exported to /tmp/x.json"
    app._clear_notice()
    assert app.counts_label.options["text"] == "1 waiting · 1 in all"


def test_a_second_notice_replaces_the_first(app):
    app.notify("first")
    first_job = app._notice_job
    app.notify("second")
    assert app.root.cancelled_jobs == [first_job]
    assert app.counts_label.options["text"] == "second"


def test_last_checked_text_variants():
    assert _last_checked_text(None) == "Not checked yet"
    assert _last_checked_text(datetime(2026, 12, 12, 9, 14)) == (
        "Last checked 12 Dec 2026, 09:14"
    )
    aware = datetime(2026, 12, 12, 9, 14, tzinfo=timezone.utc)
    expected = aware.astimezone().strftime("%d %b %Y, %H:%M")
    assert _last_checked_text(aware) == f"Last checked {expected}"


# -- saving and closing ----------------------------------------------------------


def test_a_failed_save_is_logged_once_and_recovers(app):
    with patch.object(Config, "save_to_file", side_effect=OSError(13, "denied")):
        app.save_config()
        app.save_config()
    assert app.log_box.text.count("Could not save settings") == 1
    assert "denied" in app.log_box.text
    app.save_config()
    with patch.object(Config, "save_to_file", side_effect=OSError(13, "denied")):
        app.save_config()
    assert app.log_box.text.count("Could not save settings") == 2


def test_closing_saves_the_window_size_and_shuts_downloads_down(
    app, manager, settings_file
):
    app.root.geometry_text = "1000x700+5+5"
    app.root.bindings["WM_DELETE_WINDOW"]()
    saved = _saved(settings_file)
    assert (saved.ui.window_width, saved.ui.window_height) == (1000, 700)
    manager.shutdown.assert_called_once_with()
    assert app.root.destroyed


def test_closing_ignores_a_window_size_it_cannot_read(app):
    app.root.geometry_text = "strange"
    app.on_closing()
    assert (app.config.ui.window_width, app.config.ui.window_height) == (1200, 800)


def test_the_window_closes_even_if_shutdown_fails(app, manager):
    manager.shutdown.side_effect = RuntimeError("boom")
    with pytest.raises(RuntimeError):
        app.on_closing()
    assert app.root.destroyed


# -- options rail ----------------------------------------------------------------


def test_the_rail_shows_the_saved_options(app):
    rail = app.rail
    assert rail.format_buttons.value == presenter.FORMAT_VIDEO
    assert rail.quality_menu.value == "Best Quality"
    assert rail.quality_menu.options["values"] == list(VIDEO_QUALITY_PRESETS)
    assert rail.parallel_label.options["text"] == "2"
    assert rail.browser_menu.value == presenter.NOT_SET
    assert rail.theme_menu.value == "Dark"
    assert rail.frequency_menu.value == "Daily"
    assert rail.cookie_file_label.options["text"] == "Cookie file: none"
    assert rail.cookie_clear_button.options["state"] == "disabled"
    assert rail.last_checked_label.options["text"] == "Not checked yet"
    assert rail.subtitles_var.get() is True


def test_choosing_audio_switches_the_quality_list_to_bitrates(app, settings_file):
    app.rail.set_format(presenter.FORMAT_AUDIO)
    assert app.config.download.audio_only is True
    assert app.rail.quality_menu.options["values"] == list(
        presenter.AUDIO_QUALITY_CHOICES
    )
    assert app.rail.quality_menu.value == "Best quality"
    assert _saved(settings_file).download.audio_only is True


def test_choosing_an_audio_quality_sets_the_bitrate(app):
    app.rail.set_format(presenter.FORMAT_AUDIO)
    app.rail.set_quality("320 kbps")
    assert app.config.download.audio_quality == "320"


def test_choosing_a_video_quality_sets_the_preset(app):
    app.rail.set_quality("720p")
    assert app.config.download.video_quality == VIDEO_QUALITY_PRESETS["720p"]


def test_choosing_custom_keeps_the_custom_format(app):
    app.config.download.video_quality = "bestvideo[fps>30]"
    app.rail.set_quality("Custom")
    assert app.config.download.video_quality == "bestvideo[fps>30]"


def test_subtitles_checkbox_sets_the_option(app):
    app.rail.subtitles_var.set(False)
    app.rail.set_subtitles()
    assert app.config.ytdl.embed_subs is False


def test_change_folder_sets_the_download_folder(app, tmp_path, settings_file):
    target = tmp_path / "new" / "place"
    with patch("flowsnip.gui.filedialog.askdirectory", return_value=str(target)):
        app.rail.choose_folder()
    assert app.config.download.download_directory == target
    assert target.is_dir()
    assert _saved(settings_file).download.download_directory == target


def test_change_folder_cancelled_changes_nothing(app):
    before = app.config.download.download_directory
    with patch("flowsnip.gui.filedialog.askdirectory", return_value=""):
        app.rail.choose_folder()
    assert app.config.download.download_directory == before


def test_change_folder_to_an_unusable_folder_says_so_and_keeps_the_old_one(app):
    before = app.config.download.download_directory
    with (
        patch("flowsnip.gui.filedialog.askdirectory", return_value="/nope"),
        patch.object(Path, "mkdir", side_effect=OSError(13, "Permission denied")),
        patch("flowsnip.gui.messagebox.showerror") as showerror,
    ):
        app.rail.choose_folder()
    assert app.config.download.download_directory == before
    title, message = showerror.call_args.args
    assert title == "Folder not changed"
    assert "Permission denied" in message and "previous folder" in message


def test_browser_cookies_choice_is_stored_in_lower_case(app):
    app.rail.set_browser("Brave")
    assert app.config.download.cookies_from_browser == "brave"
    app.rail.set_browser(presenter.NOT_SET)
    assert app.config.download.cookies_from_browser is None


def test_a_cookie_file_can_be_chosen_and_cleared(app):
    with patch(
        "flowsnip.gui.filedialog.askopenfilename", return_value="/home/sam/c.txt"
    ):
        app.rail.choose_cookie_file()
    assert app.config.download.cookies_file == "/home/sam/c.txt"
    assert app.rail.cookie_file_label.options["text"] == "Cookie file: c.txt"
    assert app.rail.cookie_clear_button.options["state"] == "normal"
    app.rail.clear_cookie_file()
    assert app.config.download.cookies_file is None
    assert app.rail.cookie_clear_button.options["state"] == "disabled"


def test_cancelling_the_cookie_file_dialog_changes_nothing(app):
    with patch("flowsnip.gui.filedialog.askopenfilename", return_value=""):
        app.rail.choose_cookie_file()
    assert app.config.download.cookies_file is None


def test_queue_checkboxes_set_their_options(app):
    app.rail.auto_start_var.set(True)
    app.rail.set_auto_start()
    app.rail.auto_remove_var.set(True)
    app.rail.set_auto_remove()
    assert app.config.ui.auto_start_downloads is True
    assert app.config.ui.auto_remove_completed is True


def test_the_parallel_stepper_stays_between_one_and_ten(app):
    app.config.download.max_parallel_downloads = 9
    app.rail.step_parallel(1)
    app.rail.step_parallel(1)
    assert app.config.download.max_parallel_downloads == 10
    assert app.rail.parallel_label.options["text"] == "10"
    app.config.download.max_parallel_downloads = 1
    app.rail.step_parallel(-1)
    assert app.config.download.max_parallel_downloads == 1


def test_update_options_are_stored(app):
    app.rail.flowsnip_var.set(False)
    app.rail.set_check_flowsnip()
    app.rail.set_frequency("Weekly")
    assert app.config.updates.check_flowsnip is False
    assert app.config.updates.frequency == "weekly"


def test_follow_system_theme_is_applied_as_system(app):
    ctk.set_appearance_mode.reset_mock()
    app.rail.set_theme("Follow system")
    assert app.config.ui.theme == "system"
    ctk.set_appearance_mode.assert_called_once_with("system")


def test_export_settings_writes_the_file_and_confirms_in_place(app, tmp_path):
    target = tmp_path / "exported.json"
    with (
        patch("flowsnip.gui.filedialog.asksaveasfilename", return_value=str(target)),
        patch("flowsnip.gui.messagebox.showinfo") as showinfo,
    ):
        app.rail.export_settings()
    assert Config.load_from_file(target).download.max_parallel_downloads == 2
    assert app.counts_label.options["text"] == f"Settings exported to {target}"
    showinfo.assert_not_called()


def test_export_settings_cancelled_writes_nothing(app):
    with (
        patch("flowsnip.gui.filedialog.asksaveasfilename", return_value=""),
        patch.object(Config, "save_to_file") as save,
    ):
        app.rail.export_settings()
    save.assert_not_called()


def test_export_settings_failure_says_what_to_do(app):
    with (
        patch("flowsnip.gui.filedialog.asksaveasfilename", return_value="/x.json"),
        patch.object(Config, "save_to_file", side_effect=OSError(30, "Read-only")),
        patch("flowsnip.gui.messagebox.showerror") as showerror,
    ):
        app.rail.export_settings()
    title, message = showerror.call_args.args
    assert title == "Settings not exported"
    assert "Read-only" in message and "Choose another folder" in message


def test_import_settings_applies_every_section_and_redraws(app, tmp_path):
    other = Config()
    other.download.max_parallel_downloads = 7
    other.download.audio_only = True
    other.download.audio_quality = "192"
    other.ui.theme = "light"
    other.updates.frequency = "weekly"
    other.updates.check_flowsnip = False
    source = tmp_path / "other.json"
    other.save_to_file(source)
    ctk.set_appearance_mode.reset_mock()
    with patch("flowsnip.gui.filedialog.askopenfilename", return_value=str(source)):
        app.rail.import_settings()
    assert app.config.download.max_parallel_downloads == 7
    assert app.config.updates.frequency == "weekly"
    assert app.config.updates.check_flowsnip is False
    assert app.rail.parallel_label.options["text"] == "7"
    assert app.rail.format_buttons.value == presenter.FORMAT_AUDIO
    assert app.rail.quality_menu.value == "192 kbps"
    assert app.rail.theme_menu.value == "Light"
    assert app.rail.frequency_menu.value == "Weekly"
    assert app.rail.flowsnip_var.get() is False
    ctk.set_appearance_mode.assert_called_once_with("light")
    assert app.counts_label.options["text"] == (
        f"Settings imported from {source}. "
        "Your download folder and sign-in are unchanged."
    )


def test_import_settings_cancelled_changes_nothing(app):
    with patch("flowsnip.gui.filedialog.askopenfilename", return_value=""):
        app.rail.import_settings()
    assert app.config.download.max_parallel_downloads == 2


@pytest.mark.parametrize(
    "content", ["not json at all", '{"download": 5}', "[]", "[" * 200_000]
)
def test_import_of_a_bad_file_says_so_and_changes_nothing(app, tmp_path, content):
    source = tmp_path / "broken.json"
    source.write_text(content, encoding="utf-8")
    with (
        patch("flowsnip.gui.filedialog.askopenfilename", return_value=str(source)),
        patch("flowsnip.gui.messagebox.showerror") as showerror,
    ):
        app.rail.import_settings()
    title, message = showerror.call_args.args
    assert title == "Settings not imported"
    assert "broken.json is not a FlowSnip settings file" in message
    assert "Your settings are unchanged." in message
    assert app.config.download.max_parallel_downloads == 2


def test_import_error_without_text_still_gives_a_reason(app, tmp_path):
    source = tmp_path / "x.json"
    with (
        patch("flowsnip.gui.filedialog.askopenfilename", return_value=str(source)),
        patch.object(Config, "load_for_import", side_effect=ValueError()),
        patch("flowsnip.gui.messagebox.showerror") as showerror,
    ):
        app.rail.import_settings()
    assert "(unknown reason)" in showerror.call_args.args[1]


def test_about_opens_once_and_is_raised_when_asked_again(app):
    with patch("flowsnip.gui.AboutDialog") as dialog:
        app.rail.show_about()
        app.rail.show_about()
    dialog.assert_called_once_with(app.rail)
    dialog.return_value.lift.assert_called_once_with()


def test_about_reopens_after_it_was_closed(app):
    with patch("flowsnip.gui.AboutDialog") as dialog:
        app.rail.show_about()
        dialog.return_value.winfo_exists.return_value = False
        app.rail.show_about()
    assert dialog.call_count == 2


def test_a_resize_that_keeps_the_width_does_not_redraw_rows(app):
    item = _add(app)
    row = app.rows[item.id]
    row.set_text_width = MagicMock()
    app._on_configure(SimpleNamespace(widget=app.root, width=1200, height=800))
    row.set_text_width.assert_not_called()


def test_an_unknown_event_changes_no_rows(app):
    item = _add(app)
    app.handle_event("something_new", None)
    assert list(app.rows) == [item.id]


# -- the queue as a table ------------------------------------------------------


def test_the_queue_has_a_header_row_naming_every_column(app):
    assert app.queue_header.visible
    assert app.queue_header.layout["row"] == 0
    assert [label.options["text"] for label in app.queue_header.labels] == [
        heading for heading, _ in presenter.QUEUE_COLUMNS
    ]


def test_a_row_puts_size_and_speed_in_their_own_columns(app):
    item = _add(app)
    item.status = DownloadStatus.DOWNLOADING
    item.progress = 40.0
    item.speed = "4.2 MiB/s"
    item.downloaded_bytes, item.total_bytes = 1024**2 * 40, 1024**2 * 100
    app.handle_event("download_progress", item)
    row = app.rows[item.id]
    assert row.size_label.options["text"] == "40 MB of 100 MB"
    assert row.speed_label.options["text"] == "4.2 MiB/s"


def test_every_cell_of_a_row_is_drawn_with_lines_between(app):
    row = app.rows[_add(app).id]
    assert len(row.cells) == len(presenter.QUEUE_COLUMNS)
    assert row.options["fg_color"] == theme.BORDER
    assert all(cell.layout["padx"][0] == 1 for cell in row.cells)
    assert row.cells[-1].layout["padx"] == (1, 1)
    assert row.rule.visible
    assert row.rule.options["fg_color"] == theme.BORDER


def test_rows_are_renumbered_when_one_is_removed(app):
    first = _add(app, created_at=1)
    second = _add(app, created_at=2)
    assert app.rows[second.id].number_label.options["text"] == "2"
    app.handle_event("download_removed", {"id": first.id})
    assert app.rows[second.id].number_label.options["text"] == "1"


def test_a_long_error_wraps_under_the_title_instead_of_being_cut(app):
    item = _add(app)
    row = app.rows[item.id]
    assert row.detail_label.options["wraplength"] == presenter.title_column_width(
        app._main_width
    )
    assert (
        row.title_label.options["wraplength"] == row.detail_label.options["wraplength"]
    )


def test_a_row_without_a_detail_hides_the_second_line(app):
    item = _add(app)
    row = app.rows[item.id]
    assert not row.detail_label.visible
    item.status = DownloadStatus.SKIPPED
    app.handle_event("download_completed", item)
    assert row.detail_label.visible
    assert row.detail_label.options["text"] == "Already in the folder"


# -- the links box height ------------------------------------------------------


def _drag(app, start_y, end_y):
    grip = app.links_grip
    grip.bindings["<ButtonPress-1>"](SimpleNamespace(y_root=start_y))
    grip.bindings["<B1-Motion>"](SimpleNamespace(y_root=end_y))
    grip.bindings["<ButtonRelease-1>"](SimpleNamespace(y_root=end_y))


def test_the_links_box_opens_ten_lines_tall(app):
    assert app.links_box.options["height"] == 204


def test_the_links_box_opens_at_the_height_saved_last_time(manager, settings_file):
    config = Config()
    config.ui.links_box_height = 300
    with (
        patch("flowsnip.gui.DownloadManager", return_value=manager),
        patch("flowsnip.gui.ytdlp_update.current_version", return_value="2026.12.06"),
    ):
        window = FlowSnipGUI(config, settings_file, clock=lambda: NOW)
    assert window.links_box.options["height"] == 300


def test_dragging_the_grip_resizes_the_links_box_and_remembers_it(app):
    _drag(app, 400, 500)
    assert app.links_box.options["height"] == 304
    assert app.config.ui.links_box_height == 304
    assert Config.load_from_file(app.config_path).ui.links_box_height == 304


def test_the_grip_cannot_push_the_table_out_of_the_window(app):
    _drag(app, 400, 2000)
    assert app.links_box.options["height"] == 330
    _drag(app, 400, -2000)
    assert app.links_box.options["height"] == 64


def test_a_drag_is_measured_in_layout_units_on_a_scaled_display(app):
    app.root._get_window_scaling = lambda: 2.0
    _drag(app, 400, 500)
    assert app.links_box.options["height"] == 254


def test_double_clicking_the_grip_goes_back_to_ten_lines(app):
    _drag(app, 400, 500)
    app.links_grip.bindings["<Double-Button-1>"](SimpleNamespace())
    assert app.links_box.options["height"] == 204
    assert app.config.ui.links_box_height == 204


def test_the_links_box_resizes_from_the_keyboard(app):
    assert app.links_box.bindings["<Alt-Down>"](SimpleNamespace()) == "break"
    assert app.links_box.options["height"] == 244
    assert app.links_box.bindings["<Alt-Up>"](SimpleNamespace()) == "break"
    assert app.links_box.options["height"] == 204
    assert app.config.ui.links_box_height == 204


def test_a_shorter_window_shrinks_the_box_but_keeps_the_chosen_height(app):
    _drag(app, 400, 500)
    assert app.links_box.options["height"] == 304
    app._on_configure(SimpleNamespace(widget=app.root, width=1200, height=600))
    assert app.links_box.options["height"] == 130
    assert app.config.ui.links_box_height == 304
    app._on_configure(SimpleNamespace(widget=app.root, width=1200, height=900))
    assert app.links_box.options["height"] == 304


def test_the_grip_says_how_to_resize_and_shows_a_resize_cursor(app):
    assert app.links_grip.options["cursor"] == "sb_v_double_arrow"
    assert "Alt+Up" in app.links_grip_label.options["text"]


def test_pointer_movement_without_a_press_on_the_grip_changes_nothing(app):
    app.links_grip.bindings["<B1-Motion>"](SimpleNamespace(y_root=900))
    assert app.links_box.options["height"] == 204
