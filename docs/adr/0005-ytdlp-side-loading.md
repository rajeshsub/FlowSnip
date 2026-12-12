Status: Accepted

# 0005. Keep yt-dlp current by side-loading its wheel

## Context

Sites change often and yt-dlp answers with a release every few weeks. A
FlowSnip whose yt-dlp is a few months old fails on downloads that the current
yt-dlp handles. Until now FlowSnip only told the user: it compared the
installed yt-dlp with the newest GitHub tag and showed a banner. A source run
could then `pip install --upgrade yt-dlp` after a click; a packaged build
could do nothing but point at the FlowSnip releases page, so installer users
stayed broken until a new FlowSnip was published and they reinstalled it.

Constraints (source in brackets; load-bearing ones marked *):

- \* Packaged builds are PyInstaller one-folder bundles with yt-dlp compiled
  into the PYZ archive; there is no pip and the install folder may not be
  writable [`installer/FlowSnip.spec`, ADR 0001].
- \* Release builds install an unpinned PyInstaller (6.22.3 in December 2026)
  on Python 3.11 [`.github/workflows/release.yml`].
- \* The update must need no click and must never leave FlowSnip unable to
  download: a bad update has to fall back to the bundled yt-dlp by itself.
- \* PyInstaller bundles only the standard-library modules its analysis saw
  imported. Measured in the spike below: `mailbox`, `wave` and `imaplib` are
  absent from a bundle that contains yt-dlp 2026.08.19.
- yt-dlp publishes a pure-Python `py3-none-any` wheel on PyPI (3.2 MB for
  2026.12.6) and PyPI's JSON API lists a SHA-256 digest for it [one real
  request to `https://pypi.org/pypi/yt-dlp/json`].
- yt-dlp finds plugins by scanning `sys.path` for `yt_dlp_plugins/` folders,
  independent of where `yt_dlp` itself was loaded from [`yt_dlp/plugins.py`].
- No new runtime dependency for the updater [project preference for a small
  dependency set].

## Options

| Option | Fits when | Cost now | Extension path | Trade-off |
|---|---|---|---|---|
| a. Side-load: download the wheel, verify, unpack into the user's data folder, put it first on `sys.path` | Installer users must get fixes without reinstalling | One stdlib-only module, one ADR, a frozen-import spike | Same mechanism could carry the PO token plugin later | FlowSnip runs code that no FlowSnip release was tested with; the bundled Python and its stdlib subset stay fixed |
| b. Source runs only, via pip (previous behaviour) | Almost all users run from source | None | - | Installer users stay broken between FlowSnip releases; needs a click |
| c. Automated FlowSnip releases whenever yt-dlp releases | Every shipped combination must be built and tested in CI | A scheduled workflow, signing on every run (ADR 0002), an app self-updater or a reinstall per yt-dlp release | Full app auto-update | A full installer download per yt-dlp release (the PO token server alone is about 93 MB, ADR 0004); without a self-updater it is still a manual reinstall |

## Decision

Option a, implemented in `flowsnip/ytdlp_update.py` (standard library only):

- `update()` asks PyPI's JSON API for the latest release, picks the
  `py3-none-any` wheel (not yanked, HTTPS URL, with a SHA-256 digest),
  downloads it with a 50 MB cap, a 15 s socket timeout and a 180 s overall
  limit, and compares its SHA-256 with the digest from the JSON. Redirects
  that leave HTTPS are refused. Requests carry `User-Agent: FlowSnip` and
  nothing else about the user.
- Only `yt_dlp/` and `*.dist-info/` are unpacked. Any entry with an absolute
  path, a `..` part, a backslash, a drive letter or a symlink rejects the
  whole wheel.
- Installation is atomic: the wheel is unpacked into a staging folder inside
  the data folder, each file is flushed to disk, a completion marker is
  written last, and the folder is renamed to `<data folder>/<version>`.
  `activate()` ignores staging folders and any version folder without the
  marker.
- `activate()` runs at start, before anything imports `yt_dlp`. It reads the
  bundled version without importing the package, takes the newest complete
  copy that is strictly newer, inserts it at `sys.path[0]` and proves it by
  importing `yt_dlp.version` and checking both the version and that the
  module came from that folder. On any failure it removes the path entry,
  purges `yt_dlp*` from `sys.modules`, quarantines the copy (deletes it and
  leaves a `<version>.bad` marker so it is neither tried nor downloaded
  again) and tries the next newest copy, ending at the bundled one.
- A copy that is not newer than the bundled yt-dlp is never used and is
  deleted, so installing a newer FlowSnip can only move yt-dlp forward.
- A release whose `requires_python` is above the running Python is not
  downloaded.
