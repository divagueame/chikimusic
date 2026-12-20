from megam.db.store import Store
from megam.domain.models import Album, Artist, Track
from megam.usecases import library


def test_still_missing_counts_only_copies_we_made(tmp_path):
    with Store(tmp_path / "db") as store:
        artist = store.save_artist(Artist("Björk"))

        def album(title, *files):
            saved = store.save_album(Album(artist, title))
            for number, location in enumerate(files, 1):
                track = store.save_track(saved.id, Track(f"Song {number}", number))
                if location:
                    store.add_file(
                        location.removeprefix("new-"), f"{title}-{number}", track_id=track.id,
                        downloaded_at="2026-01-01" if location != "phone" else None,
                    )

        album("Done", "mac", "new-phone")
        album("Half", "mac", "phone")
        album("Old only", "phone")
        entries = [("Bjork", "Done"), ("Björk", "Half"), ("Björk", "Old only"), ("X", "Never")]
        assert library.still_missing(store, entries) == [
            ("Björk", "Half", ["02 Song 2 [only an old phone file]"]),
            ("Björk", "Old only", None),
            ("X", "Never", None),
        ]
        store.add_file("phone", "x.mp3")
        assert library.unnamed_on_phone(store) == 1
