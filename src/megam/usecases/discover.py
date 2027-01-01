"""Artists to try, ones like those you have; and what yours have released."""

import logging
import random
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from megam.domain.match import BRACKETS, match_key, without_brackets
from megam.domain.models import Album, Artist

log = logging.getLogger(__name__)
_VOLUME = re.compile(r"\b(vol|volume|volumen|part|parte|pt|chapter|act)\b", re.I)
_EDITION = re.compile(r"(\s[-\u2013]|:)\s+(\d{4} )?(super )?(deluxe|expanded|remaster(ed)?|special edition)( edition| version| \d{4})?$", re.I)
REISSUES = 3  # more releases than this on one day: an old catalogue put online again


def suggest(
    catalog, owned: list[str], shuffle=random, seeds: int = 6, count: int = 24, say=str.format
) -> list[tuple[Artist, str]]:
    """(artist, why) for artists not owned. A different handful of yours each time.

    `say(text, **values)` words the why, for a window in another language.
    `catalog` also has `related(artist)` and `popular()`, which only Deezer offers.
    """
    mine = {match_key(name) for name in owned}
    found: dict[str, tuple[Artist, list[str]]] = {}

    def like_it(name: str) -> tuple[Artist | None, list[Artist]]:
        same = (a for a in catalog.search_artists(name) if match_key(a.name) == match_key(name))
        seed = next(same, None)
        return seed, catalog.related(seed) if seed else []

    errors = []
    with ThreadPoolExecutor(max_workers=seeds) as pool:  # the window waits: a slow answer must not add to the next
        names = shuffle.sample(sorted(owned), min(seeds, len(owned)))
        for name, answer in [(name, pool.submit(like_it, name)) for name in names]:
            try:
                seed, artists = answer.result()
            except Exception as error:  # one unknown artist must not empty the page
                log.warning("nothing like %s: %s", name, error)
                errors.append(error)
                continue
            for artist in artists:
                if match_key(artist.name) not in mine:
                    found.setdefault(artist.ref, (artist, []))[1].append(seed.name)
    if errors and len(errors) == len(names):
        raise errors[0]
    if not found:
        return [(a, say("Popular now")) for a in catalog.popular() if match_key(a.name) not in mine][:count]
    # those several of yours point to come first, the rest in any order
    ranked = sorted(found.values(), key=lambda f: (-len(f[1]), shuffle.random()))[:count]
    def like(why: list[str]) -> str:
        first, *rest = sorted(why)[:2]
        names = say("{first} and {second}", first=first, second=rest[0]) if rest else first
        return say("Like {names}", names=names)

    return [(artist, like(why)) for artist, why in ranked]


def new_albums(catalog, owned: dict[str, set[str]], today: date, tell=lambda done, total: None) -> list[Album]:
    """What the artists you have released in the last year and you lack, newest first.

    `owned` has the titles you have of each artist. `tell` hears how far it is.
    """
    since, until = str(today - timedelta(days=365)), str(today)

    def plain(title: str) -> str:
        # a deluxe edition is no news, and another volume is
        volumes = [aside for aside in BRACKETS.findall(title) if _VOLUME.search(aside)]
        return match_key(_EDITION.sub("", without_brackets(title)) + "".join(volumes))

    def of(name: str) -> list[Album]:
        mine = {plain(title) for title in owned[name]}
        named = [a for a in catalog.search_artists(name) if match_key(a.name) == match_key(name)][:3]
        # of several with that name, yours is the one whose albums you have
        albums = max(
            ((len(mine & {plain(a.title) for a in found}), artist.fans, n, found)
             for n, artist in enumerate(named) for found in [catalog.albums(artist)]),
            default=(0, 0, 0, []),
        )[-1]
        a_day = Counter(a.released for a in albums)
        latest = {}  # the same album is often listed twice
        for album in sorted(albums, key=lambda a: a.released):
            if since <= album.released <= until and a_day[album.released] <= REISSUES and plain(album.title) not in mine:
                latest[plain(album.title)] = album
        return list(latest.values())

    found, errors = [], []
    with ThreadPoolExecutor(max_workers=4) as pool:  # Deezer allows ten questions a second
        for done, (name, answer) in enumerate([(name, pool.submit(of, name)) for name in owned], 1):
            try:
                found += answer.result()
            except Exception as error:  # one artist must not empty the list
                log.warning("nothing new of %s: %s", name, error)
                errors.append(error)
            tell(done, len(owned))
    if errors and len(errors) == len(owned):
        raise errors[0]
    return sorted(found, key=lambda a: a.released, reverse=True)
