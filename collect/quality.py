"""Qualité d'une source d'offres, pour choisir entre plusieurs sources : la
qualité d'abord, le coût ensuite.

    A  API officielle d'un ATS (Workday, Greenhouse…) : liste complète, lieu,
       date, adresse stable.
    B  JSON du site lui-même : recette apprise par navigateur, JSON embarqué,
       JSON-LD. Structuré, parfois partiel.
    C  Reconstruit : sitemap (titre déduit de l'adresse), liste HTML (1res pages).
       Lieu souvent absent.
    D  Lu par l'IA (repli IA) : seulement les offres jugées pertinentes, non
       vérifiables, payé à chaque run.

Un résultat est « satisfaisant » s'il vient d'une API (A), ou d'un JSON du site
(B) qui donne le lieu d'au moins la moitié des offres. Sinon, on cherche mieux :
recherche IA de l'API (palier A, payée une fois), puis apprentissage par
navigateur (palier B, gratuit), et on garde le meilleur résultat."""
from __future__ import annotations

TIERS = {"learned": "B", "jsonld": "B", "embedded": "B", "sitemap": "C", "htmllist": "C"}
POINTS = {"A": 3, "B": 2, "C": 1, "D": 0}


def tier(ats: str | None) -> str:
    if not ats:
        return "D"
    return TIERS.get(ats, "A")


def located(jobs: list) -> float:
    return sum(bool(j.location) for j in jobs) / len(jobs) if jobs else 0.0


def satisfactory(ats: str | None, jobs: list) -> bool:
    return bool(jobs) and satisfactory_counts(ats, len(jobs), located(jobs))


def satisfactory_counts(ats: str | None, n: int, loc: float) -> bool:
    t = tier(ats)
    return n > 0 and (t == "A" or (t == "B" and loc >= 0.5))


def points(ats: str | None, loc: float) -> float:
    """Palier, moins un demi-point pour une source non officielle sans lieu."""
    t = tier(ats)
    return POINTS[t] - (0.5 if t in ("B", "C") and loc < 0.5 else 0)


def better(new_ats: str | None, new_jobs: list, old_ats: str | None, old_jobs: list) -> bool:
    return better_counts(new_ats, len(new_jobs), located(new_jobs), old_ats, len(old_jobs), located(old_jobs))


def better_counts(new_ats, n_new: int, loc_new: float, old_ats, n_old: int, loc_old: float) -> bool:
    """La nouvelle source remplace-t-elle l'ancienne ? Meilleure qualité, sans
    perdre l'essentiel des offres (un tableau secondaire — stages — n'a que
    quelques offres) ; à qualité égale, plus d'offres."""
    if not n_new:
        return False
    if not n_old:
        return True
    pn, po = points(new_ats, loc_new), points(old_ats, loc_old)
    if pn > po:
        return n_new >= 0.3 * n_old
    if pn == po:
        return n_new > n_old
    return False
