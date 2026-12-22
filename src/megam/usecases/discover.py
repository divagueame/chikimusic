"""Artists to try: ones like those you have."""

import logging
import random
from concurrent.futures import ThreadPoolExecutor

from megam.domain.match import match_key
from megam.domain.models import Artist

log = logging.getLogger(__name__)


def suggest(
    catalog, owned: list[str], shuffle=random, seeds: int = 6, count: int = 24, say=str.format
) -> list[tuple[Artist, str]]:
    """(artist, why) for artists not owned. A different handful of yours each time.

    `say(text, **values)` words the why, for a window in another language.
    `catalog` also has `related(artist)` and `popular()`, which only Deezer offers.
    """
    mine = {match_key(name) for name in owned}
    found: dict[str, tuple[Artist, list[str]]] = {}
    for name in shuffle.sample(sorted(owned), min(seeds, len(owned))):
        try:
            same = (a for a in catalog.search_artists(name) if match_key(a.name) == match_key(name))
            seed = next(same, None)
            for artist in catalog.related(seed) if seed else []:
                if match_key(artist.name) not in mine:
                    found.setdefault(artist.ref, (artist, []))[1].append(seed.name)
        except Exception as error:  # one unknown artist must not empty the page
            log.warning("nothing like %s: %s", name, error)
    if not found:
        return [(a, say("Popular now")) for a in catalog.popular() if match_key(a.name) not in mine][:count]
    # those several of yours point to come first, the rest in any order
    ranked = sorted(found.values(), key=lambda f: (-len(f[1]), shuffle.random()))[:count]
    def like(why: list[str]) -> str:
        first, *rest = sorted(why)[:2]
        names = say("{first} and {second}", first=first, second=rest[0]) if rest else first
        return say("Like {names}", names=names)

    return [(artist, like(why)) for artist, why in ranked]


def from_country(catalog, places, names: list[str], country: str) -> tuple[str, list[Artist]]:
    """Artists of the same kind as `names`, from `country`; "same" is where the first is from.

    Returns the country too, "" when it is not known. `places` knows countries and genres
    (MusicBrainz), `catalog` has what can be opened (Deezer): only those in both are given.
    """
    home, genres = places.about(names)
    country = home if country == "same" else country
    if not country:
        return "", []

    def known(name: str) -> Artist | None:
        return next((a for a in catalog.search_artists(name) if match_key(a.name) == match_key(name)), None)

    with ThreadPoolExecutor(max_workers=6) as pool:
        found = {a.ref: a for a in pool.map(known, places.from_country(country, genres)) if a}
    return country, sorted(found.values(), key=lambda a: -a.fans)
