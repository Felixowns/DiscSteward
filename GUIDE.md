# How to use DiscSteward on Linux

For a normal movie disc, rip it in MakeMKV and wait about 90 seconds. DiscSteward
runs in the background and sorts the files. You only open its window when it asks
for help. To install it first, see [LINUX.md](LINUX.md).

In this guide, `Movies` means the Jellyfin movie folder you gave the installer. If you
gave it a separate rip folder as well, that is the folder it watches.

## Rip a movie

1. Put the disc in a drive.
2. Open **MakeMKV** and click the drive picture to read the disc.
3. Leave the movie and the extras you want ticked. Untick anything you don't want.
4. Check that the output folder is inside the folder DiscSteward watches.
5. Click **Make MKV** and wait for it to finish.
6. Leave the files alone for about 90 seconds. A **Movie sorted** notification appears.
7. Open Jellyfin. If its library is set to notice changes, the movie shows up shortly.

If you rip straight into the library, Jellyfin may briefly show the unfinished files
under odd names.

## What you end up with

- `Elf (2003)/Elf (2003).mkv` is the movie.
- `Elf (2003)/extras/` holds extras, named like `Extra 1 (4 min)` when the disc has no
  name for them.
- `deleted scenes/`, `behind the scenes/` or `trailers/` hold extras that were
  recognised in TheDiscDb.
- `Play All (50 min)` is a joined copy of other files on the same disc. You can delete
  it if you have the separate files.

## If you see "Rip needs a look"

DiscSteward wasn't sure about something, so it moved nothing.

1. Open **DiscSteward** from the applications menu.
2. Click **Sort a movie rip for Jellyfin…** and pick the folder MakeMKV made.
3. Wait for the list. The line under the title says what it was unsure about.
4. Check **Title** and **Year**.
5. Click **Play** beside a file to see what it is.
6. Under **Goes in**, set exactly one file to **The film** and choose a folder for each
   of the others.
7. Type a name for each extra. The movie's own name can stay blank.
8. Click **Move into library**. The first time, this needs **Jellyfin movie library
   folder** set on the main window.

If you close the window without moving anything, the rip stays put until you open it
here again.

Common reasons:

- The movie is already in the library. Existing movie folders are never changed.
- Two titles are nearly the same length, such as two cuts of a film.
- The title and running time didn't match exactly one movie.
- It looks like a TV disc. Automatic sorting only handles movies.

## Name the extras yourself

After sorting, play each extra and rename its file, keeping `.mkv` on the end. You can
also move it to another extras folder.

To name extras before they move, open **Sort a movie rip for Jellyfin…** within 90
seconds of the rip finishing. That stops the automatic sort for that disc.

## Let DiscSteward do the ripping too

This is optional, and has not been tested with a physical disc on Linux yet.

1. Put the disc in and open DiscSteward.
2. Beside **Disc source**, choose the drive, such as `/dev/sr0`.
3. Tick **Disc is a movie (sort for Jellyfin)**.
4. Click **Automated rip, map & preview**.
5. When the disc ejects and the file list opens, check it and click **Move into library**.

## Undo or turn it off

```bash
discsteward-sort undo                               # put the last movie's files back
journalctl --user -u discsteward-sort -n 50         # see what it did recently
systemctl --user disable --now discsteward-sort     # turn automatic sorting off
systemctl --user enable --now discsteward-sort      # turn it back on
```

## Good to know

- It never overwrites or deletes a video.
- It needs the internet to identify a movie, and tries again about every 10 minutes if
  the lookup site is down.
- Blu-rays are untested on Linux and need a Blu-ray drive.
