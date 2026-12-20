# Task plan

Code goes in `src/megam/{domain,db,adapters,usecases,cli,tui}`; `tests/` mirrors it.
Every level ends in something testable. "Needs" lists direct prerequisites; tasks
whose needs are met can run in parallel.

Phone behaviour is recorded in [spikes.md](spikes.md). VLC cannot delete over WiFi.

## L0 Contracts (one agent)

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [x] | 0.1 | Skeleton, test runner, CLI entry | - | empty test run passes |
| [x] | 0.2 | Domain models and interfaces (metadata, source, cover, device) | 0.1 | imports, fakes work |
| [x] | 0.3 | Config and env validation, logging | 0.1 | missing setting gives a clear error |

## L1 Names and data

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [x] | 1.1 | Match key | 0.2 | case table passes |
| [x] | 1.2 | File names, collisions | 0.2 | case table passes |
| [x] | 1.3 | Filename parser | 0.2 | ambiguous cases reported |
| [x] | 1.4 | Database schema and access | 0.2 | CRUD and migration tests pass |

## L2 Search

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [x] | 2.1 | MusicBrainz adapter (rate limit, cache) | 0.2, 0.3 | tests on recorded responses |
| [x] | 2.2 | `search artist/albums` command, owned markers | 2.1, 1.1, 1.4 | `--json` output test |

## L3 Download

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [x] | 3.0 | Spike: yt-dlp playlists and formats | - | findings written in docs |
| [x] | 3.1 | Playlist candidates and scoring | 0.2, 3.0 | recorded search: correct playlist ranks first, 5 listed |
| [x] | 3.2 | Downloader: temp folder, cancel, resume | 0.2, 3.0 | fake tests and one real run |
| [x] | 3.3 | Job records | 1.4 | failures visible and retryable; playlist kept; crashed jobs end as failed |
| [x] | 3.4 | `get album` command | 1.2, 2.2, 3.1, 3.2, 3.3 | end to end with fakes |

## L4 Tags

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [x] | 4.1 | Tag writer and reader | 0.2 | tags read back for each format |
| [x] | 4.2 | Cover art chain | 0.2, 0.3 | always a cover: archive, Deezer album, artist picture, thumbnail, plain image |
| [x] | 4.3 | Track matching (pure function over `SourceTrack` from 0.2) | 0.2, 1.1 | gaps and extras flagged |
| [ ] | 4.4 | Wire tags and cover into `get album` | 3.4, 4.1, 4.2, 4.3 | one real album is correct |

## L5 Library

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [x] | 5.1 | Scan and reconcile | 1.3, 1.4, 4.1 | a second scan changes nothing |
| [x] | 5.2 | Import old folders, with preview | 1.2, 5.1 | dry run, no duplicates |
| [x] | 5.3 | `status`: owned, missing, failed, quality | 3.3, 5.1 | query tests |
| [x] | 5.4 | Batch list, playlist name search | 4.4 | skips owned albums |

## L6 Phone, read only

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [x] | 6.0 | Spike on the real phone | - | endpoints and size check documented |
| [x] | 6.1 | Fake VLC server | 6.0 | behaves as the spike found |
| [x] | 6.2 | VLC adapter: status, list, read tags | 0.2, 6.1 | contract tests |
| [ ] | 6.3 | Phone index, export list | 1.3, 1.4, 6.2 | second run reads no files |

## L7 Phone, writes

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [x] | 7.1 | Upload, verify, then delete local | 1.2, 6.3 | delete local only on exact size match; size unknown or different keeps it; a failure midway loses nothing |
| [x] | 7.2 | Download from phone | 6.3 | nothing preselected |
| [x] | 7.3 | List copies to delete by hand in VLC (no delete over WiFi) | 6.3 | copies listed; nothing changed |

Removing from the phone inside megam would need another route, such as USB file
sharing (a second device adapter). Not planned until you ask for it.

## L8 TUI

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [x] | 8.1 | Shell and job view | 3.3 | navigation test |
| [x] | 8.2 | Get flow | 8.1, 4.4 | uses the same use cases as the CLI |
| [x] | 8.3 | Phone flow | 8.1, 7.1, 7.2, 7.3 | copying asks first |

