# Naming rules and database

## Naming and identity

1. **Identity comes from IDs** (MusicBrainz ID, else database id). Never from a folder or file name.
2. Keep three values apart: **display name** (original spelling), **match key**
   (comparison only) and **file name** (generated; not parsed back when the database knows the file).
3. Match key: Unicode normalize, casefold, remove Latin accents only (keep, for example,
   Japanese marks), `&` becomes `and`, apostrophes are dropped, other punctuation becomes a space, collapse spaces.
   If the result is empty (artist `!!!`), use the casefolded original.
4. Edition words (`Live`, `Deluxe`, `Remastered`) stay in the key. Editions never merge.
5. Equal keys with different IDs, or without IDs, are only a candidate: ask, don't merge.
6. Mac path: `Artist/Album (Year)/01 - Title.m4a`; multi-disc `1-01`.
   Compilations go under `Various Artists`.
7. Sanitize `/ \ : * ? " < > |`, control characters, leading and trailing dots and spaces.
   Normalize to NFC (the phone listing has decomposed accents).
   At most 200 bytes per name, keeping the extension.
8. Phone name (flat folder): `Artist - Album - 01 - Title.ext`.
9. On a collision (case-insensitive), add a short id: `[a1b2]`, a hash of a stable value,
   never random. Never overwrite. A file already recorded is never renamed by a scan.
10. Reading unknown files: tags first, then `Artist - Album - NN - Title`, else unidentified.
    If ` - ` allows more than one split, it is ambiguous: ask.
11. Every naming bug gets a case in one shared test table.

## Database

SQLite through the standard library, no ORM.

| Table | Columns (`?` = optional) |
|---|---|
| `artist` | id, mbid?, name, match_key |
| `album` | id, artist_id, mbid?, title, year, type, match_key |
| `track` | id, album_id, disc, number, title, duration |
| `file` | id, track_id?, location (mac/phone), path, size, codec, bitrate, source_url, downloaded_at, verified_at, deleted_at |
| `job` | id, kind, album_id?, state (pending/running/done/failed), error, created_at, source_url (playlist), pid |

- Downloaded means the track has a live file, missing means it has none, failed is
  recorded in `job`. No duplicate status flags.
- `(location, path)` is unique among files not deleted. A delete sets `deleted_at`, so history stays.
- Schema version in `user_version`. Back up the database before a migration.
- One access module. Short transactions. WAL mode, so CLI and TUI can run together.
- Per-track progress is the `file` rows; `job` keeps the playlist used. A job whose
  process has died is marked failed when the database is next opened.

## Two catalogues

MusicBrainz is asked first; when it fails, Deezer. Deezer records have no MusicBrainz id
(`ref`, such as `dz:399`, is only for choosing on the command line). One exception to
rule 5: two records with the same artist and album names, at most one MusicBrainz id and
agreeing tracklists are saved as one, so an album is not downloaded twice.
