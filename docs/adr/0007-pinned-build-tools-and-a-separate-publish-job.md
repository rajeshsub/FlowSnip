Status: Accepted

# 0007. Pin what a release is built from, and publish from a separate job

## Context

A release is more than FlowSnip's own code: it ships ffmpeg and ffprobe, a
Python runtime and the PO token server (ADR 0004), and is put together by
PyInstaller, appimagetool and NSIS. The Python packages are locked with
digests in `uv.lock`. The rest came from addresses that serve whatever is
newest, so two builds of one tag could differ, and nothing would say so.

Constraints (source in brackets):

- The installers carry no publisher signature [ADR 0006], so nothing later in
  the chain would catch a changed tool.
- One maintainer: upkeep has to be a few lines, now and then [maintainer].
- ffmpeg reads files from any site, so an old one is a risk of its own. A pin
  stops it from changing, and also from improving.
- python.org makes Windows and macOS installers of a Python version only while
  it gets bug fixes, about two years, and `setup-python` installs those.
- Packages that need no install step: only `canvas` needs its native addon in
  the built server [`hasInstallScript` in the lockfile].

## Options

| Option | Fits when | Cost now | Trade-off |
|---|---|---|---|
| a. One address and one SHA-256 per tool, kept in one script | Few tools, one maintainer | One script | Pins have to be moved by hand |
| b. Mirror every tool in a release of this repository | Upstream deletes files | Storage and a copy step | The same pins, and more to maintain |
| c. Build ffmpeg in CI | Full control is worth it | Long builds on three systems | Far more upkeep than the app itself |

## Decision

Option a.

- `installer/fetch_tools.py` holds the address and SHA-256 of ffmpeg for each
  system, of appimagetool and of the prebuilt `canvas` addon. A file that
  differs stops the build.
- Linux and Windows take BtbN's builds, macOS takes FFmpegBin's: all built in
  public on GitHub, at addresses that name one version.
- An ffmpeg pin is good for 120 days. The weekly audit fails from day 91, and
  a release from day 121, until a newer one is pinned.
- PyInstaller is a locked dependency group (`build`), and the release jobs
  install without the development group. uv, NSIS and what builds the package
  (hatchling) are fixed to a version, without a digest here: PyPI doesn't let a
  published version change, and Chocolatey checks its own digests.
- Python and Node are fixed to a minor version only. `setup-python` and
  `setup-node` pick the newest patch, so that security fixes arrive by
  themselves. The runner images and apt packages are GitHub's and Ubuntu's.
- The server's npm packages come from
  `installer/bgutil-server.package-lock.json`, and no package's install script
  runs. This replaces the build-time `npm audit fix` of ADR 0004's amendment:
  the same fixes, made once, reviewed and committed.
- Installers ship Python 3.14: it gets installers for every system until late
  2027, and every locked package has a build for it. The tests run on it too.
  FlowSnip still runs from source on 3.11.
- Jobs that build can only read the repository. One last job, which runs when a
  version tag is pushed and executes nothing from the repository, can write. It also has GitHub
  attest which commit and workflow built each installer.
- The release workflow can be started by hand to build all three installers
  without publishing.

## Consequences

- A release needs a fresh ffmpeg pin if the last one is over 120 days old.
  That is the intent: nothing else reports the age of a bundled program.
- The Linux AppImage grows from 129 to about 197 MB, because BtbN's builds
  contain more codecs.
- `gh attestation verify` proves where an installer was built. It does not
  remove the first-launch warnings on Windows and macOS.
- Python needs moving again when 3.14 stops getting installers, in late 2027.
- ADR 0005 described Python 3.11 in packaged builds. Its rules are unchanged;
  yt-dlp's `requires_python` is now compared with 3.14.

## Amendment, 2027-01-02

The Linux app is built on `ubuntu-24.04`, not `ubuntu-latest`. An app runs only
where glibc is at least as new as on the system it was built on, and
`ubuntu-latest` had moved to 26.04, which left out Ubuntu 24.04 and Debian 13.
Move it on when GitHub retires that image, and change the systems named in the
README with it.

GitHub's images hold their own Python, and that one's was a patch release behind.
The build asks for the newest 3.14 instead (`check-latest`).
