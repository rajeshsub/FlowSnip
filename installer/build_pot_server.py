"""
Build the bgutil PO token server into vendor/bgutil-server (ADR 0004).

Run from the repo root (make bootstrap and the release jobs do this):
    python installer/build_pot_server.py [--audit | --refresh-lock]

Packages come from installer/bgutil-server.package-lock.json: upstream's
lockfile, with the packages that carried a known advisory moved to a patched
release (upstream pins age between its releases). Every package in it has a
digest, and no package's install script runs (ADR 0007).

--audit fails the build on high or critical npm advisories in the server's
production dependencies (release and scheduled audit jobs pass it). When it
does, or when BGUTIL_COMMIT changes, --refresh-lock writes a new lockfile to
review and commit.

Needs git, and Node.js 22.12+ with npm on PATH. The result is specific to the
OS and CPU it was built on (the canvas dependency is a native addon), so each
release job builds its own. Skips the build when the pinned commit and
lockfile are already in place.

Keep BGUTIL_VERSION equal to the bgutil-ytdlp-pot-provider pin in
pyproject.toml: the plugin and the server are released together.
"""

import hashlib
import io
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import fetch_tools

BGUTIL_REPO = "https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git"
BGUTIL_VERSION = "2.0.2"
BGUTIL_COMMIT = "26475e9d3665b972c4aeb83b4dbaafcf64b88438"

REPO_ROOT = Path(__file__).resolve().parent.parent
TARGET = REPO_ROOT / "vendor" / "bgutil-server"
STAMP = TARGET / ".commit"
LOCKFILE = REPO_ROOT / "installer" / "bgutil-server.package-lock.json"

# Python's names for an OS and a CPU, to Node's.
_NODE_OS = {"Linux": "linux", "Windows": "win32", "Darwin": "darwin"}
_NODE_CPU = {"x86_64": "x64", "AMD64": "x64", "arm64": "arm64", "aarch64": "arm64"}


def run(*args: str, cwd: Path, check: bool = True) -> str:
    """Run a command, echoing it, and return its stdout."""
    print(f"  $ {' '.join(args)}")
    tool = shutil.which(args[0])
    if tool is None:
        sys.exit(f"{args[0]} not found on PATH")
    result = subprocess.run(
        [tool, *args[1:]], cwd=cwd, check=check, stdout=subprocess.PIPE, text=True
    )
    return result.stdout.strip()


def stamp() -> str:
    """What identifies a finished build: the server's commit and our lockfile."""
    return f"{BGUTIL_COMMIT} {hashlib.sha256(LOCKFILE.read_bytes()).hexdigest()}"


def canvas_pin(system: str, machine: str) -> fetch_tools.Pin:
    """The prebuilt canvas addon for a computer, named as Python names it."""
    key = f"{_NODE_OS.get(system, system)}-{_NODE_CPU.get(machine, machine)}"
    if key not in fetch_tools.CANVAS:
        sys.exit(f"no pinned canvas build for {key} in installer/fetch_tools.py")
    return fetch_tools.CANVAS[key]


def clone(workdir: Path) -> Path:
    """Clone the pinned commit; return the checkout."""
    checkout = workdir / "bgutil"
    run(
        "git",
        "clone",
        "--quiet",
        "--depth",
        "1",
        "--branch",
        BGUTIL_VERSION,
        BGUTIL_REPO,
        str(checkout),
        cwd=workdir,
    )
    commit = run("git", "rev-parse", "HEAD", cwd=checkout)
    if commit != BGUTIL_COMMIT:
        sys.exit(
            f"bgutil tag {BGUTIL_VERSION} points at {commit}, "
            f"expected {BGUTIL_COMMIT}; refusing to build"
        )
    return checkout


def refresh_lock(workdir: Path) -> None:
    """Rewrite LOCKFILE from upstream's, with advisories fixed where possible."""
    server = clone(workdir) / "server"
    # Exits non-zero while any advisory is left, however minor; --audit is
    # what decides whether a build may go on.
    run(
        "npm",
        "audit",
        "fix",
        "--package-lock-only",
        "--ignore-scripts",
        "--no-fund",
        cwd=server,
        check=False,
    )
    shutil.copyfile(server / "package-lock.json", LOCKFILE)


def build(workdir: Path, audit: bool) -> None:
    """Leave a production build of the pinned commit in TARGET."""
    checkout = clone(workdir)
    server = checkout / "server"
    shutil.copyfile(LOCKFILE, server / "package-lock.json")
    run("npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund", cwd=server)
    addon = fetch_tools.download(canvas_pin(platform.system(), platform.machine()))
    with tarfile.open(fileobj=io.BytesIO(addon)) as archive:
        archive.extractall(server / "node_modules" / "canvas", filter="data")
    if audit:
        run("npm", "audit", "--omit=dev", "--audit-level=high", cwd=server)
    run("npx", "--no-install", "tsc", cwd=server)
    run(
        "npm",
        "prune",
        "--omit=dev",
        "--ignore-scripts",
        "--no-audit",
        "--no-fund",
        cwd=server,
    )

    if TARGET.exists():
        shutil.rmtree(TARGET)
    TARGET.mkdir(parents=True)
    # node_modules/.bin holds symlinked CLI shims the server never runs, and
    # symlinks don't survive every installer format.
    shutil.rmtree(server / "node_modules" / ".bin", ignore_errors=True)
    for name in ("build", "node_modules"):
        shutil.copytree(server / name, TARGET / name)
    shutil.copy2(server / "package.json", TARGET / "package.json")
    shutil.copy2(checkout / "LICENSE", TARGET / "LICENSE")
    STAMP.write_text(stamp() + "\n")


if __name__ == "__main__":
    audit = "--audit" in sys.argv[1:]
    if "--refresh-lock" in sys.argv[1:]:
        with tempfile.TemporaryDirectory() as workdir:
            refresh_lock(Path(workdir))
        print(f"  wrote {LOCKFILE}")
        sys.exit(0)
    if not audit and STAMP.is_file() and STAMP.read_text().strip() == stamp():
        print(f"bgutil server {BGUTIL_VERSION} already built in {TARGET}")
        sys.exit(0)
    print(f"Building bgutil server {BGUTIL_VERSION} …")
    with tempfile.TemporaryDirectory() as workdir:
        build(Path(workdir), audit)
    print(f"  wrote {TARGET}")
