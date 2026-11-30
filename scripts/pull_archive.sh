#!/bin/sh
# Nightly pull of the VPS's kept data to this Mac (run by launchd; see the plist in the PR body).
# The VPS only holds a window (raw ticks 3 days, the rest 60); this copy is the long-term archive.
# Never deletes ticks or order books here. Database dumps keep the newest 30.
# A night the Mac sleeps through is caught up the next night (rsync copies whatever is new).
set -eu
HOST=${TRADEHUB_VPS:-vps-deploy}          # ssh alias from ~/.ssh/config
DEST=${TRADEHUB_ARCHIVE:-$HOME/Documents/Projects.nosync/tradehub-archive}
CACHE=/opt/stack/volumes/tradehub-cache
pull() { rsync -a --partial -e "ssh -o BatchMode=yes -o ConnectTimeout=20" "$@"; }

mkdir -p "$DEST/ticks" "$DEST/hubdb-backups"
pull "$HOST:$CACHE/ticks/kalshi_top" "$HOST:$CACHE/ticks/hl" "$HOST:$CACHE/ticks/rtt" "$DEST/ticks/"
pull "$HOST:$CACHE/orderbooks" "$DEST/"
pull "$HOST:/home/deploy/hubdb-backups/" "$DEST/hubdb-backups/"
ls -t "$DEST"/hubdb-backups/hubdb-*.dump 2>/dev/null | tail -n +31 | xargs rm -f
echo "$(date -u +%FT%TZ) ok $(du -sh "$DEST" | cut -f1)"
