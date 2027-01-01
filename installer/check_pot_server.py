"""Start the PO token server from a built app, as FlowSnip would.

Without the server FlowSnip still works, at a lower quality, so a build that
cannot start it would go unnoticed. What Node's permission model lets it read
depends on how PyInstaller laid the app out, which differs per system.

Usage (after pyinstaller): python installer/check_pot_server.py
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from unittest.mock import patch

from flowsnip import pot_server

ROOT = Path(__file__).resolve().parent.parent


def bundle_root(dist: Path) -> Path:
    """The folder a packaged FlowSnip finds its files in (sys._MEIPASS)."""
    if sys.platform == "darwin":
        return dist / "FlowSnip.app" / "Contents" / "Frameworks"
    return dist / "FlowSnip" / "_internal"


def plugin_reaches(url: str) -> bool:
    """Whether yt-dlp's plugin, set up as FlowSnip does, reaches the server."""
    from yt_dlp import YoutubeDL
    from yt_dlp.extractor.youtube.pot._director import initialize_pot_director

    extractor_args = {"youtubepot-bgutilhttp": {"base_url": [url]}}
    with YoutubeDL({"quiet": True, "extractor_args": extractor_args}) as ydl:
        director = initialize_pot_director(ydl.get_info_extractor("Youtube"))
        plugin = director.providers["BgUtilHTTP"]
        return bool(plugin._check_server_availability(None))


def check(bundle: Path) -> str | None:
    """Start and stop the bundle's server; return what went wrong, if anything."""
    packaged = str(bundle / "flowsnip" / "pot_server.py")
    with (
        patch.object(sys, "frozen", True, create=True),
        patch.object(sys, "_MEIPASS", str(bundle), create=True),
        patch.object(pot_server, "__file__", packaged),
    ):
        server = pot_server.PotServer(lambda: shutil.which("node"))
        url = server.base_url()
        reached = url is not None and plugin_reaches(url)
        server.stop()
    if url is not None and not reached:
        return "yt-dlp's plugin gets no answer from it"
    return server.unavailable_reason


def main() -> None:
    reason = check(bundle_root(ROOT / "dist"))
    if reason:
        raise SystemExit(f"The PO token server in the build is unusable: {reason}")
    print("The PO token server in the build starts and answers.")


if __name__ == "__main__":
    main()
