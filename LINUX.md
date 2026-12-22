# DiscSteward on Linux

This fork adds Linux support and Jellyfin movie sorting. The original Windows
app and its TV-episode tools still work as described in the [README](README.md).

For day-to-day use, see the step-by-step [guide](GUIDE.md).

## Install

You need MakeMKV, FFmpeg and `eject`. The desktop window also needs `python3-tk`.

```bash
sudo apt install ffmpeg eject python3-tk
linux/install.sh /path/to/jellyfin/movies /path/makemkv/rips/into
systemctl --user enable --now discsteward-sort
```

The second folder is optional if MakeMKV rips straight into the library.

## What happens after a rip

About 90 seconds after MakeMKV stops writing, the watcher:

1. ignores "play all" titles, which are other titles joined end to end;
2. takes the longest remaining title as the film;
3. finds the film's name and year from the disc title **and** running time;
4. names extras that TheDiscDb knows for this disc or another edition, matching on
   running time (three minutes or longer for other editions), and calls the rest `Extra 1 (4 min)`;
5. moves everything into `Movie (Year)/`, with extras in Jellyfin's subfolders.

If any of steps 1-3 is unsure (TV discs, two cuts of a film, remakes of similar
length), nothing moves and you get a desktop notification. If the lookup site is
unreachable, it tries again every ten minutes. It never
overwrites or deletes a video, and never adds to a film that is already there.

Only the disc title, film title and disc fingerprint are sent, to Wikidata and TheDiscDb.

## Commands

```bash
discsteward-sort plan FOLDER      # preview only
discsteward-sort sort FOLDER --library MOVIES --title "Elf" --year 2003
discsteward-sort undo             # put the last film's files back
journalctl --user -u discsteward-sort
```

`discsteward` opens the window. **Sort a movie rip for Jellyfin…** lets you play each
file, change its name or folder, and then move everything. Tick **Disc is a movie** to
open that review after an automated rip. The disc source is a drive such as `/dev/sr0`;
DVDs are read without mounting them. A Blu-ray must be mounted and its folder chosen.

## Limits

Most commercial DVDs use navigation commands that the original DVD title parser
refuses to guess at, so TV episode matching often needs subtitles or manual review.
