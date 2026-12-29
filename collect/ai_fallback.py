"""Repli IA : pour une page carrières dont aucune API n'a pu être identifiée,
`claude -p` (WebFetch) lit la page et note les offres retenues, en un seul appel. (Les
offres lues sans IA sont notées sans IA : match/matcher.py.)"""
from __future__ import annotations

from collect.ats.base import absolute
from core.claude_query import ask
from core.models import Job

TIMED_OUT = "délai dépassé (IA)"
JOB_FIELDS = '{"title": ..., "location": ..., "url": ..., "score": ...}'


def build_prompt(name: str, url: str, cfg: dict) -> str:
    p, loc = cfg["profile"], cfg["location"]
    cities, countries = ", ".join(loc["cities"]), ", ".join(loc["countries"])
    remote = "télétravail explicite" + (f" ouvert aux habitants de ces pays ({countries})" if countries else "")
    zone = " ; ou ".join(filter(None, [f"lieu dans l'une de ces villes ({cities})" if cities else
                                       f"lieu dans l'un de ces pays ({countries})" if countries else "",
                                       remote if loc["remote_ok"] and (cities or countries) else ""]))
    wanted = [f"mots-clés {', '.join(p['keywords'])}" if p["keywords"] else "tous les métiers",
              f"exclure si le titre contient {', '.join(p['exclude_keywords'])}" if p["exclude_keywords"] else "",
              f"niveau {p['experience_level']}" if p["experience_level"] else "",
              "exclure les postes entièrement en télétravail" if not loc["remote_ok"] else "",
              f"langues de travail possibles : {', '.join(p['languages'])}" if p["languages"] else ""]
    return (
        f"Utilise WebFetch sur la page carrières de « {name} » : {url} (et ses sous-pages "
        f"d'offres, 2 premières pages de résultats maximum, offres les plus récentes d'abord). "
        f"Liste les offres ACTUELLEMENT PUBLIÉES correspondant à : {' ; '.join(filter(None, wanted))}. "
        + (f"CRITÈRE GÉOGRAPHIQUE NON NÉGOCIABLE : {zone}. Exclus toute offre hors zone ou ambiguë. " if zone else "")
        + f'Pour chaque offre retenue, ajoute "score" (0-1 : 1 = correspond précisément aux '
        f"mots-clés ET au niveau ; inclure si ≥ {max(0.0, cfg['match']['strictness'] - 0.15):.2f}). "
        f"N'invente AUCUNE offre. Réponds avec UNIQUEMENT un tableau JSON brut (pas de ```, "
        f"pas de texte autour) d'objets {JOB_FIELDS}, avec TOUTES les offres "
        f"retenues ; [] si rien de pertinent."
    )


def query(name: str, url: str, cfg: dict) -> tuple[list[Job], float, str | None]:
    """Retourne (offres, coût USD, erreur|None)."""
    res = ask(build_prompt(name, url, cfg), cfg["ai"], cfg["collect"]["ai_fallback_budget_usd"], label=name)
    jobs = []
    for d in res.jobs:
        link = absolute(url, d["url"].strip()) if isinstance(d, dict) and isinstance(d.get("url"), str) else ""
        if not link.startswith(("http://", "https://")):         # sans lien valable, offre inutilisable
            continue
        try:
            score = min(1.0, max(0.0, float(d.get("score"))))
        except (TypeError, ValueError):
            score = 0.5
        jobs.append(Job(title=d.get("title"), url=link, location=d.get("location"), score=score))
    error = None
    if res.error:
        error = TIMED_OUT if res.timed_out else "erreur claude -p"
    return jobs, res.cost_usd, error
