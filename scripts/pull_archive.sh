#!/bin/sh
# Nightly pull of the VPS's kept data to this Mac (run by launchd; see the plist in the PR body).
# The VPS only holds a window (raw ticks 3 days, the rest 60); this copy is the long-term archive.
# Never deletes ticks or order books here. Database dumps keep the newest 30.
# A night the Mac sleeps through is caught up the next night (rsync copies whatever is new).
set -u
HOST=${TRADEHUB_VPS:-vps-deploy}          # ssh alias from ~/.ssh/config
DEST=${TRADEHUB_ARCHIVE:-$HOME/tradehub-archive}  # not under ~/Documents: macOS blocks launchd jobs there
CACHE=/opt/stack/volumes/tradehub-cache
FAILED=""
# One part failing (a feed not created yet, a dropped link) must not skip the others.
pull() { rsync -a --partial -e "ssh -o BatchMode=yes -o ConnectTimeout=20" "$@" || FAILED="$FAILED ${1##*/}"; }

mkdir -p "$DEST/ticks" "$DEST/hubdb-backups"
for feed in kalshi_top hl rtt rti side50 trend; do pull "$HOST:$CACHE/ticks/$feed" "$DEST/ticks/"; done
pull "$HOST:$CACHE/orderbooks" "$DEST/"
pull "$HOST:/home/deploy/hubdb-backups/" "$DEST/hubdb-backups/"
ls -t "$DEST"/hubdb-backups/hubdb-*.dump 2>/dev/null | tail -n +31 | xargs rm -f
if [ -n "$FAILED" ]; then echo "$(date -u +%FT%TZ) FAILED:$FAILED"; exit 1; fi
echo "$(date -u +%FT%TZ) ok $(du -sh "$DEST" | cut -f1)"
