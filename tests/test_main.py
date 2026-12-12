"""Tests for flowsnip/main.py."""

import argparse
import builtins
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

import flowsnip.main as main_module
from flowsnip.config import Config
from flowsnip.main import (
    _get_gui_class,
    _run_update_checks,
    _ytdlp_status_after,
    main,
)
from flowsnip.ytdlp_update import UpdateResult

NOW = datetime(2026, 12, 12, 9, 14, tzinfo=timezone.utc)


def _default_args(**overrides):
    args = argparse.Namespace(
        config=None,
        download_dir=None,
        quality=None,
        audio_only=None,
        audio_quality=None,
        max_parallel=None,
        theme=None,
        no_gui=False,
    )
    for k, v in overrides.items():
        setattr(args, k, v)
    return args


def _run_main(args, config=None, warning=None, app=None):
    """Run main() with the parser, config loading, yt-dlp and GUI replaced."""
    config = config or Config()
    app = app or MagicMock()
    gui_class = MagicMock(return_value=app)
    parser = MagicMock()
    parser.parse_args.return_value = args
    with (
        patch("flowsnip.main.create_arg_parser", return_value=parser),
        patch.object(Config, "load_or_default", return_value=(config, warning)) as load,
        patch("flowsnip.main.ytdlp_update.activate") as activate,
        patch("flowsnip.main.FlowSnipGUI", gui_class),
    ):
        code = main()
    return code, app, gui_class, load, activate


def _scheduled(app):
    """The (callback, args) pairs handed to app.root.after, in order."""
    return [(call.args[1], call.args[2:]) for call in app.root.after.call_args_list]


# ---------------------------------------------------------------------------
# main()
# ---------------------------------------------------------------------------


def test_main_builds_the_window_and_runs_it():
    code, app, gui_class, load, activate = _run_main(_default_args())
    assert code == 0
    gui_class.assert_called_once()
    app.run.assert_called_once_with()


def test_main_activates_side_loaded_yt_dlp_before_building_the_window():
    order = []
    app = MagicMock()
    gui_class = MagicMock(side_effect=lambda *a: order.append("gui") or app)
    parser = MagicMock()
    parser.parse_args.return_value = _default_args()
    with (
        patch("flowsnip.main.create_arg_parser", return_value=parser),
        patch.object(Config, "load_or_default", return_value=(Config(), None)),
        patch(
            "flowsnip.main.ytdlp_update.activate",
            side_effect=lambda: order.append("activate"),
        ),
        patch("flowsnip.main.FlowSnipGUI", gui_class),
    ):
        main()
    assert order == ["activate", "gui"]


def test_main_passes_the_config_path_in_use_to_the_window(tmp_path):
    custom = tmp_path / "mine.json"
    code, app, gui_class, load, _ = _run_main(_default_args(config=custom))
    load.assert_called_once_with(custom)
    assert gui_class.call_args.args[1] == custom


def test_main_uses_the_default_config_path_when_none_is_given():
    _, _, gui_class, load, _ = _run_main(_default_args())
    default = main_module.get_default_config_path()
    load.assert_called_once_with(default)
    assert gui_class.call_args.args[1] == default


def test_main_applies_command_line_overrides():
    config = Config()
    _run_main(_default_args(max_parallel=7), config=config)
    assert config.download.max_parallel_downloads == 7


def test_main_reports_an_unreadable_config_in_the_activity_log():
    _, app, _, _, _ = _run_main(_default_args(), warning="Settings were reset.")
    assert (app.log_message, ("Settings were reset.",)) in _scheduled(app)


def test_main_starts_update_checks_on_a_background_thread():
    _, app, _, _, _ = _run_main(_default_args())
    starter = app.root.after.call_args_list[-1].args[1]
    with patch("flowsnip.main.threading.Thread") as thread:
        starter()
    assert thread.call_args.kwargs["target"] is _run_update_checks
    assert thread.call_args.kwargs["daemon"] is True
    thread.return_value.start.assert_called_once_with()


def test_main_skips_update_checks_when_both_are_off():
    config = Config()
    config.updates.check_flowsnip = False
    config.updates.check_ytdlp = False
    _, app, _, _, _ = _run_main(_default_args(), config=config)
    app.root.after.assert_not_called()


def test_main_no_gui_exits_before_loading_anything(capsys):
    code, _, gui_class, load, activate = _run_main(_default_args(no_gui=True))
    assert code == 1
    assert "not implemented" in capsys.readouterr().out
    gui_class.assert_not_called()
    load.assert_not_called()
    activate.assert_not_called()


