#!/usr/bin/env python3
"""
StarTag - translate a photo's embedded star rating into a macOS Finder colour tag.

Select JPEGs in Finder, right-click -> Quick Actions -> "Tag by Star Rating".
Files rated in-camera (or in Lightroom/Bridge) get a coloured Finder tag so the
keepers stand out at a glance.

Stdlib only. No exiftool, no Homebrew, works with the system /usr/bin/python3.

Usage:
    startag.py FILE...              tag the files
    startag.py --report FILE...     dry run: show what would happen, change nothing
    startag.py --settings           open the preferences file
    startag.py --help

Preferences live in config.json next to this script. Edit the "map" to change
which star rating gets which colour.

Note: Automator splits very large Finder selections into several invocations of
this script, so a 2000-file selection may produce more than one notification.
Each batch is still processed correctly.
"""

import json
import os
import plistlib
import re
import struct
import subprocess
import sys

# Preferences live outside the Quick Action bundle so reinstalling or updating
# StarTag never wipes the colours you picked.
APP_DIR = os.path.expanduser("~/Library/Application Support/StarTag")
CONFIG_PATH = os.path.join(APP_DIR, "config.json")

TAGS_XATTR = "com.apple.metadata:_kMDItemUserTags"

# Finder's colour indices, as stored in the _kMDItemUserTags binary plist.
# Each entry is the string "TagName\nIndex". Confirmed by inspecting a file
# already tagged Green in Tom's archive, which reads "Green\n2".
COLOR_INDEX = {
    "gray": 1, "grey": 1,
    "green": 2,
    "purple": 3,
    "blue": 4,
    "yellow": 5,
    "red": 6,
    "orange": 7,
}
BUILTIN_COLOR_NAMES = {"gray", "grey", "green", "purple", "blue", "yellow", "red", "orange"}

DEFAULT_CONFIG = {
    "map": {"5": "Red", "4": "Orange", "3": "Yellow", "2": None, "1": None},
    "on_existing": "add",
    "notify": True,
    # Dropbox/iCloud keep most of an archive as online-only stubs. Reading one
    # forces a full download, so by default they are skipped rather than pulled.
    # Set false to let the tool materialise them (can mean many GB of traffic).
    "skip_cloud_placeholders": True,
}

# EXIF/XMP live in the leading APP segments, so there is never a reason to read
# the whole file. Keeps a big selection on a Dropbox folder fast.
HEADER_BYTES = 256 * 1024

XMP_ID = b"http://ns.adobe.com/xap/1.0/\x00"
EXIF_ID = b"Exif\x00\x00"

RE_XMP_ELEM = re.compile(r"<xmp:Rating>\s*(-?\d+)\s*</xmp:Rating>")
RE_XMP_ATTR = re.compile(r'xmp:Rating\s*=\s*"\s*(-?\d+)\s*"')
RE_MS_ELEM = re.compile(r"<MicrosoftPhoto:Rating>\s*(\d+)\s*</MicrosoftPhoto:Rating>")
RE_MS_ATTR = re.compile(r'MicrosoftPhoto:Rating\s*=\s*"\s*(\d+)\s*"')

TAG_RATING = 0x4746
TAG_RATING_PERCENT = 0x4749


# --------------------------------------------------------------------------
# preferences
# --------------------------------------------------------------------------

def load_config():
    """Read config.json, creating it with defaults on first run."""
    if not os.path.exists(CONFIG_PATH):
        try:
            os.makedirs(APP_DIR, exist_ok=True)
            with open(CONFIG_PATH, "w") as f:
                json.dump(DEFAULT_CONFIG, f, indent=2)
                f.write("\n")
        except OSError:
            return dict(DEFAULT_CONFIG)
        return dict(DEFAULT_CONFIG)

    try:
        with open(CONFIG_PATH) as f:
            user = json.load(f)
    except (OSError, ValueError) as e:
        sys.stderr.write("StarTag: could not read %s (%s), using defaults\n" % (CONFIG_PATH, e))
        return dict(DEFAULT_CONFIG)

    cfg = dict(DEFAULT_CONFIG)
    cfg.update(user)
    if not isinstance(cfg.get("map"), dict):
        cfg["map"] = dict(DEFAULT_CONFIG["map"])
    if cfg.get("on_existing") not in ("add", "replace_colors", "replace_all"):
        cfg["on_existing"] = "add"
    return cfg


def tag_for_rating(cfg, rating):
    """Return the configured tag string for a rating, or None to leave untagged."""
    if rating is None or rating <= 0:
        return None
    name = cfg["map"].get(str(rating))
    if not name or not str(name).strip():
        return None
    return str(name).strip()


def encode_tag(name):
    """'Red' -> 'Red\\n6'. A non-colour name becomes a plain tag with no dot."""
    idx = COLOR_INDEX.get(name.lower())
    if idx is None:
        return name
    return "%s\n%d" % (name, idx)


