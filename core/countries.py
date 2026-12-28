"""Noms de pays (français et anglais) ↔ code ISO, pour `location.countries`."""
from __future__ import annotations

import re
from typing import Optional

COUNTRY_CODES = {
    "france": "FR", "canada": "CA", "belgique": "BE", "belgium": "BE", "suisse": "CH", "switzerland": "CH",
    "luxembourg": "LU", "allemagne": "DE", "germany": "DE", "espagne": "ES", "spain": "ES", "italie": "IT",
    "italy": "IT", "pays bas": "NL", "netherlands": "NL", "portugal": "PT", "irlande": "IE", "ireland": "IE",
    "royaume uni": "GB", "united kingdom": "GB", "uk": "GB", "etats unis": "US", "états unis": "US",
    "united states": "US", "usa": "US", "us": "US", "autriche": "AT", "austria": "AT", "suède": "SE",
    "sweden": "SE", "danemark": "DK", "denmark": "DK", "pologne": "PL", "poland": "PL",
    "australie": "AU", "australia": "AU", "singapour": "SG", "singapore": "SG",
}


def _norm(name: str) -> str:
    return re.sub(r"[\W_]+", " ", name.casefold()).strip()


def country_code(name: str) -> Optional[str]:
    name = name.strip()
    if re.fullmatch(r"[A-Z]{2}", name):
        return "GB" if name == "UK" else name
    return COUNTRY_CODES.get(_norm(name))


def country_names(name: str) -> list[str]:
    """Écritures connues d'un pays : « États-Unis » → etats unis, united states, usa, us…
    Les codes à deux lettres n'en font pas partie (« CA » est aussi la Californie)."""
    code = country_code(name)
    names = [n for n, c in COUNTRY_CODES.items() if c == code] if code else []
    return names or [_norm(name)]