## L9 Repair and complete albums (not in the first version)

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [ ] | 9.1 | List incomplete or suspect albums | 5.3 | missing, unidentified and stand-in covers listed |
| [ ] | 9.2 | Fetch missing tracks: another playlist, else search each track | 3.4, 4.3 | a gap is filled; unsure matches are asked |
| [ ] | 9.3 | Replace a wrong or bad track | 9.2 | old file kept until the new one is verified |
| [ ] | 9.4 | Fix tags, covers and folders, with preview | 5.1, 4.2 | dry run, then fix on a sample folder |
| [ ] | 9.5 | `history`: everything ever downloaded or seen on the phone, with dates | 5.3 | removed files still listed |
| [ ] | 9.6 | Find and clean up duplicates on Mac and phone, also differently named ones | 7.3 | copies listed; removal confirmed |
| [ ] | 9.7 | Shrink the phone library: re-download at `small`, album by album, then list the old files to delete | 9.2, 9.6 | new copy verified before the old one is listed |
| [ ] | 9.8 | Find damaged files, mostly old `musik` ones: size too small for the length, audio that does not decode, no tags or cover. Reads files from the phone, so album by album | 9.1 | damaged files listed, each can be fetched again |

The database never drops a file record (removal only sets a date), so the history
is already being kept.

Songs a playlist lacks are searched one by one (window and `get list`) and, in the window,
can be picked by hand (part of 9.2), for albums still in the queue. Unfinished ones survive a restart.

Until then, `get album … --url <another playlist>` already fills missing tracks,
because owned ones are skipped. Also later: format conversion, GUI.

## Found in the check of 20 Dec 2026, not fixed

- Old phone files: VLC's `-1`, `-2` suffix ended up in track titles. `megam titles`
  repairs the records (preview first); files keep their names.
- Albums holding the same songs as another of the artist: listed by `megam suspects` and
  in the Library's menu. Likely wrong playlists picked by `musik`; check by hand.
- Copying shows no progress in the TUI, only the result.
- Unticked checkboxes still show an X (Textual's style), which reads like ticked.
- `get` downloads of the same album from two processes share a partial folder.

## L10 A window, and sharing it

For a friend who does not use a terminal, on Mac or Windows. One app, double-clicked.

| Done | ID | Task | Needs | Done when |
|---|---|---|---|---|
| [x] | 10.1 | First window: search, download, open the folder, copy to VLC, settings | L7 | used once on a real album |
| [x] | 10.2 | Library screen in the window | 10.1 | same as the TUI's |
| [ ] | 10.3 | Windows: run it on a real computer | 10.1 | download works there |
| [ ] | 10.4 | Update yt-dlp from inside the app | 10.1 | a stale copy recovers by itself (a checkout can: "Update downloader"; a built app cannot yet) |
| [ ] | 10.5 | Build the Mac and Windows apps with ffmpeg included (PyInstaller, on GitHub) | 10.3, 10.4 | opens on a computer without Python |

For this Mac, `megam install-app` adds `Mega Music.app` to ~/Applications; it runs the
checkout, so it is not something to hand to anyone else.

Without paid code signing both systems warn on first start.

## Ideas, not planned

- Recommendations from Facebook: read a pasted list or the "Download your information"
  export and hand it to `get list`. No scraping or login.
- Suggestions: done, the window's Discover screen (Deezer's similar artists, seeded from
  the library).

## Rules for parallel agents

Little here is really parallel: `get album` and the CLI entry are shared by 3.4,
4.4, 5.4 and 8.2, so those run one at a time. Plan on working serially.

- Finish and freeze L0 before splitting work. Changes to models, interfaces or
  database schema go through the lead.
- One task is one module plus its tests, in its own git worktree. No edits outside its files.
- Tasks that share a file (CLI entry, `get album`) run one after another.
- Test first. No real network or phone in tests (spikes excepted). Delete only in temp folders.
- A brief contains: task ID, allowed paths, the relevant guideline, the test command.
- The lead reviews, runs the full test suite and ticks the task. At most 3-4 agents at once.

## Open decisions (defaults apply unless changed)

- Keep the original audio instead of converting to mp3.
- Phone support (L6-L7) comes before the TUI (L8).
- The MusicBrainz dumps in `musik/data/` are not used.