def tag_name(entry):
    """Strip the '\\nN' colour suffix off a stored tag entry."""
    return entry.split("\n", 1)[0]


# --------------------------------------------------------------------------
# reading the rating out of a JPEG
# --------------------------------------------------------------------------

def _iter_app_segments(data):
    """Yield (marker, payload) for each APPn segment, stopping at SOS."""
    if len(data) < 4 or data[0:2] != b"\xff\xd8":
        return
    i = 2
    n = len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return
        marker = data[i + 1]
        # standalone markers carry no length
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker == 0xDA or marker == 0xD9:  # start of scan / end of image
            return
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if length < 2:
            return
        end = i + 2 + length
        if end > n:
            # segment runs past our truncated header read; nothing more to get
            return
        if 0xE0 <= marker <= 0xEF:
            yield marker, data[i + 4:end]
        i = end


def _exif_ratings(payload):
    """Pull tags 0x4746 / 0x4749 out of IFD0 and IFD1 of an EXIF APP1 payload."""
    out = {}
    tiff = payload[len(EXIF_ID):]
    if len(tiff) < 8:
        return out
    if tiff[0:2] == b"II":
        bo = "<"
    elif tiff[0:2] == b"MM":
        bo = ">"
    else:
        return out

    try:
        offset = struct.unpack(bo + "I", tiff[4:8])[0]
    except struct.error:
        return out

    for _ in range(2):  # IFD0, then IFD1
        if offset <= 0 or offset + 2 > len(tiff):
            break
        try:
            count = struct.unpack(bo + "H", tiff[offset:offset + 2])[0]
        except struct.error:
            break
        entries_end = offset + 2 + count * 12
        if entries_end + 4 > len(tiff):
            break
        for k in range(count):
            e = offset + 2 + k * 12
            tag, typ = struct.unpack(bo + "HH", tiff[e:e + 4])
            if tag in (TAG_RATING, TAG_RATING_PERCENT) and typ == 3:  # SHORT
                out[tag] = struct.unpack(bo + "H", tiff[e + 8:e + 10])[0]
        try:
            offset = struct.unpack(bo + "I", tiff[entries_end:entries_end + 4])[0]
        except struct.error:
            break
    return out


def _percent_to_stars(pct):
    if pct <= 0:
        return 0
    if pct <= 1:
        return 1
    if pct <= 25:
        return 2
    if pct <= 50:
        return 3
    if pct <= 75:
        return 4
    return 5


