#!/bin/zsh
# Hourly archive of the live LIS session (Phase 1, D-23, D-34.1).
#
# launchd runs this once an hour (see scripts/install_hourly_archive.py). It sends one
# conditional GET per live-session file, archives every new version to data/raw/, validates it
# and loads it into bronze. Most hours every file answers 304 Not Modified and nothing is written
# except one manifest line per file.
#
# Why it runs on this Mac for now: the D-04 bucket does not exist yet, and every hour that is not
# archived is lost for good (LIS overwrites its files in place). Phase 5 moves the job to CI.
set -u
REPO="${0:A:h:h}"            # this script's folder's parent: the repository root
cd "$REPO" || exit 1
LOG_DIR="$REPO/data/_local/logs/hourly"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/$(date -u +%Y%m%d).log"

# --frozen: never change uv.lock from a background job; use exactly the locked packages.
uv run --frozen python -m ingest.run --live >>"$LOG" 2>&1
code=$?
print "$(date -u +%Y-%m-%dT%H:%M:%SZ) exit=$code" >>"$LOG_DIR/exits.log"
if (( code != 0 )); then
  # A failed hour may be lost for good (exit 3: nothing was fetched), so say so on screen.
  # Exit 2 (a contract failure) loses nothing: the file was archived before it was checked.
  osascript -e "display notification \"ingest.run exited $code; see data/_local/logs/hourly\" with title \"Bill Odds hourly archive\"" 2>/dev/null
fi
exit $code
