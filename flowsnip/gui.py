"""
The FlowSnip window, built with CustomTkinter.

Layout: an options rail on the left holding every setting, and on the right
the links box, the queue (or the activity log), and a status bar. All text
and state shown here is worked out in ``presenter``; this module places
widgets and forwards clicks to the download manager.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

from . import __version__, dialogs, presenter, theme, ytdlp_update
from .about import AboutDialog
from .config import (
    DEFAULT_LINKS_BOX_HEIGHT,
    DISCLAIMER_VERSION,
    VIDEO_QUALITY_PRESETS,
    Config,
    get_default_config_path,
)
from .download_manager import DownloadItem, DownloadManager, DownloadStatus

TAB_LOG = "Activity log"
MAX_LOG_LINES = 1000
LOG_TRIM_LINES = 100
PROGRESS_INTERVAL = 0.1
NOTICE_MS = 6000
AUTO_REMOVE_MS = 1500
MAX_PARALLEL = 10
GRIP_CURSOR = "sb_v_double_arrow"
# Two lines of text per key press.
LINKS_HEIGHT_STEP = 40

_ROW_EVENTS = frozenset(
    {
        "download_started",
        "download_progress",
        "download_completed",
        "download_failed",
        "download_retried",
        "download_retrying",
        "download_titled",
    }
)
_QUEUE_EVENTS = frozenset(
    {"downloads_paused", "downloads_resumed", "downloads_stopped"}
)


def _resource_path(relative: str) -> Path:
    """Return absolute path to a bundled asset (works in dev and PyInstaller)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent.parent))
    return base / relative


def _window_title(suffix: str) -> str:
    """Window title with the app version, e.g. "FlowSnip v0.1.5 - 2 downloading"."""
    name = "FlowSnip" if __version__ == "unknown" else f"FlowSnip v{__version__}"
    return f"{name} - {suffix}"


def _last_checked_text(last: datetime | None) -> str:
    """When updates were last checked, in the person's own time zone."""
    if last is None:
        return "Not checked yet"
    if last.tzinfo is not None:
        last = last.astimezone()
    return f"Last checked {last.strftime('%d %b %Y, %H:%M')}"


def _table_cells(row: Any, fill: theme.Colour) -> tuple[list[Any], Any]:
    """Lay a table row out as one cell per column, with grid lines between.

    The row frame is the colour of the lines: each cell leaves a one-pixel
    gap at its left, and the last at its right too. A rule closes the bottom.
    """
    cells: list[Any] = []
    last = len(presenter.QUEUE_COLUMNS) - 1
    for column, (_heading, width) in enumerate(presenter.QUEUE_COLUMNS):
        row.grid_columnconfigure(column, minsize=width, weight=0 if width else 1)
        cell = ctk.CTkFrame(row, fg_color=fill, corner_radius=0)
        cell.grid(
            row=0, column=column, sticky="nsew", padx=(1, 1 if column == last else 0)
        )
        cells.append(cell)
    rule = ctk.CTkFrame(row, height=1, fg_color=theme.BORDER, corner_radius=0)
    rule.grid(row=1, column=0, columnspan=last + 1, sticky="ew")
    return cells, rule


class QueueHeader(ctk.CTkFrame):
    """The heading row of the queue table."""

    def __init__(self, parent: Any):
        super().__init__(parent, fg_color=theme.BORDER, corner_radius=0)
        self.labels: list[Any] = []
        cells, self.rule = _table_cells(self, theme.BAR)
        for cell, (heading, _width) in zip(cells, presenter.QUEUE_COLUMNS, strict=True):
            label = theme.label(cell, heading, font=theme.font(12, bold=True), width=0)
            label.pack(side="left", padx=8, pady=(4, 3))
            self.labels.append(label)


class QueueRow(ctk.CTkFrame):
    """One download in the queue table: a cell for each column."""

    def __init__(
        self,
        parent: Any,
        item: DownloadItem,
        on_action: Callable[[str, DownloadItem], None],
    ):
        super().__init__(parent, fg_color=theme.BORDER, corner_radius=0)
        self.item = item
        self._on_action = on_action
        self._actions: tuple[str, ...] | None = None
        self._title_chars = 70
        self._detail_chars = 70
        self.view: presenter.RowView | None = None
        self.action_buttons: dict[str, Any] = {}

        self.cells, self.rule = _table_cells(self, theme.GROUND)
        number, title, status, progress, size, speed, actions = self.cells
        self.number_label = theme.label(number, "", muted=True, width=0)
        self.number_label.pack(side="left", padx=8)

        self.title_label = theme.label(
            title, "", font=theme.font(13, bold=True), justify="left", width=0
        )
        self.title_label.pack(anchor="w", padx=8, pady=(6, 0))
        self.detail_label = theme.label(title, "", muted=True, justify="left", width=0)
        self._title_spacer = ctk.CTkFrame(title, fg_color="transparent", height=6)
        self._title_spacer.pack(side="bottom")

        self.status_label = theme.label(
            status, "", font=theme.font(12, bold=True), width=0
        )
        self.status_label.pack(side="left", padx=8)

        self.progress_bar = ctk.CTkProgressBar(
            progress,
            width=70,
            height=6,
            corner_radius=3,
            fg_color=theme.TRACK,
            progress_color=theme.ACCENT,
        )
        self.percent_label = theme.label(progress, "", muted=True, width=34, anchor="e")
        self.percent_label.pack(side="right", padx=(0, 8))

        self.size_label = theme.label(size, "", muted=True, width=0)
        self.size_label.pack(side="left", padx=8)
        self.speed_label = theme.label(speed, "", muted=True, width=0)
        self.speed_label.pack(side="left", padx=8)

        self.actions_frame = ctk.CTkFrame(actions, fg_color="transparent")
        self.actions_frame.pack(expand=True, pady=7)

    def set_number(self, number: int) -> None:
        """Show the row's place in the queue."""
        self.number_label.configure(text=str(number))

    def set_text_width(
        self, title_chars: int, detail_chars: int, wrap_width: int
    ) -> None:
        """Set how much title and detail fit and where they wrap, then redraw."""
        self._title_chars = title_chars
        self._detail_chars = detail_chars
        self.title_label.configure(wraplength=wrap_width)
        self.detail_label.configure(wraplength=wrap_width)
        if self.view is not None:
            self._show_text(self.view)

    def _show_text(self, view: presenter.RowView) -> None:
        self.title_label.configure(text=presenter.fit(view.title, self._title_chars))
        self.detail_label.configure(text=presenter.fit(view.detail, self._detail_chars))
        if view.detail:
            self.detail_label.pack(anchor="w", padx=8)
        else:
            self.detail_label.pack_forget()

    def show(self, view: presenter.RowView) -> None:
        """Draw the row from its view."""
        self.view = view
        tone = theme.TONES[view.tone]
        self._show_text(view)
        self.status_label.configure(text=view.status, text_color=tone)
        self.percent_label.configure(text=view.percent)
        self.size_label.configure(text=presenter.fit(view.size, 20))
        self.speed_label.configure(text=presenter.fit(view.speed, 10))
        self.progress_bar.set(view.progress)
        self.progress_bar.configure(progress_color=tone)
        if view.progress > 0:
            self.progress_bar.pack(side="left", padx=(8, 0))
        else:
            self.progress_bar.pack_forget()
        if view.actions != self._actions:
            self._actions = view.actions
            self._build_actions(view.actions)

    def _press(self, action: str) -> None:
        self._on_action(action, self.item)

    def _build_actions(self, actions: tuple[str, ...]) -> None:
        for old in self.action_buttons.values():
            old.destroy()
        self.action_buttons = {}
        for action in actions:
            button = theme.button(
                self.actions_frame,
                presenter.ACTION_LABELS[action],
                partial(self._press, action),
                height=26,
                width=58,
                font=theme.font(12),
            )
            button.pack(side="left", padx=2)
            self.action_buttons[action] = button