def is_cloud_placeholder(path):
    """True for a Dropbox/iCloud online-only stub we should not force a download of."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    if st.st_size == 0:
        return False
    return st.st_blocks * 512 < st.st_size


def read_rating(path):
    """Return 0-5, or None if the file isn't a JPEG we can read.

    Priority: XMP xmp:Rating, then EXIF 0x4746, then MicrosoftPhoto/RatingPercent.
    XMP -1 means 'rejected' and is reported as 0.
    """
    try:
        with open(path, "rb") as f:
            data = f.read(HEADER_BYTES)
    except OSError:
        return None

    if data[0:2] != b"\xff\xd8":
        return None

    xmp_rating = None
    ms_rating = None
    exif = {}

    for marker, payload in _iter_app_segments(data):
        if marker != 0xE1:
            continue
        if payload.startswith(EXIF_ID) and not exif:
            try:
                exif = _exif_ratings(payload)
            except Exception:
                exif = {}
        elif payload.startswith(XMP_ID):
            text = payload[len(XMP_ID):].decode("utf-8", "ignore")
            if xmp_rating is None:
                m = RE_XMP_ELEM.search(text) or RE_XMP_ATTR.search(text)
                if m:
                    xmp_rating = int(m.group(1))
            if ms_rating is None:
                m = RE_MS_ELEM.search(text) or RE_MS_ATTR.search(text)
                if m:
                    ms_rating = int(m.group(1))

    if xmp_rating is not None:
        return max(0, min(5, xmp_rating))
    if TAG_RATING in exif:
        return max(0, min(5, exif[TAG_RATING]))
    if ms_rating is not None:
        return _percent_to_stars(ms_rating)
    if TAG_RATING_PERCENT in exif:
        return _percent_to_stars(exif[TAG_RATING_PERCENT])
    return 0


# --------------------------------------------------------------------------
# reading and writing Finder tags
# --------------------------------------------------------------------------

def read_tags(path):
    """Current Finder tags as a list of raw entries ('Red\\n6', 'Portfolio', ...)."""
    p = subprocess.run(
        ["/usr/bin/xattr", "-p", "-x", TAGS_XATTR, path],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    if p.returncode != 0 or not p.stdout.strip():
        return []
    try:
        raw = bytes.fromhex(p.stdout.decode("ascii").replace("\n", "").replace(" ", ""))
        tags = plistlib.loads(raw)
    except Exception:
        return []
    if not isinstance(tags, list):
        return []
    return [t for t in tags if isinstance(t, str)]


def write_tags(path, tags):
    raw = plistlib.dumps(tags, fmt=plistlib.FMT_BINARY)
    p = subprocess.run(
        ["/usr/bin/xattr", "-w", "-x", TAGS_XATTR, raw.hex(), path],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    if p.returncode != 0:
        raise OSError(p.stderr.decode("utf-8", "ignore").strip() or "xattr write failed")


def merge_tags(existing, new_tag, mode):
    """Work out the new tag list. Returns None when nothing needs writing.

    add            - append new_tag, keep everything else (the default)
    replace_colors - drop the seven built-in colours, keep custom tags
    replace_all    - the file ends up with only new_tag
    """
    if mode == "replace_all":
        wanted = [new_tag]
    elif mode == "replace_colors":
        kept = [t for t in existing if tag_name(t).lower() not in BUILTIN_COLOR_NAMES]
        wanted = kept + [new_tag]
    else:
        if any(tag_name(t).lower() == tag_name(new_tag).lower() for t in existing):
            return None  # already there, keep it idempotent
        wanted = list(existing) + [new_tag]

    if wanted == existing:
        return None
    return wanted


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------

def notify(title, message):
    def esc(s):
        return s.replace("\\", "\\\\").replace('"', '\\"')
    subprocess.run(
        ["/usr/bin/osascript", "-e",
         'display notification "%s" with title "%s"' % (esc(message), esc(title))],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def process(paths, cfg, report_only):
    tagged = unrated = skipped = cloud = failed = 0
    skip_cloud = cfg.get("skip_cloud_placeholders", True)

    for path in paths:
        label = os.path.basename(path)

        if not os.path.isfile(path):
            print("%-40s  skipped (not a file)" % label)
            skipped += 1
            continue

        if skip_cloud and is_cloud_placeholder(path):
            print("%-40s  skipped (not downloaded)" % label)
            cloud += 1
            continue

        rating = read_rating(path)
        if rating is None:
            print("%-40s  skipped (not a JPEG)" % label)
            skipped += 1
            continue

        stars = "%d*" % rating
        name = tag_for_rating(cfg, rating)
        if name is None:
            print("%-40s  %-4s -> (no tag)" % (label, stars))
            unrated += 1
            continue

        entry = encode_tag(name)
        existing = read_tags(path)
        wanted = merge_tags(existing, entry, cfg["on_existing"])

        if wanted is None:
            print("%-40s  %-4s -> %s (already set)" % (label, stars, name))
            tagged += 1
            continue

        if report_only:
            print("%-40s  %-4s -> %s (would tag)" % (label, stars, name))
            tagged += 1
            continue

        try:
            write_tags(path, wanted)
        except OSError as e:
            print("%-40s  %-4s -> FAILED: %s" % (label, stars, e))
            failed += 1
            continue

        print("%-40s  %-4s -> %s" % (label, stars, name))
        tagged += 1

    return tagged, unrated, skipped, cloud, failed


def main(argv):
    args = argv[1:]

    if "--help" in args or "-h" in args:
        print(__doc__.strip())
        return 0

    if "--settings" in args:
        load_config()  # make sure it exists
        subprocess.run(["/usr/bin/open", "-e", CONFIG_PATH])
        print("Preferences: %s" % CONFIG_PATH)
        return 0

    report_only = "--report" in args
    paths = [a for a in args if not a.startswith("--")]

    cfg = load_config()

    if not paths:
        print("Current settings")
        for stars in ("5", "4", "3", "2", "1"):
            print("  %s*  -> %s" % (stars, cfg["map"].get(stars) or "(no tag)"))
        print("  on existing tags: %s" % cfg["on_existing"])
        print("  notify: %s" % ("on" if cfg.get("notify") else "off"))
        print("  skip cloud placeholders: %s"
              % ("yes" if cfg.get("skip_cloud_placeholders", True) else "no"))
        print("\nPreferences file: %s" % CONFIG_PATH)
        print("Edit it with:     startag.py --settings")
        print("Run --help for usage.")
        return 0

    tagged, unrated, skipped, cloud, failed = process(paths, cfg, report_only)

    summary = "%d tagged, %d unrated" % (tagged, unrated)
    if cloud:
        summary += ", %d not downloaded" % cloud
    if skipped:
        summary += ", %d skipped" % skipped
    if failed:
        summary += ", %d failed" % failed
    print("\n%s" % summary)
    if cloud:
        print("Online-only files were left alone so they weren't pulled from the cloud.\n"
              "Download them in Finder first, or set skip_cloud_placeholders to false.")

    if cfg.get("notify") and not report_only:
        notify("Star Rating Tags", summary)

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
