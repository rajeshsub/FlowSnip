"""Small modal dialogs: a question with two named outcomes, and the legal terms."""

from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from . import theme

TERMS_TITLE = "Before you use FlowSnip"
TERMS_TEXT = (
    "FlowSnip is a tool for accessing content you own or have a legal right "
    "to access.\n\n"
    "You are solely responsible for:\n"
    "  - following the terms of service of the sites you use\n"
    "  - respecting copyright and intellectual property laws\n\n"
    "The maintainers accept no liability for legal violations or misuse.\n\n"
    "The full text is in DISCLAIMER.md in the project repository."
)
TERMS_AGREE = "I agree"
TERMS_DECLINE = "Quit FlowSnip"


class QuestionDialog(ctk.CTkToplevel):
    """A modal question whose two buttons name what each one does."""

    def __init__(
        self,
        master: Any,
        title: str,
        message: str,
        confirm_text: str,
        cancel_text: str | None,
        danger: bool = False,
    ) -> None:
        super().__init__(master)
        self.confirmed = False
        self.title(title)
        self.resizable(False, False)
        self.configure(fg_color=theme.GROUND)

        theme.heading(self, title, size=16).pack(anchor="w", padx=24, pady=(20, 8))
        theme.label(self, message, justify="left", wraplength=420).pack(
            anchor="w", padx=24
        )

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.pack(anchor="e", padx=24, pady=(20, 20))
        if cancel_text is not None:
            theme.button(buttons, cancel_text, self._cancel).pack(side="left", padx=4)
        theme.button(
            buttons,
            confirm_text,
            self._confirm,
            kind=theme.KIND_DANGER if danger else theme.KIND_PRIMARY,
            font=theme.font(13, bold=True),
        ).pack(side="left", padx=4)

        self.bind("<Escape>", lambda _event: self._cancel())
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.transient(master)
        self.after(50, self._take_focus)

    def _confirm(self) -> None:
        self.confirmed = True
        self.destroy()

    def _cancel(self) -> None:
        self.destroy()

    def _take_focus(self) -> None:
        """Make the dialog modal once it is on screen.

        Grabbing before the window is mapped fails on X11, and the person may
        have closed the dialog within the delay, so both are tolerated.
        """
        try:
            if self.winfo_exists():
                self.grab_set()
                self.focus_force()
        except tk.TclError:
            pass


def ask(
    master: Any,
    title: str,
    message: str,
    confirm_text: str,
    cancel_text: str | None,
    danger: bool = False,
) -> bool:
    """Show a modal question and return True if the confirming button was used."""
    dialog = QuestionDialog(master, title, message, confirm_text, cancel_text, danger)
    master.wait_window(dialog)
    return dialog.confirmed


def ask_terms(master: Any) -> bool:
    """Ask the person to agree to the legal terms. True means they agreed."""
    return ask(master, TERMS_TITLE, TERMS_TEXT, TERMS_AGREE, TERMS_DECLINE)


def show_terms(master: Any) -> None:
    """Show the legal terms to read, with nothing to decide."""
    ask(master, TERMS_TITLE, TERMS_TEXT, "Close", None)
