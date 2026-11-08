#!/bin/sh
# Non-elevated kiosk mode selector. Takes effect next time the Pi's one-shot
# Chromium kiosk starts (or after a future graphical login); no reboot needed.
set -eu
if [ "$(id -u)" -eq 0 ]; then
    echo 'Do not run this as root or sudo.' >&2
    exit 1
fi
DIR="$HOME/.config/project-iot"
FILE="$DIR/kiosk-mode"
case "${1:-status}" in
    status)
        if [ -r "$FILE" ]; then cat "$FILE"; else echo project-iot; fi
        ;;
    project-iot|home-assistant)
        mkdir -p "$DIR"
        chmod 700 "$DIR"
        umask 077
        TMP="$DIR/.kiosk-mode.$$"
        trap 'rm -f "$TMP"' EXIT HUP INT TERM
        printf '%s\n' "$1" > "$TMP"
        mv "$TMP" "$FILE"
        trap - EXIT HUP INT TERM
        printf 'Next kiosk launch: %s. No GUI process restarted.\n' "$1"
        ;;
    *)
        echo 'Usage: sh manage-kiosk-mode.sh [status|project-iot|home-assistant]' >&2
        exit 2
        ;;
esac