def test_main_keyboard_interrupt_returns_one(capsys):
    app = MagicMock()
    app.run.side_effect = KeyboardInterrupt
    code, *_ = _run_main(_default_args(), app=app)
    assert code == 1
    assert "interrupted" in capsys.readouterr().out


def test_main_reports_a_startup_error(capsys):
    app = MagicMock()
    app.run.side_effect = RuntimeError("no display")
    code, *_ = _run_main(_default_args(), app=app)
    assert code == 1
    assert "Error starting application: no display" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# _get_gui_class
# ---------------------------------------------------------------------------


def test_get_gui_class_imports_and_caches():
    with patch.object(main_module, "FlowSnipGUI", None):
        result = _get_gui_class()

        import flowsnip.gui as gui_module

        assert result is gui_module.FlowSnipGUI
        assert main_module.FlowSnipGUI is gui_module.FlowSnipGUI


def test_get_gui_class_missing_tkinter_raises_runtime_error(capsys):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "flowsnip.gui":
            raise ModuleNotFoundError("No module named 'tkinter'", name="tkinter")
        return real_import(name, *args, **kwargs)

    with (
        patch.object(main_module, "FlowSnipGUI", None),
        patch("builtins.__import__", side_effect=fake_import),
    ):
        try:
            _get_gui_class()
            raise AssertionError("expected RuntimeError")
        except RuntimeError as exc:
            assert "GUI dependencies are not installed" in str(exc)

    assert "tkinter/customtkinter" in capsys.readouterr().out


def test_get_gui_class_missing_unrelated_module_reraises():
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "flowsnip.gui":
            raise ModuleNotFoundError("No module named 'foo'", name="foo")
        return real_import(name, *args, **kwargs)

    with (
        patch.object(main_module, "FlowSnipGUI", None),
        patch("builtins.__import__", side_effect=fake_import),
    ):
        try:
            _get_gui_class()
            raise AssertionError("expected ModuleNotFoundError")
        except ModuleNotFoundError as exc:
            assert exc.name == "foo"


# ---------------------------------------------------------------------------
# _run_update_checks
# ---------------------------------------------------------------------------


def _check(config, flowsnip_version=None, result=None, should_check=True):
    app = MagicMock()
    result = result or UpdateResult("up_to_date", "2026.12.06", True, "")
    with (
        patch("flowsnip.main.updater.should_check", return_value=should_check),
        patch(
            "flowsnip.main.updater.check_flowsnip_update",
            return_value=flowsnip_version,
        ) as check_flowsnip,
        patch("flowsnip.main.ytdlp_update.current_version", return_value="2026.12.06"),
        patch("flowsnip.main.ytdlp_update.update", return_value=result) as update,
    ):
        _run_update_checks(app, config, clock=lambda: NOW)
    return app, check_flowsnip, update


def test_no_check_runs_when_it_is_not_due():
    app, check_flowsnip, update = _check(Config(), should_check=False)
    app.root.after.assert_not_called()
    check_flowsnip.assert_not_called()
    update.assert_not_called()


def test_a_new_flowsnip_version_is_offered_with_its_release_page():
    app, _, _ = _check(Config(), flowsnip_version="v0.1.6")
    assert (
        app.show_flowsnip_update,
        ("v0.1.6", "https://github.com/rajeshsub/FlowSnip/releases/tag/v0.1.6"),
    ) in _scheduled(app)


def test_no_flowsnip_offer_when_it_is_current():
    app, _, _ = _check(Config())
    assert app.show_flowsnip_update not in [cb for cb, _ in _scheduled(app)]


def test_flowsnip_check_is_skipped_when_switched_off():
    config = Config()
    config.updates.check_flowsnip = False
    _, check_flowsnip, update = _check(config)
    check_flowsnip.assert_not_called()
    update.assert_called_once_with()


def test_yt_dlp_is_updated_silently_and_the_status_line_follows():
    result = UpdateResult("updated", "2026.12.08", True, "")
    app, _, _ = _check(Config(), result=result)
    lines = [args[0] for cb, args in _scheduled(app) if cb is app.set_ytdlp_status]
    assert lines == [
        "yt-dlp 2026.12.06, checking for updates",
        "yt-dlp 2026.12.08, updated automatically just now",
    ]


def test_yt_dlp_update_is_skipped_when_switched_off():
    config = Config()
    config.updates.check_ytdlp = False
    app, _, update = _check(config)
    update.assert_not_called()
    assert app.set_ytdlp_status not in [cb for cb, _ in _scheduled(app)]


