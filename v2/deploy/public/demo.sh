#!/bin/sh
# The public demo container: fictional data made at the start, the portal in front of it, and new data every
# night from 04:00 UTC, so anything a visitor did is gone and every date is current again. The night's data is
# made in a second folder while visitors still see the old one, so the demo is only away for the few seconds the
# portal takes to start again. /data is a tmpfs, so nothing outlives the container, and when the portal stops by
# itself so does the container, and Docker starts it again (restart: always) from nothing.
set -eu

make_data() {
    rm -rf "$1"
    mkdir -p "$1"
    # Politely: the visitors come first.
    nice -n 15 python scripts/demo_data.py --data-dir "$1" --public
}

serve() {
    # No access log: visitors are the public, and nothing here needs their addresses. Each process hands over to a new
    # one after some thousands of requests, so what a flood of PDFs leaves behind in it goes too.
    OFFICESENTRY_DATA_DIR=$1 gunicorn --preload --workers 2 --threads 4 --bind "${DEMO_BIND:-0.0.0.0:8000}" \
        --max-requests 4000 --max-requests-jitter 2000 --timeout 120 "demo_visitors:app()" &
    portal=$!
}

# The demo's own day starts at 04:00 UTC, the calendar's at midnight.
demo_day() { date -u -d '4 hours ago' +%F; }
today() { date -u +%F; }

data=${DEMO_DATA:-/data}
find "$data" -mindepth 1 -delete
folder=$data/a
made=$(demo_day)
fresh=$(today)
make_data "$folder"
serve "$folder"
trap 'kill "$portal" 2>/dev/null; wait "$portal" 2>/dev/null; exit 0' TERM INT

while kill -0 "$portal" 2>/dev/null; do
    sleep "${DEMO_TICK:-60}" &
    wait $! || true
    if [ "$(demo_day)" != "$made" ]; then
        made=$(demo_day)
        fresh=$(today)
        if [ "$folder" = "$data/a" ]; then next=$data/b; else next=$data/a; fi
        # A day of visitors' PDFs leaves the portal holding memory the new data needs, more than the container has
        # for both. So its processes hand over to new ones first; pages being read are finished.
        kill -HUP "$portal" 2>/dev/null || true
        if make_data "$next"; then
            kill "$portal" 2>/dev/null || true
            wait "$portal" 2>/dev/null || true
            serve "$next"
            rm -rf "$folder"
            folder=$next
        else
            # Yesterday's demo is better than none. It tries again tomorrow.
            echo "The demo's new data couldn't be made, so it keeps the last." >&2
            rm -rf "$next"
        fi
    elif [ "$(today)" != "$fresh" ]; then
        # Midnight: "due this week" and the like are worked out once a day. Nothing here does that by
        # itself, as the demo has no worker, and the first visitor of the day shouldn't wait for it.
        fresh=$(today)
        nice -n 15 python scripts/demo_data.py --data-dir "$folder" --refresh || true
    fi
done
echo "The portal stopped." >&2
exit 1
