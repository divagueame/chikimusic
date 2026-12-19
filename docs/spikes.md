# Spike findings

## 3.0 yt-dlp (yt-dlp 2026.12.12 in the project, checked 2026-12-19)

- Playlist search: the `results?sp=EgIQAw%3D%3D&search_query=` URL with `extract_flat`
  lists playlists in about a second. Track count is not included.
- Listing one playlist (flat) takes about a second and gives each video's title,
  duration and URL. Enough to score candidates without downloading.
- Format `bestaudio[ext=m4a]/bestaudio/best` (falls back to opus) gives AAC about 128 kbps in m4a, no re-encode
  (checked on *Big Buck Bunny*).
- Progress hooks report `downloading` and `finished`. Raising inside a hook cancels.
- The video thumbnail is often WebP; `https://i.ytimg.com/vi/<id>/hqdefault.jpg` is JPEG.

- YouTube sometimes answers 403 on the media URL; a new attempt works, so downloads
  are tried 3 times.

- A video thumbnail is often a frame, not the cover, so it is a late fallback.
- Deezer's public search (`api.deezer.com/search/album`, `/artist`) needs no key and
  gives `cover_big` and `picture_big`.

## MusicBrainz

- The search server can answer 503 "busy" for minutes while lookup and browse work.
- `release?release-group=…&inc=recordings+media` returns every edition (18 for
  *In Rainbows*), with extra discs and video media in some.

## 6.0 Phone (VLC for iOS, checked 2026-12-19, 6262 files)

- `GET /libMediaVLC.xml`: 3 MB, about 2.5 s. No artist or album. One empty entry.
- Files are served at `/download/<encoded path>`; `HEAD` gives the exact
  `Content-Length` and `Range` requests work, so tags can be read without a full download.
- `POST /upload.json` (multipart, field `file`) answers `"OK"`. The file shows in the
  listing some seconds later, not at once.
- A same-name upload does not overwrite: it becomes `name-1.ext`.
- Names come back with decomposed accents (NFD).
- **There is no delete.** `/delete?id=` (used by `musik`) answers 404, and the server
  source (`VLCHTTPConnection.m`) has no delete route. Delete by hand in the VLC app.
