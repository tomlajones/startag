#!/bin/bash
#
# Installs StarTag as a Finder Quick Action for the current user.
#
#     ./install.sh              install or update
#     ./install.sh --uninstall  remove

set -euo pipefail

SOURCE="$(cd -- "$(dirname -- "$0")" && pwd)/StarTag.workflow"
SERVICES="$HOME/Library/Services"
DEST="$SERVICES/StarTag.workflow"
PREFS="$HOME/Library/Application Support/StarTag"

remove_existing() {
    # Only ever delete something that is actually a StarTag bundle.
    if [ -e "$DEST" ]; then
        if [ ! -f "$DEST/Contents/Resources/startag.py" ]; then
            echo "error: $DEST exists but is not a StarTag bundle." >&2
            echo "Move it aside yourself and run this again." >&2
            exit 1
        fi
        rm -rf "$DEST"
    fi
}

refresh_services() {
    # Ask the services system to notice the change. Harmless if it is not
    # there; the Quick Action shows up after a relaunch either way.
    /System/Library/CoreServices/pbs -flush >/dev/null 2>&1 || true
}

if [ "${1:-}" = "--uninstall" ]; then
    remove_existing
    refresh_services
    echo "StarTag removed."
    echo "Your preferences are still at $PREFS if you reinstall later."
    echo "Finder tags already written to your photos are untouched."
    exit 0
fi

if [ ! -d "$SOURCE" ]; then
    echo "error: StarTag.workflow not found next to this script." >&2
    exit 1
fi

if [ ! -f "$SOURCE/Contents/Resources/startag.py" ]; then
    echo "error: the bundle is incomplete, startag.py is missing." >&2
    exit 1
fi

mkdir -p "$SERVICES"
remove_existing
cp -R "$SOURCE" "$DEST"

# A bundle downloaded from the internet arrives quarantined, and macOS will
# refuse to run the script inside it. Clearing the flag on a copy the user has
# chosen to install is the same consent Finder's own dialog asks for.
xattr -dr com.apple.quarantine "$DEST" 2>/dev/null || true

chmod +x "$DEST/Contents/Resources/startag.py"

refresh_services

echo "StarTag installed to $DEST"
echo
echo "Select JPEGs in Finder, right-click, and choose Quick Actions > Tag by Star Rating."
echo "If it is not listed, enable it in System Settings > General >"
echo "Login Items & Extensions > Finder extensions."
echo
echo "See what it would do before letting it write anything:"
echo "  /usr/bin/python3 \"$DEST/Contents/Resources/startag.py\" --report ~/Pictures/*.JPG"
