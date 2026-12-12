"""
Colours, sizes and styled widget builders for the FlowSnip window.

Every colour is a (light, dark) pair, which CustomTkinter switches between
when the appearance mode changes. Text pairs meet WCAG AA contrast (4.5:1)
on the surfaces they are used on, in both modes.
"""

from __future__ import annotations

import platform
from collections.abc import Callable
from typing import Any

import customtkinter as ctk

from . import presenter

Colour = tuple[str, str]

GROUND: Colour = ("#f6f5fa", "#1d1a29")
RAIL: Colour = ("#eeecf5", "#191726")
BAR: Colour = ("#e7e4f0", "#14121d")
FIELD: Colour = ("#ffffff", "#161422")
BUTTON: Colour = ("#ffffff", "#2a2639")
BUTTON_HOVER: Colour = ("#e7e4f0", "#353049")
BORDER: Colour = ("#c5bfd6", "#544d6c")
# The edge of a field you type in or tick: 3:1 against the ground (WCAG 1.4.11).
FIELD_BORDER: Colour = ("#8a86a0", "#7d7799")
DIVIDER: Colour = ("#dcd8e8", "#2f2b40")
TRACK: Colour = ("#dedaea", "#2f2b40")
TEXT: Colour = ("#1d1830", "#eeebf7")
MUTED: Colour = ("#5b5570", "#b3adc6")
DISABLED: Colour = ("#8d88a0", "#7d7794")
ACCENT: Colour = ("#5b3fd0", "#a996ff")
ACCENT_HOVER: Colour = ("#4a31b3", "#bcaeff")
ON_ACCENT: Colour = ("#ffffff", "#14181c")
GOOD: Colour = ("#1b7a4b", "#6bd49b")
WARN: Colour = ("#9a5b00", "#f0b860")
BAD: Colour = ("#b3261e", "#ff9a9a")
BAD_BORDER: Colour = ("#e0a8a4", "#6b3a3f")
# A selected segment keeps the ordinary text colour, so it is tinted, not solid.
SEGMENT_SELECTED: Colour = ("#d3c8ff", "#4d4191")
SEGMENT_SELECTED_HOVER: Colour = ("#c4b6ff", "#5a4da6")

TONES: dict[str, Colour] = {
    presenter.TONE_ACCENT: ACCENT,
    presenter.TONE_GOOD: GOOD,
    presenter.TONE_WARN: WARN,
    presenter.TONE_BAD: BAD,
    presenter.TONE_MUTED: MUTED,
}

CONTROL_HEIGHT = 32
RADIUS = 6
PAD = 16
RAIL_WIDTH = 308
# The scrollbar and the padding take the rest of the rail.
RAIL_TEXT_WIDTH = RAIL_WIDTH - 68
MIN_WIDTH = 900
MIN_HEIGHT = 600
# Below this window width the options rail folds away into a one-line summary.
RAIL_AUTO_HIDE_WIDTH = 1000

KIND_PLAIN = "plain"
KIND_PRIMARY = "primary"
KIND_DANGER = "danger"
KIND_LINK = "link"


def apply(theme: str) -> None:
    """Switch the whole app to "system", "light" or "dark"."""
    ctk.set_appearance_mode(theme)


def font(size: int = 13, bold: bool = False) -> Any:
    """The app font at a given size."""
    return ctk.CTkFont(size=size, weight="bold" if bold else "normal")


def mono_font() -> Any:
    """Fixed-width font for the activity log."""
    family = {"Windows": "Consolas", "Darwin": "Menlo"}.get(
        platform.system(), "DejaVu Sans Mono"
    )
    return ctk.CTkFont(family=family, size=12)


