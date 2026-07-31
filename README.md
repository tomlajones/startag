# StarTag

You rated your keepers on the back of the camera, thumbing through the shoot on the train home. Then you copied the folder to your Mac and all that work vanished. Finder shows you 400 identical thumbnails and not one of them remembers being a five star frame.

StarTag reads the rating that's already sitting inside your JPEGs and turns it into a Finder colour tag. Your best shots go red. Nothing else changes.

It's a macOS Quick Action, so there's no app to open and nothing running in the background.

## Install

You need macOS 11 (Big Sur) or later. Nothing to install first, no Homebrew, no exiftool. It runs on the Python that already ships with macOS.

1. Download this repository (green **Code** button, then **Download ZIP**) and unzip it.
2. Open Terminal, type `cd ` and drag the unzipped folder onto the Terminal window, then press Return.
3. Run:

   ```bash
   ./install.sh
   ```

The installer copies the Quick Action into `~/Library/Services`, clears the quarantine flag macOS puts on anything downloaded from the internet, and tells Finder to pick it up.

If StarTag doesn't show up in the right-click menu straight away, enable it in **System Settings > General > Login Items & Extensions > Finder extensions**, or just log out and back in.

To remove it later:

```bash
./install.sh --uninstall
```

Your preferences and any tags already written to your photos stay put.

## Use

Select some JPEGs in Finder, right-click, and choose **Quick Actions > Tag by Star Rating**.

Out of the box:

| In camera | In Finder |
|---|---|
| 5 stars | Red |
| 4 stars | Orange |
| 3 stars | Yellow |
| 2, 1, or unrated | left alone |

Unrated photos are never touched, so you can safely throw a whole shoot at it and only the frames you picked will light up.

Have a look before you let it write anything:

```bash
/usr/bin/python3 ~/Library/Services/StarTag.workflow/Contents/Resources/startag.py --report ~/Pictures/*.JPG
```

`--report` prints what it found and what it would do, and changes nothing.

## Changing the colours

```bash
/usr/bin/python3 ~/Library/Services/StarTag.workflow/Contents/Resources/startag.py --settings
```

That opens `~/Library/Application Support/StarTag/config.json`:

```json
{
  "map": { "5": "Red", "4": "Orange", "3": "Yellow", "2": null, "1": null },
  "on_existing": "add",
  "notify": true,
  "skip_cloud_placeholders": true
}
```

Any of Finder's seven colours works: Red, Orange, Yellow, Green, Blue, Purple, Gray. Use `null` to leave a rating untagged. You can also put any other word in there, like `"Portfolio"`, and you'll get a named tag with no colour dot.

`on_existing` decides what happens to tags a photo already has:

- `"add"` keeps everything and adds the new colour. Tags you've made yourself survive, which is the point. The trade is that a shot you re-rate from five stars down to three ends up wearing both red and yellow.
- `"replace_colors"` clears the seven built-in colours first and keeps your own named tags. Reach for this if the accumulating colours start to bother you.
- `"replace_all"` wipes the lot and writes only the new colour.

Running it twice never duplicates a tag.

## Where the rating actually lives

Cameras don't agree on this, so StarTag checks everywhere it might be, in this order:

1. `xmp:Rating` in the embedded XMP block, as an element or an attribute. This is what Fujifilm writes, and what Lightroom and Bridge write.
2. EXIF tag `0x4746`, the Windows rating field, used by various Canon, Sony and Nikon bodies.
3. `MicrosoftPhoto:Rating` and EXIF `0x4749`, both on a percentage scale.

If two of them disagree, XMP wins, because that's the one an editor most recently touched. A rating of `-1` means you rejected the shot, and that's treated as unrated.

JPEG only for now. Raw files and sidecar `.xmp` files aren't read.

## A note on cloud folders

If your photos live in Dropbox, iCloud Drive or OneDrive, most of them are probably not actually on your Mac. They look like ordinary files but they're placeholders, and opening one pulls the whole thing down. Point a batch tool at a folder like that and you can quietly start a very large download.

So StarTag checks first, skips anything that isn't already local, and tells you how many it left alone. On my own archive that's 6,419 files out of 7,413, which would have been a rather rude surprise.

Download the folder in Finder first if you want those tagged, or set `skip_cloud_placeholders` to `false` and let it pull them.

## Thanks

If you use this and something breaks, or your camera writes its ratings somewhere I haven't thought of, open an issue and tell me about it. A sample file is worth a thousand words.

## License

MIT. Do what you like with it.