class OptionsRail(ctk.CTkScrollableFrame):
    """Every option, always in view: format, folder, sign-in, queue, updates."""

    def __init__(
        self,
        parent: Any,
        config: Config,
        on_change: Callable[[], None],
        on_hide: Callable[[], None],
        notify: Callable[[str], None],
    ):
        super().__init__(
            parent,
            width=theme.RAIL_WIDTH - 2 * theme.PAD,
            fg_color=theme.RAIL,
            corner_radius=0,
        )
        self.config_obj = config
        self._on_change = on_change
        self._notify = notify
        self._about_dialog: Any = None
        self._row = 0
        self.grid_columnconfigure(0, weight=1)

        header = self._line()
        theme.heading(header, "Options").pack(side="left")
        self.hide_button = theme.button(header, "Hide", on_hide, height=28, width=60)
        self.hide_button.pack(side="right")

        self._build_format()
        self._build_save_to()
        self._build_sign_in()
        self._build_queue()
        self._build_updates()
        self._build_appearance()
        self._build_footer()
        self.refresh()

    # -- layout helpers ----------------------------------------------------

    def _place(self, widget: Any, pady: tuple[int, int] = (3, 3)) -> Any:
        widget.grid(row=self._row, column=0, sticky="ew", padx=theme.PAD, pady=pady)
        self._row += 1
        return widget

    def _line(self) -> Any:
        return self._place(ctk.CTkFrame(self, fg_color="transparent"))

    def _group(self, title: str) -> None:
        self._place(theme.divider(self), pady=(8, 6))
        self._place(theme.group_heading(self, title), pady=(0, 2))

    def _labelled_menu(
        self, text: str, values: list[str], command: Callable[[str], Any]
    ) -> Any:
        line = self._line()
        theme.label(line, text).pack(side="left")
        menu = theme.option_menu(line, values, command, width=140)
        menu.pack(side="right")
        return menu

    # -- groups ------------------------------------------------------------

    def _build_format(self) -> None:
        self._group("Format")
        self.format_buttons = self._place(
            theme.segmented(
                self,
                [presenter.FORMAT_VIDEO, presenter.FORMAT_AUDIO],
                self.set_format,
            )
        )
        self.quality_menu = self._labelled_menu("Quality", [], self.set_quality)
        self.subtitles_var = ctk.BooleanVar(value=False)
        self._place(
            theme.checkbox(
                self,
                "Download subtitles when available",
                self.subtitles_var,
                self.set_subtitles,
            )
        )

    def _build_save_to(self) -> None:
        self._group("Save to")
        line = self._line()
        self.folder_label = theme.label(line, "")
        self.folder_label.pack(side="left", fill="x", expand=True)
        theme.button(line, "Change", self.choose_folder, width=70).pack(side="right")

    def _build_sign_in(self) -> None:
        self._group("Sign-in")
        self.browser_menu = self._labelled_menu(
            "Browser cookies", list(presenter.BROWSER_CHOICES), self.set_browser
        )
        self._place(
            theme.label(
                self,
                "Sign in to yt in that browser first. Close the browser "
                "before downloading.",
                muted=True,
                justify="left",
                wraplength=theme.RAIL_TEXT_WIDTH,
            )
        )
        line = self._line()
        self.cookie_file_label = theme.label(line, "")
        self.cookie_file_label.pack(side="left", fill="x", expand=True)
        self.cookie_clear_button = theme.button(
            line, "Clear", self.clear_cookie_file, width=56
        )
        self.cookie_clear_button.pack(side="right", padx=(4, 0))
        theme.button(line, "Choose", self.choose_cookie_file, width=64).pack(
            side="right"
        )

    def _build_queue(self) -> None:
        self._group("Queue")
        self.auto_start_var = ctk.BooleanVar(value=False)
        self._place(
            theme.checkbox(
                self,
                "Start as soon as links are added",
                self.auto_start_var,
                self.set_auto_start,
            )
        )
        self.auto_remove_var = ctk.BooleanVar(value=False)
        self._place(
            theme.checkbox(
                self,
                "Remove finished downloads",
                self.auto_remove_var,
                self.set_auto_remove,
            )
        )
        line = self._line()
        theme.label(line, "At the same time").pack(side="left")
        theme.button(line, "+", lambda: self.step_parallel(1), width=32).pack(
            side="right"
        )
        self.parallel_label = theme.label(line, "", width=32, anchor="center")
        self.parallel_label.pack(side="right")
        theme.button(line, "-", lambda: self.step_parallel(-1), width=32).pack(
            side="right"
        )

    def _build_updates(self) -> None:
        self._group("Updates")
        self.ytdlp_var = ctk.BooleanVar(value=False)
        self._place(
            theme.checkbox(
                self,
                "Keep yt-dlp up to date automatically",
                self.ytdlp_var,
                self.set_update_ytdlp,
            )
        )
        self.flowsnip_var = ctk.BooleanVar(value=False)
        self._place(
            theme.checkbox(
                self,
                "Tell me about new FlowSnip versions",
                self.flowsnip_var,
                self.set_check_flowsnip,
            )
        )
        self.frequency_menu = self._labelled_menu(
            "Check", list(presenter.FREQUENCY_CHOICES), self.set_frequency
        )
        self.last_checked_label = self._place(theme.label(self, "", muted=True))

    def _build_appearance(self) -> None:
        self._group("Appearance")
        self.theme_menu = self._labelled_menu(
            "Theme", list(presenter.THEME_CHOICES), self.set_theme
        )

    def _build_footer(self) -> None:
        self._place(theme.divider(self), pady=(8, 6))
        line = self._line()
        theme.button(line, "Export settings", self.export_settings).pack(
            side="left", padx=(0, 4)
        )
        theme.button(line, "Import settings", self.import_settings).pack(side="left")
        self._place(theme.button(self, "About", self.show_about), pady=(3, 12))

    # -- showing the config ------------------------------------------------

    def refresh(self) -> None:
        """Set every control from the config (at start and after an import)."""
        config = self.config_obj
        download = config.download
        self.format_buttons.set(
            presenter.FORMAT_AUDIO if download.audio_only else presenter.FORMAT_VIDEO
        )
        self._refresh_quality()
        self.subtitles_var.set(config.ytdl.embed_subs)
        self.folder_label.configure(
            text=presenter.fit(presenter.short_path(download.download_directory), 26)
        )
        self.browser_menu.set(
            presenter.key_for(
                presenter.BROWSER_CHOICES,
                download.cookies_from_browser,
                presenter.NOT_SET,
            )
        )
        self._refresh_cookie_file()
        self.auto_start_var.set(config.ui.auto_start_downloads)
        self.auto_remove_var.set(config.ui.auto_remove_completed)
        self.parallel_label.configure(text=str(download.max_parallel_downloads))
        self.ytdlp_var.set(config.updates.check_ytdlp)
        self.flowsnip_var.set(config.updates.check_flowsnip)
        self.frequency_menu.set(
            presenter.key_for(
                presenter.FREQUENCY_CHOICES, config.updates.frequency, "Daily"
            )
        )
        self.refresh_last_checked()
        self.theme_menu.set(
            presenter.key_for(presenter.THEME_CHOICES, config.ui.theme, "Follow system")
        )

    def _refresh_quality(self) -> None:
        download = self.config_obj.download
        self.quality_menu.configure(
            values=presenter.quality_choices(
                download.audio_only, download.video_quality
            )
        )
        self.quality_menu.set(presenter.quality_label(self.config_obj))

    def _refresh_cookie_file(self) -> None:
        cookie_file = self.config_obj.download.cookies_file
        name = Path(cookie_file).name if cookie_file else "none"
        self.cookie_file_label.configure(text=presenter.fit(f"Cookie file: {name}", 22))
        self.cookie_clear_button.configure(
            state="normal" if cookie_file else "disabled"
        )

    def refresh_last_checked(self) -> None:
        self.last_checked_label.configure(
            text=_last_checked_text(self.config_obj.updates.last_checked)
        )

    # -- changing the config -----------------------------------------------

    def set_format(self, value: str) -> None:
        self.config_obj.download.audio_only = value == presenter.FORMAT_AUDIO
        self._refresh_quality()
        self._on_change()

    def set_quality(self, value: str) -> None:
        download = self.config_obj.download
        if download.audio_only:
            download.audio_quality = presenter.AUDIO_QUALITY_CHOICES[value]
        elif value in VIDEO_QUALITY_PRESETS:
            download.video_quality = VIDEO_QUALITY_PRESETS[value]
        self._on_change()

    def set_subtitles(self) -> None:
        self.config_obj.ytdl.embed_subs = self.subtitles_var.get()
        self._on_change()

    def choose_folder(self) -> None:
        directory = filedialog.askdirectory(
            title="Choose where downloads are saved",
            initialdir=str(self.config_obj.download.download_directory),
        )
        if not directory:
            return
        try:
            Path(directory).mkdir(parents=True, exist_ok=True)
        except OSError as error:
            messagebox.showerror(
                "Folder not changed",
                f"FlowSnip cannot use {directory}: {error.strerror or error}.\n\n"
                "Downloads are still saved to the previous folder.",
            )
            return
        self.config_obj.download.download_directory = Path(directory)
        self.refresh()
        self._on_change()

    def set_browser(self, value: str) -> None:
        self.config_obj.download.cookies_from_browser = presenter.BROWSER_CHOICES[value]
        self._on_change()

    def choose_cookie_file(self) -> None:
        file_path = filedialog.askopenfilename(
            title="Choose a cookie file",
            filetypes=[("Cookie files", "*.txt"), ("All files", "*.*")],
        )
        if file_path:
            self.config_obj.download.cookies_file = file_path
            self._refresh_cookie_file()
            self._on_change()

    def clear_cookie_file(self) -> None:
        self.config_obj.download.cookies_file = None
        self._refresh_cookie_file()
        self._on_change()

    def set_auto_start(self) -> None:
        self.config_obj.ui.auto_start_downloads = self.auto_start_var.get()
        self._on_change()

    def set_auto_remove(self) -> None:
        self.config_obj.ui.auto_remove_completed = self.auto_remove_var.get()
        self._on_change()

    def step_parallel(self, step: int) -> None:
        download = self.config_obj.download
        value = min(max(download.max_parallel_downloads + step, 1), MAX_PARALLEL)
        download.max_parallel_downloads = value
        self.parallel_label.configure(text=str(value))
        self._on_change()

    def set_update_ytdlp(self) -> None:
        self.config_obj.updates.check_ytdlp = self.ytdlp_var.get()
        self._on_change()

    def set_check_flowsnip(self) -> None:
        self.config_obj.updates.check_flowsnip = self.flowsnip_var.get()
        self._on_change()

    def set_frequency(self, value: str) -> None:
        self.config_obj.updates.frequency = presenter.FREQUENCY_CHOICES[value]
        self._on_change()

    def set_theme(self, value: str) -> None:
        self.config_obj.ui.theme = presenter.THEME_CHOICES[value]
        theme.apply(self.config_obj.ui.theme)
        self._on_change()

    # -- settings file and about -------------------------------------------

    def export_settings(self) -> None:
        file_path = filedialog.asksaveasfilename(
            title="Export settings",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not file_path:
            return
        try:
            self.config_obj.save_to_file(file_path)
        except OSError as error:
            messagebox.showerror(
                "Settings not exported",
                f"Could not write {file_path}: {error.strerror or error}.\n\n"
                "Your settings are unchanged. Choose another folder and try again.",
            )
            return
        self._notify(f"Settings exported to {file_path}")

    def import_settings(self) -> None:
        file_path = filedialog.askopenfilename(
            title="Import settings",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not file_path:
            return
        try:
            imported = Config.load_for_import(file_path)
        except (OSError, ValueError, RecursionError) as error:
            reason = str(error).splitlines()[0] if str(error) else "unknown reason"
            messagebox.showerror(
                "Settings not imported",
                f"{Path(file_path).name} is not a FlowSnip settings file "
                f"({reason}).\n\nYour settings are unchanged.",
            )
            return
        self.config_obj.apply_settings_from(imported)
        theme.apply(self.config_obj.ui.theme)
        self.refresh()
        self._on_change()
        self._notify(
            f"Settings imported from {file_path}. "
            "Your download folder and sign-in are unchanged."
        )

    def show_about(self) -> None:
        """Open the About dialog on top of the main window."""
        existing = self._about_dialog
        if existing is not None and existing.winfo_exists():
            existing.lift()
            return
        self._about_dialog = AboutDialog(self.winfo_toplevel())


class FlowSnipGUI:
    """The main window and the glue between it and the download manager."""

    def __init__(
        self,
        config: Config,
        config_path: Path | str | None = None,
        clock: Callable[[], datetime] = datetime.now,
    ):
        self.config = config
        self.config_path = Path(config_path or get_default_config_path())
        self._clock = clock
        self.download_manager = DownloadManager(config, self.progress_callback)
        self.items: dict[str, DownloadItem] = {}
        self.rows: dict[str, QueueRow] = {}
        self._last_ui_update: dict[str, float] = {}
        self._log_line_count = 0
        self._tab = ""
        self._narrow = False
        self._rail_visible = True
        self._window_width = config.ui.window_width
        self._window_height = config.ui.window_height
        self._main_width = config.ui.window_width - theme.RAIL_WIDTH
        self._grip_start: tuple[float, int] | None = None
        self._notice_job: Any = None
        self._save_failed = False

        self._build_window()
        self._build_rail()
        self._build_main()
        self._build_status_bar()
        self.show_tab(self._queue_tab())
        self.refresh_controls()
        # Bound last: a resize can arrive while the window is still being built.
        self.root.bind("<Configure>", self._on_configure)
        self._apply_width(config.ui.window_width)

        self.root.after(150, self.check_terms)
        if self.config.ui.auto_start_downloads:
            self.download_manager.start_downloads()

    # -- building ----------------------------------------------------------

    def _build_window(self) -> None:
        theme.apply(self.config.ui.theme)
        self.root = ctk.CTk()
        self.root.configure(fg_color=theme.GROUND)
        self.root.title(_window_title("Media Downloader"))
        self.root.geometry(
            f"{self.config.ui.window_width}x{self.config.ui.window_height}"
        )
        self.root.minsize(theme.MIN_WIDTH, theme.MIN_HEIGHT)
        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(0, weight=1)
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self._set_window_icon()

    def _set_window_icon(self) -> None:
        """Set the application window icon; the app works without one."""
        try:
            if platform.system() == "Windows":
                ico = _resource_path("assets/icon.ico")
                if ico.exists():
                    self.root.wm_iconbitmap(str(ico))
            else:
                from PIL import Image, ImageTk

                png = _resource_path("assets/icon.png")
                if png.exists():
                    img = ImageTk.PhotoImage(Image.open(png).resize((64, 64)))
                    self.root.iconphoto(True, img)
                    self._icon_ref = img  # keeps the image alive
        except Exception:
            pass

    def _build_rail(self) -> None:
        self.rail = OptionsRail(
            self.root,
            self.config,
            on_change=self.options_changed,
            on_hide=lambda: self.set_rail_visible(False),
            notify=self.notify,
        )
        self.rail.grid(row=0, column=0, sticky="ns")

    def _build_main(self) -> None:
        main = ctk.CTkFrame(self.root, fg_color=theme.GROUND, corner_radius=0)
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(4, weight=1)
        self.main = main

        add = ctk.CTkFrame(main, fg_color="transparent")
        add.grid(row=0, column=0, sticky="ew", padx=theme.PAD, pady=(12, 6))
        add.grid_columnconfigure(0, weight=1)
        theme.label(add, "Links to download, one per line", muted=True).grid(
            row=0, column=0, sticky="w"
        )
        self.links_box = theme.textbox(
            add,
            height=presenter.links_box_height(
                self.config.ui.links_box_height, self.config.ui.window_height
            ),
            wrap="none",
        )
        self.links_box.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.links_box.bind("<Alt-Down>", partial(self._step_links_height, 1))
        self.links_box.bind("<Alt-Up>", partial(self._step_links_height, -1))
        self.links_box.bind("<KeyRelease>", lambda _event: self.links_edited())
        self.links_box.bind("<FocusOut>", lambda _event: self.links_left())
        self.links_box.bind("<Control-Return>", self._download_from_key)
        # Runs before Tk's own paste, so the box is checked once that is done.
        self.links_box.bind("<<Paste>>", self._links_pasted)
        self.links_box.bind("<<PasteSelection>>", self._links_pasted)
        self.download_button = theme.button(
            add,
            "Download",
            self.download,
            kind=theme.KIND_PRIMARY,
            height=44,
            width=170,
        )
        self.download_button.grid(
            row=1, column=1, sticky="n", padx=(10, 0), pady=(4, 0)
        )
        self.problem_label = theme.label(
            add, "", text_color=theme.BAD, font=theme.font(12), justify="left"
        )
        self.problem_label.grid(row=2, column=0, columnspan=2, sticky="w")
        self._build_links_grip(add)

        self.summary_bar = ctk.CTkFrame(
            main,
            fg_color=theme.RAIL,
            border_width=1,
            border_color=theme.DIVIDER,
            corner_radius=theme.RADIUS,
        )
        self.summary_bar.grid_columnconfigure(0, weight=1)
        self.summary_label = theme.label(self.summary_bar, "")
        self.summary_label.grid(row=0, column=0, sticky="ew", padx=12, pady=6)
        theme.button(
            self.summary_bar,
            "Options",
            lambda: self.set_rail_visible(True),
            height=28,
            width=80,
        ).grid(row=0, column=1, padx=6, pady=6)

        bar = ctk.CTkFrame(main, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="ew", padx=theme.PAD, pady=(6, 6))
        self.tabs = theme.segmented(bar, [self._queue_tab(), TAB_LOG], self.show_tab)
        self.tabs.pack(side="left", padx=(0, 12))
        self.stop_button = theme.button(
            bar, "Stop all", self.stop_all, kind=theme.KIND_DANGER
        )
        self.stop_button.pack(side="right", padx=(16, 0))
        theme.button(bar, "Open folder", self.open_folder).pack(side="right")
        self.queue_button = theme.button(bar, "Start queue", self.toggle_queue)
        self.queue_button.pack(side="right", padx=(0, 8))
        theme.divider(main).grid(row=3, column=0, sticky="ew")

        self.queue_frame = ctk.CTkScrollableFrame(
            main, fg_color=theme.GROUND, corner_radius=0
        )
        self.queue_frame.grid_columnconfigure(0, weight=1)
        self.queue_header = QueueHeader(self.queue_frame)
        self.queue_header.grid(row=0, column=0, sticky="ew")
        self.empty_label = theme.label(
            self.queue_frame,
            "Nothing in the queue yet\n\nPaste one or more links in the box above "
            "and press Download.\nLinks from yt, Vimeo, Twitch, Instagram and "
            "many other sites work.",
            muted=True,
            anchor="center",
            justify="center",
            font=theme.font(13),
        )

        self.log_frame = ctk.CTkFrame(main, fg_color=theme.GROUND, corner_radius=0)
        self.log_frame.grid_columnconfigure(0, weight=1)
        self.log_frame.grid_rowconfigure(1, weight=1)
        log_bar = ctk.CTkFrame(self.log_frame, fg_color="transparent")
        log_bar.grid(row=0, column=0, sticky="e", padx=theme.PAD, pady=(8, 6))
        self.copy_log_button = theme.button(
            log_bar, "Copy all", self.copy_log, height=28
        )
        self.copy_log_button.pack(side="left", padx=(0, 6))
        theme.button(log_bar, "Clear", self.clear_log, height=28).pack(side="left")
        self.log_box = theme.textbox(
            self.log_frame, wrap="none", font=theme.mono_font()
        )
        self.log_box.grid(
            row=1, column=0, sticky="nsew", padx=theme.PAD, pady=(0, theme.PAD)
        )
        self.log_box.configure(state="disabled")

    def _build_links_grip(self, parent: Any) -> None:
        """The handle under the links box that drags it taller or shorter."""
        grip = ctk.CTkFrame(parent, fg_color="transparent", cursor=GRIP_CURSOR)
        grip.grid(row=3, column=0, columnspan=2, sticky="ew")
        grip.grid_columnconfigure((0, 3), weight=1)
        left = theme.divider(grip)
        left.grid(row=0, column=0, sticky="ew")
        pill = ctk.CTkFrame(
            grip, fg_color=theme.FIELD_BORDER, width=44, height=5, corner_radius=3
        )
        pill.grid(row=0, column=1, padx=10, pady=5)
        self.links_grip_label = theme.label(
            grip, "Drag to resize, or press Alt+Up / Alt+Down in the box", muted=True
        )
        self.links_grip_label.grid(row=0, column=2, padx=(0, 10))
        right = theme.divider(grip)
        right.grid(row=0, column=3, sticky="ew")
        for widget in (grip, left, pill, self.links_grip_label, right):
            widget.bind("<ButtonPress-1>", self._grip_pressed)
            widget.bind("<B1-Motion>", self._grip_dragged)
            widget.bind("<ButtonRelease-1>", self._grip_released)
            widget.bind("<Double-Button-1>", self._grip_reset)
        self.links_grip = grip

    def _build_status_bar(self) -> None:
        bar = ctk.CTkFrame(self.root, fg_color=theme.BAR, corner_radius=0, height=28)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        bar.grid_columnconfigure(0, weight=1)
        self.counts_label = theme.label(bar, "", muted=True)
        self.counts_label.grid(row=0, column=0, sticky="w", padx=theme.PAD, pady=3)
        self.ytdlp_label = theme.label(
            bar,
            presenter.ytdlp_status(
                ytdlp_update.current_version(),
                "idle" if self.config.updates.check_ytdlp else "off",
            ),
            muted=True,
        )
        self.ytdlp_label.grid(row=0, column=1, sticky="e", padx=(0, theme.PAD))
        self.flowsnip_button = theme.button(bar, "", lambda: None, kind=theme.KIND_LINK)

    # -- options rail ------------------------------------------------------

    def options_changed(self) -> None:
        """An option was changed: keep it, and redraw what depends on it."""
        self.save_config()
        self.summary_label.configure(text=presenter.options_summary(self.config))
        self.ytdlp_label.configure(text=self._idle_ytdlp_text())

    def _idle_ytdlp_text(self) -> str:
        return presenter.ytdlp_status(
            ytdlp_update.current_version(),
            "idle" if self.config.updates.check_ytdlp else "off",
        )

    def set_rail_visible(self, visible: bool) -> None:
        """Show the options rail, or fold it into the one-line summary."""
        self._rail_visible = visible
        if visible:
            self.summary_bar.grid_remove()
            self.rail.grid(row=0, column=0, sticky="ns")
        else:
            self.rail.grid_remove()
            self.summary_label.configure(text=presenter.options_summary(self.config))
            self.summary_bar.grid(
                row=1, column=0, sticky="ew", padx=theme.PAD, pady=(0, 6)
            )
        self._fit_rows()

    def _on_configure(self, event: Any) -> None:
        """Fold the rail away when the window gets narrow, and refit the rows."""
        if event.widget is not self.root:
            return
        # Tk reports real pixels; the layout is measured in unscaled units.
        scaling = self._scaling()
        self._window_height = int(event.height / scaling)
        self._show_links_height()
        self._apply_width(int(event.width / scaling))

    def _scaling(self) -> float:
        return float(getattr(self.root, "_get_window_scaling", lambda: 1.0)())

    def _apply_width(self, width: int) -> None:
        narrow = width < theme.RAIL_AUTO_HIDE_WIDTH
        self._window_width = width
        if narrow != self._narrow:
            self._narrow = narrow
            self.set_rail_visible(not narrow)
        else:
            self._fit_rows()

    def _fit_rows(self) -> None:
        main_width = self._window_width - (
            theme.RAIL_WIDTH if self._rail_visible else 0
        )
        if main_width == self._main_width:
            return
        self._main_width = main_width
        for row in self.rows.values():
            self._fit_row(row)

    def _fit_row(self, row: QueueRow) -> None:
        row.set_text_width(
            *presenter.row_text_widths(self._main_width),
            presenter.title_column_width(self._main_width),
        )

    # -- links box height --------------------------------------------------

    def _show_links_height(self) -> None:
        """Show the chosen height, or as much of it as the window has room for."""
        self.links_box.configure(
            height=presenter.links_box_height(
                self.config.ui.links_box_height, self._window_height
            )
        )

    def _set_links_height(self, wanted: int) -> None:
        self.config.ui.links_box_height = presenter.links_box_height(
            wanted, self._window_height
        )
        self._show_links_height()

    def _grip_pressed(self, event: Any) -> None:
        self._grip_start = (event.y_root, int(self.links_box.cget("height")))

    def _grip_dragged(self, event: Any) -> None:
        if self._grip_start is None:
            return
        start_y, start_height = self._grip_start
        moved = (event.y_root - start_y) / self._scaling()
        self._set_links_height(start_height + int(moved))

    def _grip_released(self, _event: Any) -> None:
        self._grip_start = None
        self.save_config()

    def _grip_reset(self, _event: Any) -> None:
        self._set_links_height(DEFAULT_LINKS_BOX_HEIGHT)
        self.save_config()

    def _step_links_height(self, direction: int, _event: Any) -> str:
        current = int(self.links_box.cget("height"))
        self._set_links_height(current + direction * LINKS_HEIGHT_STEP)
        self.save_config()
        return "break"

    # -- links box ---------------------------------------------------------

    def _links_text(self) -> str:
        return str(self.links_box.get("1.0", "end"))

    def _show_problem(self, text: str) -> None:
        self.problem_label.configure(text=text)
        self.links_box.configure(border_color=theme.BAD if text else theme.FIELD_BORDER)

    def _refresh_download_button(self) -> presenter.LinkCheck:
        check = presenter.check_links(self._links_text())
        self.download_button.configure(
            text=presenter.download_button_label(len(check.links))
        )
        return check

    def links_edited(self) -> None:
        """While typing: keep the button count current; clear a fixed problem."""
        check = self._refresh_download_button()
        if not check.problems:
            self._show_problem("")

    def links_left(self) -> None:
        """On leaving the box: say which lines are not links."""
        check = self._refresh_download_button()
        self._show_problem(check.problem_text)

    def _box_text(self) -> str:
        """The box's text without the line break Tk always keeps at the end."""
        return str(self.links_box.get("1.0", "end-1c"))

    def _links_pasted(self, _event: Any) -> None:
        """A paste is about to land in the box: look at it once it has."""
        self.root.after(0, self._after_paste, self._box_text())

    def _after_paste(self, before: str) -> None:
        """After a paste: a valid link moves the cursor on; a bad line is named."""
        text = self._box_text()
        if text == before:
            return  # nothing was pasted (empty clipboard, no selection)
        line, column = (int(part) for part in self.links_box.index("insert").split("."))
        step = presenter.after_paste(text, line, column)
        if step == presenter.PASTE_NEW_LINE:
            self.links_box.insert("insert", "\n")
        elif step == presenter.PASTE_NEXT_LINE:
            self.links_box.mark_set("insert", f"{line + 1}.0")
        self.links_box.see("insert")
        check = self._refresh_download_button()
        self._show_problem(check.problem_text)

    def _download_from_key(self, _event: Any) -> str:
        self.download()
        return "break"

    def download(self) -> None:
        """Queue every valid link in the box; leave the lines that are not links.

        Adding only puts the links in the queue (titles are looked up in the
        background), so the box is ready for the next batch straight away.
        """
        check = presenter.check_links(self._links_text())
        if not check.links:
            self._show_problem(check.problem_text or "Paste at least one link first.")
            return
        self.links_box.delete("1.0", "end")
        leftover = "\n".join(text for _, text in check.problems)
        if leftover:
            self.links_box.insert("1.0", leftover)
        self._show_problem(check.problem_text)
        self._refresh_download_button()
        if self.config.ui.auto_start_downloads:
            self.download_manager.start_downloads()
        self.download_manager.add_multiple_downloads(list(check.links))
        self.refresh_controls()

    # -- queue controls ----------------------------------------------------

    def toggle_queue(self) -> None:
        """Start the queue, or pause or resume it."""
        manager = self.download_manager
        if not manager.is_running:
            manager.start_downloads()
        elif manager.is_paused:
            manager.resume_downloads()
        else:
            manager.pause_downloads()
        self.refresh_rows()
        self.refresh_controls()

    def stop_all(self) -> None:
        """Cancel what is downloading, after saying what that means."""
        running = presenter.count_items(self.items.values()).downloading
        if running:
            noun = "download" if running == 1 else "downloads"
            agreed = dialogs.ask(
                self.root,
                f"Stop {running} {noun}?",
                f"The {noun} in progress will be cancelled and removed from the "
                "queue. Downloads that are waiting stay in the queue.",
                f"Stop {running} {noun}",
                "Keep downloading",
                danger=True,
            )
            if not agreed:
                return
        self.stop_button.configure(state="disabled", text="Stopping...")
        threading.Thread(target=self._stop_all, daemon=True).start()

    def _stop_all(self) -> None:
        try:
            self.download_manager.stop_downloads()
        finally:
            self.root.after(0, self._stopped)

    def _stopped(self) -> None:
        self.stop_button.configure(text="Stop all")
        self.refresh_rows()
        self.refresh_controls()

    def open_folder(self) -> None:
        """Open the download folder in the system file manager."""
        folder = str(self.config.download.download_directory)
        # By full path, because Windows looks in the current folder first.
        explorer = os.path.join(os.environ.get("SystemRoot", ""), "explorer.exe")
        opener = {"Windows": explorer, "Darwin": "open"}.get(
            platform.system(), "xdg-open"
        )
        try:
            subprocess.Popen([opener, folder])
        except OSError as error:
            messagebox.showerror(
                "Folder not opened",
                f"Could not open {folder}: {error.strerror or error}.\n\n"
                "Your downloads are still saved there.",
            )

    def row_action(self, action: str, item: DownloadItem) -> None:
        """A button on a queue row was pressed."""
        manager = self.download_manager
        if action == presenter.ACTION_CANCEL:
            manager.cancel_download(item.id)
        elif action == presenter.ACTION_RETRY:
            manager.retry_download(item.id)
        else:
            queue = "failed" if item.status == DownloadStatus.FAILED else "completed"
            manager.remove_download(item.id, queue)

    # -- tabs --------------------------------------------------------------

    def _queue_tab(self) -> str:
        return f"Queue {len(self.items)}"

    def show_tab(self, name: str) -> None:
        """Show the queue or the activity log."""
        self._tab = TAB_LOG if name == TAB_LOG else "queue"
        if self._tab == TAB_LOG:
            self.queue_frame.grid_remove()
            self.log_frame.grid(row=4, column=0, sticky="nsew")
            self.tabs.set(TAB_LOG)
        else:
            self.log_frame.grid_remove()
            self.queue_frame.grid(
                row=4, column=0, sticky="nsew", padx=(theme.PAD, 6), pady=8
            )
            self.tabs.set(self._queue_tab())

    def _refresh_tabs(self) -> None:
        queue_tab = self._queue_tab()
        self.tabs.configure(values=[queue_tab, TAB_LOG])
        self.tabs.set(TAB_LOG if self._tab == TAB_LOG else queue_tab)

    # -- activity log ------------------------------------------------------

    def log_message(self, message: str) -> None:
        """Add a time-stamped line to the activity log."""
        line = f"{self._clock().strftime('%H:%M:%S')}  {message}\n"
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line)
        self._log_line_count += 1
        if self._log_line_count > MAX_LOG_LINES:
            self.log_box.delete("1.0", f"{LOG_TRIM_LINES + 1}.0")
            self._log_line_count -= LOG_TRIM_LINES
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def copy_log(self) -> None:
        """Copy the whole log to the clipboard and say so on the button."""
        self.root.clipboard_clear()
        self.root.clipboard_append(self.log_box.get("1.0", "end-1c"))
        self.copy_log_button.configure(text="Copied")
        self.root.after(1500, lambda: self.copy_log_button.configure(text="Copy all"))

    def clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self._log_line_count = 0

    # -- events from the download manager ------------------------------------

    def progress_callback(self, event_type: str, data: Any) -> None:
        """Called on download threads; hands the event to the window's thread."""
        if event_type == "download_progress":
            now = time.monotonic()
            if now - self._last_ui_update.get(data.id, 0.0) < PROGRESS_INTERVAL:
                return
            self._last_ui_update[data.id] = now
        self.root.after(0, self.handle_event, event_type, data)

    def handle_event(self, event_type: str, data: Any) -> None:
        """Apply one download manager event to the window."""
        if event_type == "log_message":
            self.log_message(data["message"])
            return
        if event_type == "download_added":
            self._add_row(data)
        elif event_type in _ROW_EVENTS:
            self._update_row(
                data,
                resort=event_type not in ("download_progress", "download_titled"),
            )
            if event_type == "download_completed" and (
                self.config.ui.auto_remove_completed
            ):
                self.root.after(
                    AUTO_REMOVE_MS,
                    lambda item_id=data.id: self.download_manager.remove_download(
                        item_id, "completed"
                    ),
                )
        elif event_type == "download_cancelled":
            self._remove_row(data.id)
        elif event_type == "download_removed":
            self._remove_row(data["id"])
        elif event_type in _QUEUE_EVENTS:
            self.refresh_rows()
        if event_type != "download_progress":
            self.refresh_controls()

    def _add_row(self, item: DownloadItem) -> None:
        if item.id in self.rows:
            return
        row = QueueRow(self.queue_frame, item, self.row_action)
        self._fit_row(row)
        self.items[item.id] = item
        self.rows[item.id] = row
        self._update_row(item, resort=True)

    def _update_row(self, item: DownloadItem, resort: bool) -> None:
        row = self.rows.get(item.id)
        if row is None:
            return
        self.items[item.id] = item
        row.item = item
        row.show(presenter.row_view(item, self.download_manager.is_paused))
        if resort:
            self._place_rows()

    def _remove_row(self, item_id: str) -> None:
        row = self.rows.pop(item_id, None)
        self.items.pop(item_id, None)
        self._last_ui_update.pop(item_id, None)
        if row is not None:
            row.destroy()
            self._place_rows()

    def _place_rows(self) -> None:
        """Lay the rows out in queue order: failed, running, waiting, finished."""
        ordered = sorted(self.items.values(), key=presenter.sort_key)
        for number, item in enumerate(ordered, start=1):
            row = self.rows[item.id]
            row.set_number(number)
            row.grid(row=number, column=0, sticky="ew")

    def refresh_rows(self) -> None:
        """Redraw every row, for changes that affect them all (pause, stop)."""
        for item in list(self.items.values()):
            self._update_row(item, resort=False)

    def refresh_controls(self) -> None:
        """Redraw the counts, buttons, tab label and window title."""
        counts = presenter.count_items(self.items.values())
        manager = self.download_manager
        label, enabled = presenter.queue_button(
            manager.is_running, manager.is_paused, counts
        )
        self.queue_button.configure(
            text=label, state="normal" if enabled else "disabled"
        )
        self.stop_button.configure(state="normal" if counts.downloading else "disabled")
        if self._notice_job is None:
            self.counts_label.configure(text=counts.summary)
        self.root.title(_window_title(counts.title_suffix))
        self._refresh_tabs()
        if self.items:
            self.empty_label.grid_remove()
        else:
            self.empty_label.grid(row=1, column=0, sticky="ew", pady=60)

    # -- status bar --------------------------------------------------------

    def notify(self, text: str) -> None:
        """Say that something worked: in the status bar and in the log."""
        self.log_message(text)
        if self._notice_job is not None:
            self.root.after_cancel(self._notice_job)
        self.counts_label.configure(text=text)
        self._notice_job = self.root.after(NOTICE_MS, self._clear_notice)

    def _clear_notice(self) -> None:
        self._notice_job = None
        self.counts_label.configure(
            text=presenter.count_items(self.items.values()).summary
        )

    def set_ytdlp_status(self, text: str) -> None:
        """Show the yt-dlp line (version, checking, updated or why not)."""
        self.ytdlp_label.configure(text=text)

    def show_flowsnip_update(self, version: str, url: str) -> None:
        """Offer a new FlowSnip version as a quiet link in the status bar."""
        self.flowsnip_button.configure(
            text=f"FlowSnip {version.lstrip('v')} is available",
            command=lambda: webbrowser.open(url),
        )
        self.flowsnip_button.grid(row=0, column=2, sticky="e", padx=(0, theme.PAD))

    def record_update_check(self, when: datetime) -> None:
        """Remember when updates were last checked."""
        self.config.updates.last_checked = when
        self.save_config()
        self.rail.refresh_last_checked()

    # -- starting and closing ------------------------------------------------

    def check_terms(self) -> None:
        """Ask once for agreement to the legal terms; quit if it is refused."""
        if self.config.ui.disclaimer_accepted >= DISCLAIMER_VERSION:
            return
        if dialogs.ask_terms(self.root):
            self.config.ui.disclaimer_accepted = DISCLAIMER_VERSION
            self.save_config()
        else:
            self.on_closing()

    def save_config(self) -> None:
        """Write the settings file; a failure is logged once, not repeated."""
        try:
            self.config.save_to_file(self.config_path)
            self._save_failed = False
        except OSError as error:
            if not self._save_failed:
                self._save_failed = True
                self.log_message(
                    f"Could not save settings to {self.config_path}: "
                    f"{error.strerror or error}. Changes last until FlowSnip closes."
                )

    def _remember_window_size(self) -> None:
        size = str(self.root.geometry()).split("+")[0]
        width, _, height = size.partition("x")
        if width.isdigit() and height.isdigit():
            self.config.ui.window_width = int(width)
            self.config.ui.window_height = int(height)

    def run(self) -> None:
        """Run the window until it is closed."""
        self.root.mainloop()

    def on_closing(self) -> None:
        """Save settings, stop downloads and close the window."""
        try:
            self._remember_window_size()
            self.save_config()
            self.download_manager.shutdown()
        finally:
            self.root.destroy()