def button(
    parent: Any,
    text: str,
    command: Callable[[], Any],
    kind: str = KIND_PLAIN,
    **overrides: Any,
) -> Any:
    """A button styled by what it does: plain, primary, danger or link."""
    options: dict[str, Any] = {
        "text": text,
        "command": command,
        "height": CONTROL_HEIGHT,
        "corner_radius": RADIUS,
        "font": font(),
        "border_width": 1,
        "fg_color": BUTTON,
        "hover_color": BUTTON_HOVER,
        "border_color": BORDER,
        "text_color": TEXT,
        "text_color_disabled": DISABLED,
    }
    if kind == KIND_PRIMARY:
        options.update(
            fg_color=ACCENT,
            hover_color=ACCENT_HOVER,
            border_color=ACCENT,
            text_color=ON_ACCENT,
            font=font(15, bold=True),
        )
    elif kind == KIND_DANGER:
        options.update(
            fg_color="transparent",
            border_color=BAD_BORDER,
            text_color=BAD,
        )
    elif kind == KIND_LINK:
        options.update(
            fg_color="transparent",
            border_width=0,
            text_color=ACCENT,
            height=24,
            font=font(12),
        )
    options.update(overrides)
    return ctk.CTkButton(parent, **options)


def label(parent: Any, text: str, muted: bool = False, **overrides: Any) -> Any:
    """A text label; muted for helper text."""
    options: dict[str, Any] = {
        "text": text,
        "anchor": "w",
        "font": font(12 if muted else 13),
        "text_color": MUTED if muted else TEXT,
    }
    options.update(overrides)
    return ctk.CTkLabel(parent, **options)


def heading(parent: Any, text: str, size: int = 15) -> Any:
    """A section heading."""
    return label(parent, text, font=font(size, bold=True))


def group_heading(parent: Any, text: str) -> Any:
    """The small heading above a group of options."""
    return label(parent, text, muted=True, font=font(12, bold=True))


def option_menu(
    parent: Any, values: list[str], command: Callable[[str], Any], **overrides: Any
) -> Any:
    """A drop-down list."""
    options: dict[str, Any] = {
        "values": values,
        "command": command,
        "height": CONTROL_HEIGHT,
        "corner_radius": RADIUS,
        "font": font(),
        "dropdown_font": font(),
        "fg_color": FIELD,
        "button_color": BUTTON_HOVER,
        "button_hover_color": BORDER,
        "text_color": TEXT,
        "dropdown_fg_color": FIELD,
        "dropdown_hover_color": BUTTON_HOVER,
        "dropdown_text_color": TEXT,
    }
    options.update(overrides)
    return ctk.CTkOptionMenu(parent, **options)


def checkbox(parent: Any, text: str, variable: Any, command: Callable[[], Any]) -> Any:
    """A checkbox with its label."""
    return ctk.CTkCheckBox(
        parent,
        text=text,
        variable=variable,
        command=command,
        font=font(),
        text_color=TEXT,
        fg_color=ACCENT,
        hover_color=ACCENT_HOVER,
        border_color=FIELD_BORDER,
        checkmark_color=ON_ACCENT,
        checkbox_width=20,
        checkbox_height=20,
        border_width=2,
        corner_radius=4,
    )


def segmented(
    parent: Any, values: list[str], command: Callable[[str], Any], **overrides: Any
) -> Any:
    """A row of buttons of which exactly one is selected."""
    options: dict[str, Any] = {
        "values": values,
        "command": command,
        "height": CONTROL_HEIGHT,
        "corner_radius": RADIUS,
        "font": font(),
        "fg_color": TRACK,
        "selected_color": SEGMENT_SELECTED,
        "selected_hover_color": SEGMENT_SELECTED_HOVER,
        "unselected_color": BUTTON,
        "unselected_hover_color": BUTTON_HOVER,
        "text_color": TEXT,
    }
    options.update(overrides)
    return ctk.CTkSegmentedButton(parent, **options)


def textbox(parent: Any, **overrides: Any) -> Any:
    """A multi-line text box."""
    options: dict[str, Any] = {
        "corner_radius": RADIUS,
        "border_width": 1,
        "border_color": FIELD_BORDER,
        "fg_color": FIELD,
        "text_color": TEXT,
        "font": font(),
    }
    options.update(overrides)
    return ctk.CTkTextbox(parent, **options)


def divider(parent: Any) -> Any:
    """A one-pixel horizontal rule."""
    return ctk.CTkFrame(parent, height=1, fg_color=DIVIDER, corner_radius=0)
