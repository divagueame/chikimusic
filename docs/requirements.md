# Requirements and risks

## Features to support

Task numbers refer to [plan.md](plan.md).

| Feature (from `musik`, plus new) | Tasks |
|---|---|
| Artist search, album list, owned markers, closest match | 2.1, 2.2 |
| Pick the right YouTube playlist (new) | 3.1, 3.4 |
| Download albums with progress, cancel, resume | 3.2-3.4 |
| Search playlists by name; batch from `Artist - Album` list; skip owned | 5.4 |
| Tags, clean track names, cover art | 4.1, 4.2, 4.4 |
| Show missing tracks (new) | 4.3, 5.3 |
| Keep a history of downloads, also of removed files (new) | 1.4 keeps it; 9.5 shows it |
| Choose download quality: best or small (new) | 3.2 |
| Say when an album was had before (new) | 5.3 |
| Fix and complete albums (new) | L9 |
| Fetch missing tracks (new) | L9 |
| Database of downloads, failures, quality (new) | 1.4, 3.3, 5.3 |
| Scan library; import old folders, including `vlc_dump/` | 5.1, 5.2 |
| Repair folders, convert formats | L9 |
| Phone status, list, export | 6.2, 6.3 |
| Upload, download | 7.1, 7.2 |
| Remove, de-duplicate | 7.3: listed only; VLC has no delete over WiFi |
| TUI | 8.1-8.3 |

## Review

| Requirement | Difficulty / risk | Guideline |
|---|---|---|
| Artist/album search | Same artist name twice; deluxe/live/remaster editions; 1 request/s limit | Store MusicBrainz IDs; user picks when ambiguous; cache responses |
| Find playlist | Wrong or partial playlist, bonus tracks, one-video albums, none at all | Score by track count and durations; show the choice; never a silent first hit |
| Download | yt-dlp breaks when YouTube changes; interrupted files | Easy upgrade; download to a temp folder, move when complete; record errors |
| Quality | Source is lossy; converting to mp3 128k (as `musik` does) loses more | Keep original audio (m4a preferred), no re-encode; record codec and bitrate |
| Tracklist match | Video titles noisy; order differs; releases of one album differ | Match by title and duration; flag unmatched tracks, don't guess |
| Cover art | Web scraping is fragile and can attach a wrong image | Every file gets one: Cover Art Archive, Deezer album, Deezer artist picture, video thumbnail, then a plain image; say when it is a stand-in |
| Phone connection | IP changes; VLC probably has to stay open (to verify); server has no password | Host in config (a `.local` name may work); clear offline state. Anyone on the LAN can delete files through VLC itself, so megam cannot guard it: share only on a trusted network and switch sharing off after use |
| Phone index | Listing has no artist/album; first tag read is slow | Read tags once, cache in the database, resumable |
| Phone upload/delete | One flat folder, so names can clash; listed size is rounded | Spike first; unique names; delete local only on exact size match, unknown size keeps it |
| Phone as master | Losing the phone loses the music | Database keeps source URLs for re-download; this is not a backup |
| Import old files | Missing or wrong tags | Unknown stays "unidentified"; nothing moves without a preview |
| Database | Drifts from reality | Disk and phone decide what exists; `scan` reconciles |
| Secrets | `musik` has a Last.fm key committed to git | Environment variables only; revoke that key |

## Problems in `musik` not to carry over

- **Data loss:** upload deletes the whole local album folder even if uploads failed,
  including files skipped for missing tags or cover (`buildSyncOps`).
- "Download from phone" preselects every album, so Enter downloads the whole library.
- Three different parsers of the phone listing, so screens can disagree.
- Phone files are looked up by display name, so equal names can hit the wrong file.
- The first YouTube result is taken without checking.
- Phone address, API key and email are hardcoded.
