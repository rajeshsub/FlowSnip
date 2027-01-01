"""Shared fixtures for FlowSnip tests."""

import shutil
import sys
import tempfile
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from flowsnip.config import Config
from flowsnip.download_manager import DownloadItem, DownloadManager

# ---------------------------------------------------------------------------
# Stub customtkinter and tkinter BEFORE any test file imports flowsnip.gui
# or flowsnip.main (which transitively imports gui). conftest.py is always
# loaded by pytest before collecting/importing test files, so calling this
# function here ensures the stubs are in sys.modules first.
# ---------------------------------------------------------------------------


def _inject_gui_stubs():
    if "customtkinter" in sys.modules:
        return

    ctk = types.ModuleType("customtkinter")

    class _Base:
        """A widget stand-in that records what was done to it.

        Tests read ``options`` (constructor and configure arguments),
        ``visible`` (gridded or packed), ``bindings`` and ``after_calls``.
        """

        def __init__(self, *a, **kw):
            self.master = a[0] if a else None
            self.options = dict(kw)
            self.visible = False
            self.destroyed = False
            self.bindings = {}
            self.after_calls = []
            self.cancelled_jobs = []
            self.value = ""
            self.title_text = ""
            self.geometry_text = "1200x800+0+0"
            self.min_size = None
            self.clipboard = None
            self.layout = {}

        def grid(self, **kw):
            self.visible = True
            self.layout = kw

        def grid_remove(self):
            self.visible = False

        def pack(self, **kw):
            self.visible = True
            self.layout = kw

        def pack_forget(self):
            self.visible = False

        def configure(self, **kw):
            self.options.update(kw)

        def cget(self, key):
            return self.options[key]

        def grid_columnconfigure(self, *a, **kw):
            pass

        def grid_rowconfigure(self, *a, **kw):
            pass

        def destroy(self):
            self.destroyed = True
            self.visible = False

        def winfo_exists(self):
            return not self.destroyed

        def winfo_toplevel(self):
            return self

        def bind(self, sequence, callback=None, *a, **kw):
            self.bindings[sequence] = callback

        def set(self, v):
            self.value = v

        def get(self, *a):
            return self.value

        def see(self, *a, **kw):
            pass

        def after(self, ms, callback=None, *args):
            self.after_calls.append((ms, callback, args))
            return len(self.after_calls)

        def after_cancel(self, job):
            self.cancelled_jobs.append(job)

        def title(self, *a):
            if a:
                self.title_text = a[0]

        def geometry(self, *a):
            if a:
                self.geometry_text = a[0]
            return self.geometry_text

        def minsize(self, *a):
            self.min_size = a

        def mainloop(self):
            pass

        def protocol(self, name, callback=None):
            self.bindings[name] = callback

        def clipboard_clear(self):
            self.clipboard = ""

        def clipboard_append(self, text):
            self.clipboard = (self.clipboard or "") + text

        def grab_set(self):
            pass

        def focus_force(self):
            pass

        def lift(self):
            pass

        def wait_window(self, *a):
            pass

        def resizable(self, *a, **kw):
            pass

        def transient(self, *a):
            pass

        def wm_iconbitmap(self, *a):
            pass

        def iconphoto(self, *a):
            pass

    class CTkFrame(_Base):
        pass

    class CTkLabel(_Base):
        pass

    class CTkButton(_Base):
        pass

    class CTkProgressBar(_Base):
        pass

    class CTkOptionMenu(_Base):
        pass

    class CTkCheckBox(_Base):
        pass

    class CTkSegmentedButton(_Base):
        pass

    class CTkScrollableFrame(_Base):
        pass

    class CTkTextbox(_Base):
        """Holds its text so tests can read what the box shows."""

        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            self.text = ""
            self.cursor = "1.0"
            self.marks = {}

        def _offset(self, position):
            line, column = (int(part) for part in position.split("."))
            lines = self.text.split("\n")
            return sum(len(text) + 1 for text in lines[: line - 1]) + column

        def _position(self, offset):
            before = self.text[:offset].split("\n")
            return f"{len(before)}.{len(before[-1])}"

        def insert(self, index, text):
            if index == "insert":
                at = self._offset(self.cursor)
                self.text = self.text[:at] + text + self.text[at:]
                self.cursor = self._position(at + len(text))
                return
            self.text = text + self.text if index == "1.0" else self.text + text

        def index(self, index):
            return self.cursor if index == "insert" else index

        def mark_set(self, mark, index):
            self.marks[mark] = index
            if mark == "insert":
                self.cursor = index

        def delete(self, start, end):
            if end == "end":
                self.text = ""
                return
            first_kept = int(float(end)) - 1
            self.text = "".join(self.text.splitlines(keepends=True)[first_kept:])

        def get(self, *a):
            return self.text

    class CTk(_Base):
        pass

    class CTkToplevel(_Base):
        pass

    class StringVar:
        def __init__(self, value=""):
            self._v = value

        def get(self):
            return self._v

        def set(self, v):
            self._v = v

    class BooleanVar:
        def __init__(self, value=False):
            self._v = value

        def get(self):
            return self._v

        def set(self, v):
            self._v = v

    class CTkFont:
        def __init__(self, *a, **kw):
            self.options = kw

    ctk.CTkFrame = CTkFrame
    ctk.CTkLabel = CTkLabel
    ctk.CTkButton = CTkButton
    ctk.CTkProgressBar = CTkProgressBar
    ctk.CTkOptionMenu = CTkOptionMenu
    ctk.CTkCheckBox = CTkCheckBox
    ctk.CTkSegmentedButton = CTkSegmentedButton
    ctk.CTkScrollableFrame = CTkScrollableFrame
    ctk.CTkTextbox = CTkTextbox
    ctk.CTk = CTk
    ctk.CTkToplevel = CTkToplevel
    ctk.StringVar = StringVar
    ctk.BooleanVar = BooleanVar
    ctk.CTkFont = CTkFont
    ctk.set_appearance_mode = MagicMock()
    ctk.set_default_color_theme = MagicMock()

    tk_stub = types.ModuleType("tkinter")
    filedialog_stub = types.ModuleType("tkinter.filedialog")
    messagebox_stub = types.ModuleType("tkinter.messagebox")
    tk_stub.TclError = type("TclError", (Exception,), {})
    tk_stub.filedialog = filedialog_stub
    tk_stub.messagebox = messagebox_stub
    filedialog_stub.askdirectory = MagicMock(return_value="")
    filedialog_stub.asksaveasfilename = MagicMock(return_value="")
    filedialog_stub.askopenfilename = MagicMock(return_value="")
    messagebox_stub.showinfo = MagicMock()
    messagebox_stub.showwarning = MagicMock()
    messagebox_stub.showerror = MagicMock()
    messagebox_stub.askyesno = MagicMock()

    sys.modules["customtkinter"] = ctk
    sys.modules["tkinter"] = tk_stub
    sys.modules["tkinter.filedialog"] = filedialog_stub
    sys.modules["tkinter.messagebox"] = messagebox_stub


