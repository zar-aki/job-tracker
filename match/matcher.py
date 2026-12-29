"""Filtrage déterministe des offres (mots-clés, exclusions, lieu) — sans IA."""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

from core.countries import country_names, elsewhere
from core.models import Job

_NON_ALNUM = re.compile(r"[^\w]+", re.UNICODE)
# « R&D », « Q & A » : un seul mot, pas deux lettres qui commenceraient n'importe quels mots
_LETTERS = re.compile(r"\b(\w) ?& ?(\w)\b")


def norm(s: str) -> str:
    """Casse, accents et ponctuation retirés : « Data-Engineering » et « data engineering »,
    « Montréal » et « Montreal, QC » deviennent comparables."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", (s or "").casefold()) if not unicodedata.combining(c))
    return f" {_NON_ALNUM.sub(' ', _LETTERS.sub(r'\1_\2', plain)).strip()} "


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


_REMOTE = ("remote", "télétravail", "à distance", "home office", "work from home")


def _in_city(job: Job, location_cfg: dict) -> bool:
    return any(contains(norm(job.location), c) for c in location_cfg.get("cities") or [])


def abroad(job: Job, location_cfg: dict) -> bool:
    """À coup sûr hors de tes pays et de tes villes : « Remote - US » pour une recherche
    en France. Dans le doute (« Remote », ville inconnue), non."""
    return not _in_city(job, location_cfg) and elsewhere(job.location, location_cfg.get("countries") or [])


def remote_only(job: Job, location_cfg: dict) -> bool:
    """Poste 100 % télétravail : le site le dit, ou le lieu ne cite aucune de tes villes
    (« Paris or Remote » se fait aussi à Paris). Un poste hybride n'en est pas un."""
    loc = norm(job.location)
    return bool(job.remote) or (any(contains(loc, r) for r in _REMOTE) and not contains(loc, "hybrid")
                                and not _in_city(job, location_cfg))


def location_ok(job: Job, location_cfg: dict, keep_unknown: bool = True) -> bool:
    """Lieu : une des villes configurées dans le texte du lieu, ou 100 % télétravail
    ouvert à l'un de tes pays (si `remote_ok` ; sinon, jamais). Aucune ville configurée :
    tout lieu de tes pays. Lieu absent → `keep_unknown`."""
    if remote_only(job, location_cfg):
        return location_cfg.get("remote_ok", False) and not abroad(job, location_cfg)
    if not job.location.strip():
        return keep_unknown
    if not location_cfg.get("cities"):
        return not abroad(job, location_cfg)
    return _in_city(job, location_cfg)


def title_matches(job: Job, cfg: dict) -> bool:
    return keyword_score(Job(job.title, job.url), cfg["profile"].get("keywords", [])) >= cfg["match"]["strictness"]


def convincing(job: Job, cfg: dict) -> bool:
    """Critère des entreprises ajoutées par le bot, plus strict que `filter_jobs` : le
    TITRE correspond (un mot-clé cité dans la description ne prouve rien : « HR Business
    Partner » d'une société de cloud) et le lieu est sûr. Sans cela, des centaines
    d'entreprises surveillées noieraient les bonnes offres."""
    return title_matches(job, cfg) and in_zone(job, cfg["location"])


def in_zone(job: Job, location_cfg: dict) -> bool:
    """Le lieu cite-t-il une ville ou un pays recherché ? Plus strict que
    `location_ok`, qui garde aussi une offre au lieu absent ou imprécis (« Remote »)."""
    loc = norm(job.location)
    cities, countries = location_cfg.get("cities") or [], location_cfg.get("countries") or []
    if not cities and not countries:
        return True
    return any(contains(loc, c) for c in cities) or any(
        f" {norm(n).strip()} " in loc for c in countries for n in country_names(c))


def filter_jobs(jobs: list[Job], cfg: dict, prefiltered: bool = False,
                trust_location: bool = False) -> list[Job]:
    """Applique exclusions, lieu et pertinence (`match_strictness`) ; renseigne
    `job.score`. `prefiltered=True` (résultats du repli IA, déjà jugés sur
    mots-clés/lieu par le modèle) : seuls l'exclusion, le seuil de score et le pays sont
    contrôlés. `trust_location=True` (LinkedIn, Indeed) : zone déjà choisie dans
    l'alerte ou la recherche, « Puteaux » n'est pas écarté pour « Paris ». Dans tous
    les cas, sans `remote_ok`, aucun poste 100 % télétravail."""
    profile, location, m = cfg["profile"], cfg["location"], cfg["match"]
    strictness = m["strictness"]
    keep_unknown = m["keep_unknown_location"]
    kept = []
    for j in jobs:
        if not j.title or not j.url or is_excluded(j, profile.get("exclude_keywords", [])):
            continue
        if prefiltered and abroad(j, location) or not location.get("remote_ok") and remote_only(j, location):
            continue
        if not prefiltered:
            if not trust_location and not location_ok(j, location, keep_unknown):
                continue
            j.score = keyword_score(j, profile.get("keywords", []))
        if j.score >= strictness:
            kept.append(j)
    return kept
