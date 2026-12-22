#!/bin/zsh
# Hourly archive of the live LIS session (Phase 1, D-23, D-34.1).
#
# launchd runs this once an hour (see scripts/install_hourly_archive.py). It sends one
# conditional GET per live-session file, archives every new version to data/raw/, validates it
# and loads it into bronze. Most hours every file answers 304 Not Modified and nothing is written
# except one manifest line per file.
#
# Why it runs on this Mac for now: CI runs the pipeline once a day until Phase 5, and every hour
# that is not archived is lost for good (LIS overwrites its files in place). Phase 5 moves the
# job to CI. Each run shares its versions through the private bucket (D-04, D-52).
set -u
REPO="${0:A:h:h}"            # this script's folder's parent: the repository root
cd "$REPO" || exit 1
LOG_DIR="$REPO/data/_local/logs/hourly"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/$(date -u +%Y%m%d).log"

# R2 credentials (D-04, D-52) live outside the repo, in a file only the owner can read; launchd
# does not load the login shell's environment. Without them the job archives locally only.
ENV_FILE="${BILLODDS_ENV_FILE:-$HOME/.config/bill-odds/r2.env}"
if [[ -r "$ENV_FILE" ]]; then
  set -a; source "$ENV_FILE"; set +a
fi
synced=0
[[ -n "${R2_BUCKET:-}" ]] && synced=1

# --frozen: never change uv.lock from a background job; use exactly the locked packages.
# With the bucket: pull first, so the conditional GETs start from versions CI already archived,
# and push after, so CI sees this hour's versions (D-52).
code=0
if (( synced )); then
  uv run --frozen python -m ingest.archive_sync pull >>"$LOG" 2>&1 || code=$?
fi
uv run --frozen python -m ingest.run --live >>"$LOG" 2>&1
ingest_code=$?
(( ingest_code != 0 )) && code=$ingest_code
if (( synced )); then
  # Push even after a failed ingest: whatever was archived is kept in the bucket too.
  uv run --frozen python -m ingest.archive_sync push >>"$LOG" 2>&1 || { (( code == 0 )) && code=1; }
fi
print "$(date -u +%Y-%m-%dT%H:%M:%SZ) exit=$code" >>"$LOG_DIR/exits.log"
if (( code != 0 )); then
  # A failed hour may be lost for good (exit 3: nothing was fetched), so say so on screen.
  # Exit 2 (a contract failure) loses nothing: the file was archived before it was checked.
  osascript -e "display notification \"hourly archive exited $code; see data/_local/logs/hourly\" with title \"Bill Odds hourly archive\"" 2>/dev/null
fi
exit $code
