"""
Main entry point for FlowSnip application.

This module handles command-line argument parsing, configuration loading,
and application startup.
"""

from __future__ import annotations

import atexit
import contextlib
import os
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from flowsnip import __version__, presenter, updater, ytdlp_update
from flowsnip.config import Config, create_arg_parser, get_default_config_path

if TYPE_CHECKING:
    from flowsnip.gui import FlowSnipGUI
else:
    FlowSnipGUI: Any = None

# How long a download thread gets to wind down after the window closes.
EXIT_GRACE_SECONDS = 3.0

_RELEASE_URL = "https://github.com/rajeshsub/FlowSnip/releases/tag/{tag}"


def _get_gui_class() -> Any:
    """Return the GUI class without importing tkinter until the GUI path is used."""
    if FlowSnipGUI is not None:
        return FlowSnipGUI

    try:
        from flowsnip.gui import FlowSnipGUI as gui_class
    except ModuleNotFoundError as exc:
        if exc.name in {"tkinter", "customtkinter"}:
            print(
                "FlowSnip GUI requires tkinter/customtkinter. "
                "Install the system Tk package, for example on Fedora: "
                "sudo dnf install python3-tkinter"
            )
            raise RuntimeError("GUI dependencies are not installed") from exc
        raise

    globals()["FlowSnipGUI"] = gui_class
    return gui_class


def _ytdlp_status_after(before: str, result: ytdlp_update.UpdateResult) -> str:
    """The status-bar line for the outcome of a yt-dlp update."""
    if result.status == "failed":
        return presenter.ytdlp_status(before, "failed", detail=result.detail)
    if result.version != before and not result.active_now:
        # Downloaded now or on an earlier run, and waiting for a restart.
        return presenter.ytdlp_status(
            before, "updated_next_start", new_version=result.version
        )
    if result.status == "updated":
        return presenter.ytdlp_status(before, "updated", new_version=result.version)
    return presenter.ytdlp_status(result.version, "up_to_date")


def _run_update_checks(
    app: Any,
    config: Config,
    clock: Callable[[], datetime] = lambda: datetime.now(tz=timezone.utc),
) -> None:
    """Background thread: look for a new FlowSnip, and update yt-dlp silently.

    Nothing here touches widgets or the config directly: every result is
    handed to the window's own thread with ``app.root.after``.
    """
    cfg = config.updates
    if not updater.should_check(cfg.last_checked, cfg.frequency):
        return

    if cfg.check_flowsnip:
        new_version = updater.check_flowsnip_update(__version__)
        if new_version:
            app.root.after(
                0,
                app.show_flowsnip_update,
                new_version,
                _RELEASE_URL.format(tag=new_version),
            )

    if cfg.check_ytdlp:
        before = ytdlp_update.current_version()
        app.root.after(
            0, app.set_ytdlp_status, presenter.ytdlp_status(before, "checking")
        )
        result = ytdlp_update.update()
        app.root.after(0, app.set_ytdlp_status, _ytdlp_status_after(before, result))

    app.root.after(0, app.record_update_check, clock())


def main() -> int:
    """Main entry point for the application."""
    try:
        parser = create_arg_parser()
        args = parser.parse_args()

        if getattr(args, "no_gui", False):
            print("Command-line mode is not implemented yet.")
            return 1

        config_path: Path | str = args.config or get_default_config_path()
        config, warning = Config.load_or_default(config_path)
        config.update_from_args(args)

        # Before anything imports yt_dlp, so a newer side-loaded copy wins.
        ytdlp_update.activate()

        gui_class = _get_gui_class()
        app = gui_class(config, config_path)
        if warning:
            app.root.after(0, app.log_message, warning)

        if config.updates.check_flowsnip or config.updates.check_ytdlp:
            app.root.after(
                0,
                lambda: threading.Thread(
                    target=_run_update_checks,
                    args=(app, config),
                    daemon=True,
                ).start(),
            )

        app.run()
        return 0

    except KeyboardInterrupt:
        print("\nApplication interrupted by user.")
        return 1
    except Exception as e:
        print(f"Error starting application: {e}")
        return 1


def _leave(code: int) -> int:
    """Return the exit code, ending the process if a download thread stays busy.

    Python waits for every worker thread before it exits. A download thread
    that is inside yt-dlp fetching a video's formats cannot be interrupted,
    so without this the process outlives its window until that fetch ends.
    """
    deadline = time.monotonic() + EXIT_GRACE_SECONDS
    for thread in threading.enumerate():
        if thread is threading.main_thread() or thread.daemon:
            continue
        thread.join(max(0.0, deadline - time.monotonic()))
        if thread.is_alive():
            with contextlib.suppress(Exception):
                atexit._run_exitfuncs()
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(code)
    return code


def run() -> int:
    """Run the app, then leave without waiting on a download that is stuck."""
    return _leave(main())


if __name__ == "__main__":  # pragma: no cover
    sys.exit(run())
