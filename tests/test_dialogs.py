"""Tests for flowsnip/dialogs.py."""

import tkinter as tk
from unittest.mock import MagicMock, patch

import customtkinter as ctk

from flowsnip import dialogs, theme
from flowsnip.dialogs import QuestionDialog


def _build(cancel_text="Keep downloading", danger=False):
    with patch.object(ctk, "CTkButton") as button:
        dialog = QuestionDialog(
            MagicMock(), "Stop 2 downloads?", "They stop.", "Stop", cancel_text, danger
        )
    by_text = {c.kwargs["text"]: c.kwargs for c in button.call_args_list}
    return dialog, by_text


def test_buttons_name_their_outcomes():
    _, buttons = _build()
    assert list(buttons) == ["Keep downloading", "Stop"]


def test_confirming_closes_the_dialog_with_a_yes():
    dialog, buttons = _build()
    buttons["Stop"]["command"]()
    assert dialog.confirmed is True
    assert dialog.destroyed


def test_cancelling_closes_the_dialog_with_a_no():
    dialog, buttons = _build()
    buttons["Keep downloading"]["command"]()
    assert dialog.confirmed is False
    assert dialog.destroyed


def test_escape_and_the_window_close_button_cancel():
    dialog, _ = _build()
    assert dialog.bindings["WM_DELETE_WINDOW"] == dialog._cancel
    dialog.bindings["<Escape>"](None)
    assert dialog.confirmed is False
    assert dialog.destroyed


def test_a_dangerous_action_is_not_drawn_as_the_primary_button():
    _, plain = _build()
    _, danger = _build(danger=True)
    assert plain["Stop"]["fg_color"] == theme.ACCENT
    assert danger["Stop"]["text_color"] == theme.BAD


def test_a_dialog_with_nothing_to_decide_has_one_button():
    _, buttons = _build(cancel_text=None)
    assert list(buttons) == ["Stop"]


def test_take_focus_grabs_a_visible_dialog():
    dialog, _ = _build()
    dialog.grab_set = MagicMock()
    dialog.focus_force = MagicMock()
    dialog.after_calls[0][1]()
    dialog.grab_set.assert_called_once_with()
    dialog.focus_force.assert_called_once_with()


def test_take_focus_skips_a_dialog_closed_before_the_delay():
    dialog, _ = _build()
    dialog.grab_set = MagicMock()
    dialog.destroy()
    dialog._take_focus()
    dialog.grab_set.assert_not_called()


def test_take_focus_tolerates_a_window_that_is_not_viewable_yet():
    dialog, _ = _build()
    dialog.grab_set = MagicMock(side_effect=tk.TclError("not viewable"))
    dialog._take_focus()


def test_ask_waits_for_the_dialog_and_returns_the_answer():
    master = MagicMock()

    def answer(dialog):
        dialog.confirmed = True

    master.wait_window.side_effect = answer
    assert dialogs.ask(master, "T", "M", "Yes do it", "No") is True
    master.wait_window.assert_called_once()


def test_ask_terms_offers_to_agree_or_quit():
    with patch("flowsnip.dialogs.ask", return_value=True) as ask:
        assert dialogs.ask_terms("root") is True
    ask.assert_called_once_with(
        "root",
        dialogs.TERMS_TITLE,
        dialogs.TERMS_TEXT,
        dialogs.TERMS_AGREE,
        dialogs.TERMS_DECLINE,
    )


def test_show_terms_only_offers_close():
    with patch("flowsnip.dialogs.ask") as ask:
        dialogs.show_terms("root")
    assert ask.call_args.args[3:] == ("Close", None)


def test_the_terms_name_the_persons_responsibilities():
    assert "solely responsible" in dialogs.TERMS_TEXT
    assert "no liability" in dialogs.TERMS_TEXT