_inject_gui_stubs()

# Captured before any fixture can redirect HOME, so tests can prove isolation.
_REAL_HOME = Path.home()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def real_home():
    return _REAL_HOME


@pytest.fixture(autouse=True)
def pot_server_stub(monkeypatch):
    """Stand-in for the PO token server, so no test launches Node.

    Unavailable by default; a test sets ``base_url.return_value`` to simulate a
    running server.
    """
    server = MagicMock()
    server.base_url.return_value = None
    server.unavailable_reason = "Node.js 22.12 or newer was not found"
    monkeypatch.setattr(
        "flowsnip.download_manager.PotServer", MagicMock(return_value=server)
    )
    return server


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """Point HOME at a temp dir so no test can read or overwrite the real config."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


@pytest.fixture
def temp_dir():
    path = Path(tempfile.mkdtemp())
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def test_config(temp_dir):
    config = Config()
    config.download.download_directory = temp_dir / "downloads"
    config.download.download_directory.mkdir(parents=True, exist_ok=True)
    config.download.max_parallel_downloads = 2
    config.download.retry_attempts = 1
    config.download.cookies_from_browser = None
    config.download.cookies_file = None
    return config


@pytest.fixture
def mock_callback():
    return MagicMock()


@pytest.fixture
def download_manager(test_config, mock_callback):
    manager = DownloadManager(test_config, mock_callback)
    yield manager
    manager.stop_downloads()


@pytest.fixture
def sample_item():
    return DownloadItem(
        url="https://www.youtube.com/watch?v=testvideo01", title="Test Video"
    )
