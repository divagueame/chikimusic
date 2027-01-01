# ChikiMusic

A small music manager. A from-scratch rebuild of `musik`.

## Get it

Download it from the [releases](https://github.com/divagueame/chikimusic/releases); nothing else has to be installed.

- **Windows:** unpack `ChikiMusic-windows-x64.zip` and open `ChikiMusic.exe`. It is not signed: "More info", "Run anyway".
- **Mac with an Apple processor:** open `ChikiMusic-mac-arm64.dmg` and drag ChikiMusic to Applications. The first
  time, macOS refuses: System Settings, Privacy & Security, "Open Anyway".

It says when there is a newer version, and "Update" installs it. If the newest release has no Mac file yet, it comes
later: take the one before.

## Use at your own risk

Shared for educational purposes. The software is provided as is, with no warranty:
use it at your own risk, and change it as you like ([MIT licence](LICENSE)).
You are responsible for what you download and for following the laws and terms
that apply to you. Bundled tools and libraries keep their own licences.

## Goal

Find albums, download them, tag them properly and keep them on my phone,
without ever losing a file by accident.

## Why rebuild

`musik` works, but it is one large file with no tests. Screens, network and file
handling are mixed, and uploading can delete music that never reached the phone.

## Features

- Search an artist (or an album or a song: its artist comes up), see albums, pick the right YouTube playlist, download
- Search playlists by name, or download a list of `Artist - Album` lines
- Tag tracks: artist, album, title, track number, cover
- Manage the phone (VLC iOS over WiFi): upload, download, list duplicates, export list (no delete over WiFi)
- Track in a database what was downloaded, what is missing or failed, and in which quality

## Principles

- Never delete a source before the copy is verified
- Destructive actions show a preview; nothing is preselected
- UI-free core: the window, the terminal screens and the commands all use it
- Metadata, sources, covers and devices are replaceable modules
- The phone holds the master copy; the Mac is staging plus the database

## Stack

Python, yt-dlp, mutagen, SQLite, Textual (TUI).

## Status

Search, download, library and phone commands work (levels L0-L7). There is also a TUI (L8).
The phone cannot be told to delete files; do that in the VLC app.

- [Requirements and risks](docs/requirements.md)
- [Naming rules and database](docs/design.md)
- [Task plan and agent rules](docs/plan.md)

## Run

```sh
uv sync
uv run megam config     # show the settings in use
uv run megam search artist "radiohead"
uv run megam search albums "Radiohead"   # tracks and length per album; one lookup each
uv run megam get album "Radiohead" "In Rainbows"            # lists playlists, you choose
uv run megam get album "Radiohead" "In Rainbows" --pick 1
uv run megam get list albums.txt        # `Artist - Album` lines; each song taken where close enough
uv run megam get playlist "some name"   # then --pick 1,3
uv run megam import ~/old/music         # preview; --apply copies, originals stay
uv run megam install-app                # macOS: open ChikiMusic from Spotlight
uv run megam scan
uv run megam titles                     # preview removing "-1" from titles; --apply renames
uv run megam suspects                   # albums holding the same songs: likely wrong downloads
uv run megam gui                        # ChikiMusic, the window: search, download, discover, library
                                           # albums not finished when you close it resume next time
                                           # pauses for 30 min by itself if YouTube refuses
uv run megam tui                        # Get (offers to copy to the phone), Library, Jobs; Escape cancels
uv run megam status
uv run megam get album "Artist" "Title" --again   # also tracks already on the phone
uv run megam get album "Artist" "Title" --quality small   # or: quality = "small" in the config
uv run megam phone sync                 # needs phone_host
uv run megam phone export
uv run megam phone upload "Artist" "Album"     # preview; --apply, --keep
uv run megam phone upload --all --apply         # everything on the Mac
uv run megam get list albums.txt --again        # also albums the phone already has
uv run megam phone download "Artist" "Album"   # preview; --apply
uv run megam phone duplicates
uv run pytest -q
```

Settings also has five colour themes: Violet, Ocean, Forest, Sunset and Paper (always light); one
whose colours come from the cover of what is playing; and a custom one: two colours of your choice
and a picture of yours in the background, blurred and veiled as much as you like. Appearance, also there,
chooses light or dark, whatever the theme (Paper stays light).

The window speaks English, Spanish, German, French, Italian and Ukrainian: the computer's language,
or the one chosen in Settings. A new one is a file in `gui/texts/` and a line in `gui/i18n.py`.

Library is for listening: the albums on this computer, with covers (from Deezer where the files have none of their own), and above them a line of artists to show
only one's albums. Click one for its songs (with its cover and a Play button), ▶ to play it. Three icons in
the play bar switch between the bar alone, the column beside the Library and the whole window. Three things are off until chosen in Settings. On a
wide window, a column beside the albums can hold the player and the songs of the album you click ("Album
details" opens its full list, where songs can be fixed). And there can be favourites: a heart on a song
makes it a favourite (the play bar has one too): the favourites are the first album of the Library, the last
one added on top, and play like any other. A heart on an album keeps it before the others. Both are kept
next to the database, on this computer only. And there can be playlists: a + beside each song and album
puts it in one, and a Playlists tab holds them with the favourites, to play, rename, delete and reorder
(drag a song by its handle, or use the arrow keys on it). They too are kept on this computer only, and
deleting a list leaves its songs where they are. The artists' photos are asked of Deezer once and kept next to
the database; without one, a cover of theirs is shown.
Phone is for moving music: it shows the computer on one side and the phone on the other and
says first what has not reached the phone yet. Sent files leave this computer, each after its copy is
checked (a setting), so Library then holds only what was not sent. A play bar at the bottom plays an album (Space or P pauses;
on the Mac and Windows, elsewhere your usual player opens). Its first button switches between
repeat all, repeat one and shuffle, and there is a volume slider (on the Mac the song restarts from the same
point when you let go of it). On the Mac and Windows the bar is there as soon as the app opens, paused on the
last song where you left it, or on one picked by chance if there is none (closing the bar with its cross forgets
the song). A long silence at the end of a file is skipped. Click the progress line to jump, or the
rest of the bar for the song list, which slides up over the screen (Esc closes it). The small cover in the bar
gives what is playing the whole window: a large cover and the controls, with the album's songs beside them,
in two columns when there is room (Esc closes it). Covers
come from the music files; a copy is kept next to the database for after they move.

"New from your artists", on the first screen, lists what the artists you have released in the last year
and you lack, newest first; the number is how many you have not seen. ChikiMusic asks Deezer for it once
a day when it opens. Old catalogues put online again and new editions of albums you have are left out.

The tabs follow the music: Search, Downloads, Library, Phone. Discover, for artists like those you
have, starts from the first screen. The last album removed from Downloads can be brought back there,
until you close the window.

Closing the window loses nothing: downloads carry on when it opens again, and a copy that was cut
short (also by the phone going away) when the phone is back. Phone says so, and can forget it.
Albums chosen in Phone during a copy, or downloaded meanwhile, follow it.
Without internet or with a full disk, downloads wait and carry on by themselves. While it downloads or copies
the computer does not go to sleep by itself (the screen may, and closing the lid still does it).
Albums say how many songs they lack; their song list has a button to look for all of them.
Library starts with what each device holds: artists, albums, songs and size (the phone as it was last
read). It tells how many albums are incomplete, on the phone too. "Complete all" looks for all their
missing songs; "Stop all" in Downloads ends it. "Show them" lists them by the share missing:
look for the missing songs of all those shown or selected, or remove them from this computer. What was
removed last can be brought back until ChikiMusic starts again; before that, it still takes up space.
The phone's files are deleted in VLC. On Phone, albums it already has can leave the computer too,
after checking that the phone still has them.

A song the playlist lacks is taken from a video of its own: the one that is surely right, or else the
likeliest, on the artist's channel or of about the same length. One that YouTube does not have is left
out: the album says which, its song list can look for it again, and pressing it shows the videos there are.
You are asked only when more than half of an album is missing, a search gives nothing at all or a download
fails. Then press "Albums to fix" in Downloads. It opens the first album that needs you, with those
songs at the top and the best video found for each: listen to it in the browser, use it, see other
videos, or do without the song, which then no longer counts as missing. "Next album to fix" goes on.
How each missing song was resolved, by you or by itself, is written to `megam.choices.jsonl` next to the
database, with the videos offered: to find better rules from. It never leaves the computer.
Folders the music has left are removed when the window opens. Settings can open the music folder, and choose another.

Keys: arrows move, Space selects, Enter opens or plays, Esc goes back, / searches, P pauses (so does
Space, except on what it selects, and on a button while the song in the bar has not been played yet), Delete
removes a download, Ctrl or ⌘ with Enter presses the main button.

In the window: a song that turned out wrong can be swapped for another video (R in the
song list, also reached from Library). Settings can copy each album to the phone as it
finishes; leave that off until the old music is gone from the phone, or it gets doubles.

Settings are read from `~/.config/megam/config.toml` (or the file named by
`MEGAM_CONFIG`). Each can be overridden by an environment variable `MEGAM_<NAME>`:

```toml
library_dir = "~/Music/megam"
db_path = "~/.local/share/megam/megam.db"
phone_host = "192.168.1.10"
contact = "you@example.com"   # sent to MusicBrainz
```

## Rebuilding the phone library

1. `megam phone sync`, then `megam phone export albums.txt`.
2. `megam get list albums.txt --again --quality small > rebuild.log`. Run it again to
   continue; what is already on the Mac is skipped. Albums without an exact playlist are
   listed in the log: get those one at a time with `get album`.
   Before the next step, `megam missing albums.txt` shows what is not downloaded yet.
3. Delete the music in VLC on the phone (this cannot be undone), then `megam phone sync`.
4. `megam phone upload --all --apply`, with VLC open. Each Mac file goes once its copy is
   verified. It takes hours for thousands of files; run it again to continue.

In the window, the copy buttons say how much they move. While a song plays, click the progress
bar to jump, or anywhere else on the bottom bar to see the album's songs.

## Releases

They make themselves. When something is merged into `main`, `.github/workflows/release.yml` reads the
commits since the last release: with a `feat:` it is 0.2.0 after 0.1.9, with only a `fix:` it is 0.1.10,
and with neither there is no release. It tests and builds the apps, and publishes them with those commits
as notes. Windows comes first; the Mac app is added when GitHub has a Mac free. If one fails, open the run in
Actions and choose "Re-run failed jobs", or leave it: the next merge releases it all.
Nobody writes the version number: from the source it is `0.dev0`.

YouTube changes often, and a handed-out app keeps the yt-dlp it was built with. Dependabot proposes each new
one as a pull request (`.github/dependabot.yml`). When the tests pass on both systems it is merged and released
by itself (`merge-yt-dlp` in `.github/workflows/tests.yml`); when they fail it stays open.

The packaged app looks once a day for a newer release and says so on its first screen. "Update" downloads it,
checks it against GitHub's SHA-256 and starts it once to see that it works; then ChikiMusic closes, is
replaced and opens again, or waits for "Restart now" while music plays, songs download or a copy runs. Where it
may not replace itself, such as on the disk image, the button opens the download page.
`packaging/try_update.py` tries this with a built app.

## A Mac app to hand out

`packaging/build-mac.sh` makes `packaging/dist/ChikiMusic-mac-<processor>.dmg` with Python,
ffmpeg and Deno inside. It runs on macOS 12 or later with the same kind of processor as the
Mac that built it. It is not signed with an Apple developer account, so the first start needs
System Settings, Privacy & Security, "Open Anyway". YouTube changes often: build again after
`uv lock --upgrade-package yt-dlp` and hand out the new one.

Check a build: `"packaging/dist/ChikiMusic.app/Contents/MacOS/ChikiMusic" --selftest`
(downloads one short video).

For Windows, run `packaging/build-windows.ps1` on a Windows computer. It gives a zip: unpack it and open
`ChikiMusic.exe`. It is not signed either, so Windows asks: "More info", "Run anyway". There
the log is in `%LOCALAPPDATA%\ChikiMusic`.
