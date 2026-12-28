"""Catalogue gratuit : entreprises dont les offres ont déjà été lues sans IA.

C'est le résultat du banc d'essai (`benchmark/baseline*.json`, tenu à jour par
`benchmark/run.py`) : environ 270 entreprises de France, du Canada et des États-Unis."""
from __future__ import annotations

import json
import os

from core import ROOT
from core.countries import country_code

FILES = ("baseline.json", "baseline_sites_new.json")


def catalog(countries: list[str]) -> list[dict]:
    """[{name, url, country}], celles des pays recherchés d'abord : les autres
    peuvent aussi recruter dans la zone (Stripe à Paris)."""
    rows = []
    for name in FILES:
        try:
            with open(os.path.join(ROOT, "benchmark", name)) as f:
                rows += json.load(f)
        except (OSError, ValueError):
            continue
    wanted = {country_code(c) for c in countries}
    found = [{"name": r["name"], "url": r["url"], "country": r["country"]} for r in rows if r["outcome"] == "api"]
    return sorted(found, key=lambda r: r["country"] not in wanted)     # tri stable
