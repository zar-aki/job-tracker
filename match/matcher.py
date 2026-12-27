"""Filtrage déterministe des offres (mots-clés, exclusions, lieu) — sans IA."""
from __future__ import annotations

import re
from typing import Iterable

from core.models import Job

_NON_ALNUM = re.compile(r"[^\w]+", re.UNICODE)


def norm(s: str) -> str:
    """Casse, accents conservés, ponctuation → espaces : « Data-Engineering »
    et « data engineering » deviennent comparables."""
    return f" {_NON_ALNUM.sub(' ', (s or '').casefold()).strip()} "


def contains(haystack_norm: str, term: str) -> bool:
    t = norm(term).strip()
    # mot entier en début, préfixe toléré en fin (« engineer » ~ « engineering »)
    return bool(t) and f" {t}" in haystack_norm


_STOP = {"and", "or", "of", "the", "for", "to", "in", "de", "la", "le", "et", "des", "du", "a", "an"}


def _tokens(term: str) -> list[str]:
    return [t for t in norm(term).split() if t not in _STOP]


def _fraction(text_norm: str, keyword: str) -> float:
    """Part des mots du mot-clé présents dans le texte (début de mot : « engineer »
    ~ « engineering »). La phrase exacte → 1.0 ; « cloud security engineer » vs
    « Cloud Security Project Manager » → 2/3."""
    toks = _tokens(keyword)
    if not toks:
        return 0.0
    return sum(f" {t}" in text_norm for t in toks) / len(toks)


def keyword_score(job: Job, keywords: Iterable[str]) -> float:
    """Meilleur mot-clé : fraction de ses mots trouvés dans le TITRE, ou, à
    défaut, 0.6 × cette fraction dans la description (le titre prime toujours).
    Sans mot-clé configuré, tout passe (1.0)."""
    keywords = [k for k in keywords if k.strip()]
    if not keywords:
        return 1.0
    title, desc = norm(job.title), norm(job.description)
    in_title = max(_fraction(title, k) for k in keywords)
    in_desc = 0.6 * max(_fraction(desc, k) for k in keywords)
    return round(max(in_title, in_desc), 3)


def is_excluded(job: Job, exclude_keywords: Iterable[str]) -> bool:
    title = norm(job.title)
    return any(contains(title, k) for k in exclude_keywords if k.strip())


def location_ok(job: Job, location_cfg: dict, keep_unknown: bool = True) -> bool:
    """Lieu : une des villes configurées dans le texte du lieu, ou télétravail
    (si remote_ok). Lieu absent → `keep_unknown`."""
    loc = norm(job.location)
    remote_ok = location_cfg.get("remote_ok", False)
    if remote_ok and (job.remote or contains(loc, "remote") or contains(loc, "télétravail")):
        return True
    if not job.location.strip():
        return keep_unknown
    cities = location_cfg.get("cities") or []
    if not cities:  # aucune contrainte de lieu configurée
        return True
    return any(contains(loc, c) for c in cities)


def filter_jobs(jobs: list[Job], cfg: dict, prefiltered: bool = False,
                trust_location: bool = False) -> list[Job]:
    """Applique exclusions, lieu et pertinence (`match_strictness`) ; renseigne
    `job.score`. `prefiltered=True` (résultats du repli IA, déjà jugés sur
    mots-clés/lieu par le modèle) : seuls l'exclusion et le seuil de score
    sont appliqués. `trust_location=True` (LinkedIn, Indeed) : zone déjà choisie
    dans l'alerte ou la recherche, « Puteaux » n'est pas écarté pour « Paris »."""
    profile, location, m = cfg["profile"], cfg["location"], cfg["match"]
    strictness = m["strictness"]
    keep_unknown = m["keep_unknown_location"]
    kept = []
    for j in jobs:
        if not j.title or not j.url or is_excluded(j, profile.get("exclude_keywords", [])):
            continue
        if not prefiltered:
            if not trust_location and not location_ok(j, location, keep_unknown):
                continue
            j.score = keyword_score(j, profile.get("keywords", []))
        if j.score >= strictness:
            kept.append(j)
    return kept
