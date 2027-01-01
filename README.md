# FlowSnip

[![CI](https://github.com/rajeshsub/FlowSnip/actions/workflows/ci.yml/badge.svg)](https://github.com/rajeshsub/FlowSnip/actions/workflows/ci.yml)
[![Release](https://github.com/rajeshsub/FlowSnip/actions/workflows/release.yml/badge.svg)](https://github.com/rajeshsub/FlowSnip/actions/workflows/release.yml)
[![Dependency audit](https://github.com/rajeshsub/FlowSnip/actions/workflows/dependency-audit.yml/badge.svg)](https://github.com/rajeshsub/FlowSnip/actions/workflows/dependency-audit.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)

FlowSnip is a GUI wrapper for [yt-dlp](https://github.com/yt-dlp/yt-dlp).

## ⚠️ Legal Disclaimer

**FlowSnip is a GUI wrapper around yt-dlp. In other words, it's only just an user interface that calls out to yt-dlp! By using this tool, you acknowledge that you shall ONLY use it for accessing content that you have a legal right to access.** Users are solely responsible for ensuring their use complies with all applicable laws and the terms of service of content platforms.

**Users assume all legal risk** associated with downloading, storing, or using any content from any platform using this tool. See [DISCLAIMER.md](DISCLAIMER.md) for full details.

## Screenshot

![FlowSnip GUI - Main Interface](assets/screenshot.png)

*The main window in the dark theme, with sample downloads in the queue*

## Features

### The window
- **Paste and go** - Paste one or more links, one per line, and press **Download** (or Ctrl+Enter). Paste a link and the cursor moves to a new line, ready for the next one; paste something that is not a link and the cursor stays so you can fix it. The button says how many links it will add, and a line that is not a link is named under the box before anything is queued. Links join the queue the moment you press **Download**, showing the link until the title has been looked up in the background, so you can paste and add the next batch straight away. The box shows ten lines; drag the handle under it, or press Alt+Up / Alt+Down in the box, to make it shorter or taller (double-click the handle for ten lines again). The height is remembered, and a short window shows less of it so the queue keeps some room.
- **Options beside the queue** - Format, quality, subtitles, the save folder, sign-in, queue behaviour, updates and theme sit in one panel on the left. Every change is saved at once. Below 1000 px wide the panel folds into a one-line summary with an **Options** button; the window works down to 900 x 600.
- **One queue, as a table** - Each download is a numbered row with a column each for its title, its state in words (Waiting, Downloading, Finishing, Done, Skipped, Failed, Cancelled), progress, size, speed and the actions that apply to it (Cancel, Retry, Remove). Resolution, the saved file name and the reason for a failure sit under the title. Failed downloads sort first and say what to do next in plain language.
- **Activity log** - A second tab holds the timestamped log, with **Copy all** and **Clear**.
- **Status line** - The bottom line counts the queue, shows the yt-dlp version in use and what the last update check did, and links to a new FlowSnip release when there is one.
- **Themes** - Follow system, light or dark.
- **Version and About** - The title bar shows the running version, and **About** in the options panel shows the FlowSnip and yt-dlp versions, the legal terms and a link to the GitHub project.
- **Accessibility** - Text meets WCAG AA contrast (4.5:1) in both themes, and state is always given in words as well as colour. The links box, buttons and checkboxes work from the keyboard. Tk, the toolkit underneath, exposes very little to screen readers, so FlowSnip is not usable with one.

### Download Features
- **Parallel Processing** - Configurable concurrent downloads (1-10 simultaneous)
- **Video Quality Selection** - Best Quality, or a cap of 8K, 4K, 1440p, 1080p, 720p, 480p, 360p or 240p. Each preset takes the highest resolution at or below its cap, then the highest frame rate, then HDR over SDR where both exist, then the highest-bitrate stream at that resolution, whatever its codec. yt-dlp's own default prefers AV1, which on yt is often a fraction of the VP9 or H.264 bitrate and looks worse. Direct streams win over HLS ones at the same resolution, because yt lists HLS bitrates as peaks rather than averages; yt Premium's enhanced-bitrate streams still win. Audio is the original-language stereo AAC track where one exists. Preset downloads that merge separate video and audio streams are saved as `.mp4`, with VP9 or AV1 video copied in without re-encoding. yt's pre-merged streams are MP4 already, so yt downloads are always `.mp4`. On other sites a single pre-merged stream keeps its own container. mpv and VLC play these files; other players may need VP9 or AV1 support installed, and QuickTime has none. A format string set outside the presets (e.g. via `--quality`) shows as "Custom" and uses yt-dlp's default ranking and container.
- **Quality-aware sign-in** - yt serves signed-in and signed-out sessions different formats, and which one reaches the highest resolution changes over time.
  - When Browser Cookies or a cookie file is set, FlowSnip fetches each video's formats once per access mode (signed in, signed out, cookie file).
  - It downloads from the mode offering the best quality, and falls back to the next mode if that download fails.
  - This applies to every site, and costs one extra request per video for each cookie source configured.
  - The activity log says when the modes differ, and warns if the finished file (checked with ffprobe) is below the selected resolution.
  - Playlists are not compared: they download through the first mode that can see the playlist.
- **PO tokens for videos requiring login** - yt withholds its higher-quality streams from signed-in web clients unless each request carries a PO token, which browser cookies cannot supply. This matters for videos requiring login: without a token they download well below their best quality (360p for a video requiring login that offers 4K, in testing).
  - FlowSnip ships the [bgutil](https://github.com/Brainicism/bgutil-ytdlp-pot-provider) token provider and starts its local server on the first yt download; it stops when FlowSnip closes. The server answers only FlowSnip: it listens on 127.0.0.1 and refuses requests without a secret made at each start. It runs under Node.js's permission model, which keeps it from starting programs and writing files.
  - It needs **Node.js 22.12 or newer**. Without it, downloads continue at the best quality reachable without a token, and the activity log says why once per session.
- **Audio-Only Downloads** - MP3 extraction with quality options (96-320 kbps)
- **Queue Management** - Start, pause and resume the queue; cancel waiting or running downloads; retry failed ones; **Stop all** asks first, because it removes everything unfinished
- **Batch Processing** - Multiple URLs via copy-paste (newline separated)

### Configuration & Persistence
- **Auto-save Settings** - Options and the links box height are written to the settings file as you change them, and the window size when you close. The file is replaced atomically, so a crash cannot leave it half-written.
- **Damaged settings** - A settings file that cannot be read is set aside as `<name>.bad`, FlowSnip starts with defaults and the activity log says so.
- **Export and import** - **Export settings** and **Import settings** in the options panel write and read a JSON file. An import leaves the download folder and the sign-in choices (browser, cookie file) as they are, so a file from someone else cannot change them. A format string set with `--quality` is not imported either; Best Quality takes its place.
- **Cookie file** - Besides browser cookies, a cookies.txt file can be chosen (and cleared) under Sign-in. FlowSnip only reads it, so sign-ins that a site renews are not saved back; export the file again when it stops working.
- **Command Line Override** - Full CLI support for scripting

### Updates
- **yt-dlp updates itself** - yt changes regularly reduce the formats older yt-dlp versions can see, so FlowSnip keeps yt-dlp current without asking. On a due check it downloads the newest yt-dlp wheel from PyPI, verifies it against the SHA-256 digest PyPI publishes, unpacks it into a per-user folder and loads it ahead of the copy FlowSnip shipped with. This works in installer builds and from source alike (see [ADR 0005](docs/adr/0005-ytdlp-side-loading.md)).
  - If yt-dlp is already in use when the new copy arrives, it takes effect the next time FlowSnip starts; the status line says which.
  - A downloaded copy that fails to load is set aside and FlowSnip falls back to the previous one.
  - The copies live in `%LOCALAPPDATA%\FlowSnip\yt-dlp` (Windows), `~/Library/Application Support/FlowSnip/yt-dlp` (macOS) or `~/.local/share/flowsnip/yt-dlp` (Linux). Delete the folder to return to the shipped version.
  - Turn it off with **Keep yt-dlp up to date automatically** in the options panel.
  - Verified so far in a packaged Linux build only; the Windows and macOS installers use the same mechanism but have not been tested with it yet.
- **FlowSnip releases** - A new FlowSnip release shows as a link in the status line. FlowSnip does not update itself; the link opens the release page.
- **Configurable Frequency** - Every launch, daily, weekly, or never; individually toggleable per component

### Legal Acknowledgment
On first start, FlowSnip displays the legal terms and asks you to agree. Agreeing is remembered, so the question is not repeated on later starts; if the terms change it is asked again. If you decline, the application closes. The terms can be read again at any time from **About**.

## Installation

Pre-built installers are attached to every [GitHub Release](https://github.com/rajeshsub/FlowSnip/releases). Download the one for your platform - no Python needed. Install [Node.js](https://nodejs.org) 22.12 or newer for full quality on yt videos requiring login (see PO tokens above).

| Platform | File |
|---|---|
| Windows | `FlowSnip-x.y.z-windows-setup.exe` |
| macOS (Apple Silicon + Intel via Rosetta 2) | `FlowSnip-x.y.z-macos-arm64.dmg` |
| Linux (Ubuntu 24.04, Debian 13, Fedora 40 or newer: glibc 2.39) | `FlowSnip-x.y.z-linux.AppImage` |

### Verifying a release

Every release also includes a `SHA256SUMS.txt` file covering all platform artifacts. To check that a download arrived intact:

```bash
# from the directory containing both the downloaded installer and SHA256SUMS.txt
sha256sum -c SHA256SUMS.txt --ignore-missing
```

A matching `OK` confirms the file is the one on the release page. It does not prove who built it: whoever could replace an installer could replace this file too.

From v0.2.5 on, GitHub also signs which repository, commit and workflow built each installer. With the [GitHub CLI](https://cli.github.com):

```bash
gh attestation verify FlowSnip-x.y.z-linux.AppImage --repo rajeshsub/FlowSnip
```

The installers themselves carry no publisher signature, so your system still warns on first launch (see the next section).

### ⚠️ Unsigned builds - first-launch warnings

Installers are unsigned. Your OS will warn you on first launch.

**Windows (SmartScreen):**
> "Windows protected your PC"

Click **More info → Run anyway**.

**macOS (Gatekeeper):**
> "FlowSnip cannot be opened because the developer cannot be verified"

Open **System Settings → Privacy & Security**, scroll down, and click **Open Anyway** next to the FlowSnip entry. Alternatively, right-click the `.app` in Finder and choose **Open**.

---

## Getting Started

### Prerequisites
- Python 3.11 or higher
- Git
- **Tk runtime for the GUI** - Required to launch the desktop interface. Python package dependencies install fine with `uv`, but Linux still needs the system Tk package:
  - Fedora/RHEL: `sudo dnf install python3-tkinter`
  - Debian/Ubuntu: `sudo apt install python3-tk`
- **ffmpeg** - Required: every video preset downloads separate video and audio streams and merges them with ffmpeg (ffprobe also verifies the result). Installer builds bundle it; from source, install it with your package manager (e.g. `sudo dnf install ffmpeg`, `sudo apt install ffmpeg`, `brew install ffmpeg`).
- **Node.js 22.12+ and npm** *(optional, recommended)* - Used for yt-dlp's n-challenge solving (avoids yt throttling) and to run the PO token server needed for full quality on yt videos requiring login. `make bootstrap` builds that server into `vendor/bgutil-server/` when Node.js and npm are on `PATH`. Install from [nodejs.org](https://nodejs.org) or via your system package manager. If Node.js is installed to a non-standard location, set `FLOWSNIP_NODE_PATH=/path/to/node` before launching. On Windows only a `node.exe` on `PATH` is found, not a `.cmd` shim.

### Quick Start (Recommended)

For new developers, use the bootstrap target to set up your environment:

```bash
# Clone the repository
git clone git@github.com:rajeshsub/FlowSnip.git
cd FlowSnip

# Bootstrap the development environment
make bootstrap

# Run the application
uv run python -m flowsnip.main
```

### Using UV Directly

If you don't have `make` installed:

```bash
# Clone the repository
git clone git@github.com:rajeshsub/FlowSnip.git
cd FlowSnip

# Install UV (if not already installed)
pip install uv

# Sync dependencies
uv sync

# Build the PO token server (optional; needs Node.js 22.12+ and npm)
uv run python installer/build_pot_server.py

# Run the application
uv run python -m flowsnip.main

# Run tests
uv run pytest --cov=flowsnip

# Lint and format code
uv run ruff check --fix flowsnip tests
uv run ruff format flowsnip tests
```

### Pre-commit hooks

`make bootstrap` (or `uv run pre-commit install`) wires up git hooks automatically:

- **On `git commit`**: ruff (lint + format check), mypy, and the fast test suite (`pytest -m "not slow"`, no coverage gate).
- **On `git push`**: the same lint/type checks plus the *full* test suite, including the slower real-threading queue-manager tests (`@pytest.mark.slow`), with the 100% coverage gate enforced - matching what CI runs.

Run the full hook chain manually with `uv run pre-commit run --all-files` (commit stage) or `uv run pre-commit run --all-files --hook-stage pre-push` (push stage).

### Legacy: Using pip

```bash
# Clone the repository
git clone git@github.com:rajeshsub/FlowSnip.git
cd FlowSnip

# Create virtual environment
python -m venv .venv

# Activate virtual environment
# Windows:
.venv\Scripts\activate
# Linux/Mac:
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Run the application
python -m flowsnip.main
```

## Configuration

```bash
# Test different configurations
python -m flowsnip.main --download-dir ~/Videos
python -m flowsnip.main --quality "bestvideo[height<=720]+bestaudio/best[height<=720]"
python -m flowsnip.main --audio-only --audio-quality 320
python -m flowsnip.main --max-parallel 5 --theme light   # system, light or dark
```

### Environment Variables

| Variable | Description |
|---|---|
| `FLOWSNIP_NODE_PATH` | Full path to the `node` executable (e.g. `/usr/local/bin/node` or `C:\nvm\node.exe`). Used when Node.js is installed to a non-standard location. If not set, FlowSnip searches `PATH` then common install locations automatically. |

### Code Quality Management
```bash
# Lint and auto-fix
uv run ruff check --fix flowsnip tests

# Format code
uv run ruff format flowsnip tests
```

### Automated tests with Pytest
```bash
# Run tests
pytest

# Run with coverage
pytest --cov=flowsnip
```

## Architecture

```
FlowSnip/
├── .github/
│   └── workflows/
│       ├── ci.yml              # Runs the test suite, by hand and weekly if main changed
│       ├── test-suite.yml      # Lint, types, dependency audit and tests (reusable)
│       ├── dependency-audit.yml # Scheduled scan of the locked dependencies
│       └── release.yml         # Builds the installers; publishes them for a v*.*.* tag
├── flowsnip/                   # Main package
│   ├── __init__.py             # Package initialization
│   ├── about.py                # Version lookup and the About dialog
│   ├── config.py               # Configuration management (Pydantic models)
│   ├── dialogs.py              # Confirmation and legal-terms dialogs
│   ├── download_manager.py     # Download queue processing
│   ├── gui.py                  # The window: widgets only (CustomTkinter)
│   ├── main.py                 # Application entry point
│   ├── pot_server.py           # Local PO token server for yt (ADR 0004)
│   ├── presenter.py            # What the window shows, as plain logic (no widgets)
│   ├── theme.py                # Colours, sizes and styled widget builders
│   ├── updater.py              # FlowSnip release check and check scheduling
│   └── ytdlp_update.py         # Side-loads newer yt-dlp releases (ADR 0005)
├── installer/                  # Packaging & distribution
│   ├── FlowSnip.spec           # PyInstaller spec (all platforms)
│   ├── pre_build.py            # Converts icon.png → .ico / .icns
│   ├── build_pot_server.py     # Builds the pinned bgutil server into vendor/
│   ├── bgutil-server.package-lock.json # The server's npm packages, each with a digest
│   ├── fetch_tools.py          # Downloads the pinned ffmpeg and other build tools
│   ├── macos/
│   │   └── create_dmg.sh       # macOS DMG packaging script
│   └── windows/
│       └── FlowSnip.nsi        # NSIS wizard installer script
├── assets/                     # Static assets
│   ├── icon.png                # App icon (source)
│   ├── icon.ico                # App icon (Windows)
│   ├── icon.icns               # App icon (macOS)
│   └── screenshot.png          # GUI screenshot
├── docs/                       # Documentation
│   └── adr/                    # Architecture decision records
├── tests/                      # Test suite
├── Makefile                    # Developer workflow targets
├── pyproject.toml              # Project configuration
├── DISCLAIMER.md               # Legal disclaimer
└── README.md                   # This file
```

## Contributing

Contributions welcome! :-)

## License

MIT License - see LICENSE file for details.

Installer builds also bundle [bgutil-ytdlp-pot-provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider), which is licensed under GPL-3.0; its licence text ships in the installer's `bgutil-server` folder.