def test_the_time_of_the_check_is_recorded_on_the_window_thread():
    app, _, _ = _check(Config())
    assert _scheduled(app)[-1] == (app.record_update_check, (NOW,))


def test_the_default_clock_is_utc_now():
    app = MagicMock()
    config = Config()
    config.updates.check_flowsnip = False
    config.updates.check_ytdlp = False
    with patch("flowsnip.main.updater.should_check", return_value=True):
        _run_update_checks(app, config)
    when = _scheduled(app)[-1][1][0]
    assert when.tzinfo is timezone.utc


# ---------------------------------------------------------------------------
# _ytdlp_status_after
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (
            UpdateResult("up_to_date", "2026.12.06", True, ""),
            "yt-dlp 2026.12.06, up to date",
        ),
        (
            UpdateResult("updated", "2026.12.08", True, ""),
            "yt-dlp 2026.12.08, updated automatically just now",
        ),
        (
            UpdateResult("updated", "2026.12.08", False, ""),
            "yt-dlp 2026.12.06. Version 2026.12.08 is ready and will be used "
            "the next time FlowSnip starts",
        ),
        (
            UpdateResult("up_to_date", "2026.12.08", False, ""),
            "yt-dlp 2026.12.06. Version 2026.12.08 is ready and will be used "
            "the next time FlowSnip starts",
        ),
        (
            UpdateResult("failed", "2026.12.06", True, "PyPI did not answer"),
            "yt-dlp 2026.12.06. Could not update: PyPI did not answer",
        ),
    ],
)
def test_status_line_after_an_update(result, expected):
    assert _ytdlp_status_after("2026.12.06", result) == expected


# ---------------------------------------------------------------------------
# leaving: a busy download thread must not keep the process alive
# ---------------------------------------------------------------------------


class _Thread:
    """A stand-in thread that is busy for ``joins_needed`` join calls."""

    def __init__(self, daemon=False, joins_needed=0):
        self.daemon = daemon
        self._joins_needed = joins_needed
        self.join_timeouts = []

    def join(self, timeout=None):
        self.join_timeouts.append(timeout)
        self._joins_needed -= 1

    def is_alive(self):
        return self._joins_needed >= 0


def _leave_with(threads, code=0):
    with (
        patch.object(main_module.threading, "enumerate", return_value=threads),
        patch.object(main_module.os, "_exit") as hard_exit,
        patch.object(main_module.atexit, "_run_exitfuncs") as cleanup,
    ):
        returned = main_module._leave(code)
    return returned, hard_exit, cleanup


def test_leaving_with_no_busy_threads_exits_the_normal_way():
    returned, hard_exit, cleanup = _leave_with([main_module.threading.main_thread()])
    assert returned == 0
    hard_exit.assert_not_called()
    cleanup.assert_not_called()


def test_leaving_waits_briefly_for_a_download_thread_that_is_finishing():
    worker = _Thread(joins_needed=0)
    returned, hard_exit, _ = _leave_with([worker], code=1)
    assert returned == 1
    assert 0 < worker.join_timeouts[0] <= main_module.EXIT_GRACE_SECONDS
    hard_exit.assert_not_called()


def test_leaving_ends_the_process_when_a_download_thread_stays_busy():
    worker = _Thread(joins_needed=5)
    _, hard_exit, cleanup = _leave_with([worker], code=0)
    cleanup.assert_called_once_with()
    hard_exit.assert_called_once_with(0)


def test_leaving_ignores_background_threads_that_never_block_exit():
    helper = _Thread(daemon=True, joins_needed=5)
    returned, hard_exit, _ = _leave_with([helper])
    assert returned == 0
    assert helper.join_timeouts == []
    hard_exit.assert_not_called()


def test_a_failing_cleanup_step_does_not_stop_the_process_from_ending():
    with (
        patch.object(
            main_module.threading, "enumerate", return_value=[_Thread(joins_needed=5)]
        ),
        patch.object(main_module.os, "_exit") as hard_exit,
        patch.object(
            main_module.atexit, "_run_exitfuncs", side_effect=RuntimeError("boom")
        ),
    ):
        main_module._leave(0)
    hard_exit.assert_called_once_with(0)


def test_run_starts_the_app_and_then_leaves_with_its_exit_code():
    with (
        patch.object(main_module, "main", return_value=1) as start,
        patch.object(main_module, "_leave", side_effect=lambda code: code) as leave,
    ):
        assert main_module.run() == 1
    start.assert_called_once_with()
    leave.assert_called_once_with(1)