- If `yt_dlp` is already imported when an update lands, the running session
  keeps its copy and the new one is used from the next start.
- The two newest usable copies are kept (one to fall back on), plus the one
  in use by the running process.

Data folder: `$XDG_DATA_HOME/flowsnip/yt-dlp` (default `~/.local/share`) on
Linux, `~/Library/Application Support/FlowSnip/yt-dlp` on macOS,
`%LOCALAPPDATA%\FlowSnip\yt-dlp` on Windows.

What the frozen-import spike proved (Linux x86-64, Python 3.11.15,
PyInstaller 6.22.3, one-folder build, yt-dlp 2026.08.19 and the bgutil plugin
bundled as in the real spec):

- PyInstaller 6 serves the PYZ archive through a `sys.path` hook for its
  `_internal` folder, not a `sys.meta_path` finder, so a folder inserted at
  `sys.path[0]` wins for `yt_dlp` and for every submodule. The side-loaded
  2026.12.06 was loaded by `SourceFileLoader` from the data folder; no spec
  change was needed.
- The bundled version can be read from the archive without importing yt-dlp.
- The bundled `yt_dlp_plugins/` was still found: the side-loaded yt-dlp
  registered the `BgUtilHTTP` provider.
- A doctored newer copy that imports `mailbox` (absent from the bundle)
  failed its import proof, was quarantined, and the next copy was activated
  in the same start.

What side-loading updates, and what it does not:

| Component | Updated by side-loading? |
|---|---|
| yt-dlp itself: extractors, downloader, post-processor logic | Yes |
| EJS solver scripts (`remote_components: ["ejs:github"]`) | Yes, indirectly: each yt-dlp names the script version and hashes it expects and fetches that from the yt-dlp/ejs GitHub release at run time. FlowSnip does not bundle the `yt-dlp-ejs` package |
| bgutil PO token plugin and server (pinned 2.0.2, ADR 0004) | No |
| Python runtime and the bundled subset of its standard library | No |
| ffmpeg, the user's Node.js or Deno | No |
| Other optional yt-dlp dependencies | No: whatever a FlowSnip build contains stays as built |
| FlowSnip's own code that calls yt-dlp | No |

## Consequences

- Installer users get yt-dlp fixes within one update check, with no click
  and no reinstall. Source runs use the same path; pip is no longer invoked.
- FlowSnip now runs yt-dlp versions that no FlowSnip release was tested
  with. A yt-dlp that changes an API FlowSnip uses, or one the pinned bgutil
  plugin no longer fits, can break downloads even though it imports cleanly.
  The import proof does not catch that. The only remedies are deleting the
  data folder or a FlowSnip release with a fix; there is no automatic
  rollback after a successful import.
- A newer yt-dlp may import a standard-library module the bundle lacks. If
  the import happens at package import time the copy is quarantined and the
  bundled yt-dlp is used. If it happens later, for example inside one lazily
  loaded extractor, that code path fails at use and nothing falls back.
- When yt-dlp raises its minimum Python above the bundled 3.11, packaged
  builds stop receiving updates until FlowSnip ships a newer Python. They
  keep working on the last compatible copy.
- Integrity rests on TLS to pypi.org. The digest comes from the same origin
  as the wheel, so it catches corruption and a tampered file host, not a
  compromised PyPI account or index. Signatures and attestations are not
  checked.
- Code is executed from a user-writable folder. Anything able to write there
  already runs as the user, but tools that expect a signed application to
  run only signed code may object, and a locked-down machine may forbid it.
- About 16 MB of disk per kept copy, at most three copies.
- Each update check contacts pypi.org; an update also contacts
  files.pythonhosted.org. Checks to the GitHub API for yt-dlp tags stop.
- The first import of a new copy compiles about 1,000 modules to bytecode
  once; later starts reuse the cache next to the sources.
- Not proven: Windows and macOS packaged builds (same PyInstaller import
  mechanism, but untested), certificate verification by `urllib` inside the
  macOS bundle, a full FlowSnip installer build, and a real download through
  a side-loaded copy in a packaged build.

## Revisit when

- yt-dlp's `requires_python` exceeds the Python used for release builds.
- A PyInstaller release changes how the archive is searched (a return to a
  `sys.meta_path` finder would make the bundled copy win; activation would
  then quarantine every update and report it as failed).
- A side-loaded release breaks FlowSnip at run time in the field: add a
  post-download smoke test or a "last known good" rollback.
- Missing standard-library modules cause quarantines in practice: collect
  the whole standard library in the spec.
- The bgutil plugin needs to move with yt-dlp: side-load it the same way.
- yt-dlp stops publishing a pure-Python wheel, or PyPI changes its JSON API.
- FlowSnip gains its own auto-update; option c then becomes cheap.
