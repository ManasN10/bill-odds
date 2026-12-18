"""Install, remove or inspect the hourly archive job on this Mac (Phase 1, D-34.1).

    uv run python scripts/install_hourly_archive.py --install
    uv run python scripts/install_hourly_archive.py --status
    uv run python scripts/install_hourly_archive.py --uninstall

launchd is macOS's job scheduler. A "launch agent" is a small XML file (a plist) in
~/Library/LaunchAgents that says what to run and when; launchd runs it while the owner is logged
in. This script writes that plist with absolute paths for this checkout, so no machine-specific
path is ever committed, and loads it.

Schedule: minute 7 of every hour (off the top of the hour, when many crawlers hit servers at
once). If the Mac is asleep at that minute, launchd runs the job once on wake, not once per missed
hour, so a night's sleep costs at most the versions that came and went while it slept.
"""

from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from ingest.settings import load_yaml  # noqa: E402

SCRIPT = REPO / "scripts" / "hourly_archive.sh"
MINUTE = 7


def label() -> str:
    """Reverse-DNS job name built from the site domain in config/site.yaml."""
    domain = load_yaml("site")["site"]["domain"]  # e.g. manasniranjan.dev
    return ".".join(reversed(domain.split("."))) + ".billodds.hourly-archive"


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{label()}.plist"


def build_plist() -> dict:
    uv = shutil.which("uv")
    if uv is None:
        raise SystemExit("uv is not on PATH; install it first")
    path = os.pathsep.join([str(Path(uv).parent), "/opt/homebrew/bin", "/usr/bin", "/bin"])
    logs = REPO / "data" / "_local" / "logs" / "hourly"
    return {
        "Label": label(),
        "ProgramArguments": ["/bin/zsh", str(SCRIPT)],
        "WorkingDirectory": str(REPO),
        "EnvironmentVariables": {"PATH": path},
        "StartCalendarInterval": {"Minute": MINUTE},
        "RunAtLoad": True,
        "StandardOutPath": str(logs / "launchd.out.log"),
        "StandardErrorPath": str(logs / "launchd.err.log"),
    }


def _launchctl(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=check)


def install() -> None:
    (REPO / "data" / "_local" / "logs" / "hourly").mkdir(parents=True, exist_ok=True)
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        plistlib.dump(build_plist(), fh)
    domain = f"gui/{os.getuid()}"
    _launchctl("bootout", f"{domain}/{label()}", check=False)  # reload if already installed
    _launchctl("bootstrap", domain, str(path))
    print(f"installed {path}\nruns {SCRIPT} at minute {MINUTE} of every hour, and once now")


def uninstall() -> None:
    _launchctl("bootout", f"gui/{os.getuid()}/{label()}", check=False)
    plist_path().unlink(missing_ok=True)
    print(f"removed {plist_path()}")


def status() -> None:
    r = _launchctl("print", f"gui/{os.getuid()}/{label()}", check=False)
    if r.returncode:
        print("not installed")
        return
    keep = ("state =", "last exit code", "runs =", "path =")
    for line in r.stdout.splitlines():
        if any(k in line for k in keep):
            print(line.strip())
    exits = REPO / "data" / "_local" / "logs" / "hourly" / "exits.log"
    lines = exits.read_text().splitlines() if exits.exists() else []
    failed = [ln for ln in lines if not ln.endswith("exit=0")]
    print(f"runs logged: {len(lines)}, last: {lines[-1] if lines else 'none'}")
    print(f"failed runs: {len(failed)}" + (f", latest: {failed[-1]}" if failed else ""))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--install", action="store_true")
    g.add_argument("--uninstall", action="store_true")
    g.add_argument("--status", action="store_true")
    args = ap.parse_args()
    if args.install:
        install()
    elif args.uninstall:
        uninstall()
    else:
        status()


if __name__ == "__main__":
    main()
