"""Repli IA : pour une page carrières dont aucune API n'a pu être identifiée,
`claude -p` (WebFetch) lit la page et note les offres retenues, en un seul appel. (Les
offres lues sans IA sont notées sans IA : match/matcher.py.)"""
from __future__ import annotations

from core.claude_query import ask
from core.models import Job

TIMED_OUT = "délai dépassé (IA)"
JOB_FIELDS = '{"title": ..., "location": ..., "url": ..., "score": ...}'


def build_prompt(name: str, url: str, cfg: dict) -> str:
    p, loc = cfg["profile"], cfg["location"]
    strictness = cfg["match"]["strictness"]
    cities = ", ".join(loc.get("cities") or [])
    return (
        f"Utilise WebFetch sur la page carrières de « {name} » : {url} (et ses sous-pages "
        f"d'offres, 2 premières pages de résultats maximum, offres les plus récentes d'abord). "
        f"Liste les offres ACTUELLEMENT PUBLIÉES correspondant à : mots-clés "
        f"{', '.join(p['keywords'])} ; exclure si le titre contient "
        f"{', '.join(p.get('exclude_keywords', []))} ; niveau {p.get('experience_level', '')}. "
        f"CRITÈRE GÉOGRAPHIQUE NON NÉGOCIABLE : lieu dans l'une de ces villes ({cities})"
        + (" ou télétravail explicite" if loc.get("remote_ok") else "")
        + ". Exclus toute offre hors zone ou ambiguë. "
        f'Pour chaque offre retenue, ajoute "score" (0-1 : 1 = correspond précisément aux '
        f"mots-clés ET au niveau ; inclure si ≥ {max(0.0, strictness - 0.15):.2f}). "
        f"N'invente AUCUNE offre. Réponds avec UNIQUEMENT un tableau JSON brut (pas de ```, "
        f"pas de texte autour) d'objets {JOB_FIELDS}, avec TOUTES les offres "
        f"retenues ; [] si rien de pertinent."
    )


def query(name: str, url: str, cfg: dict) -> tuple[list[Job], float, str | None]:
    """Retourne (offres, coût USD, erreur|None)."""
    res = ask(build_prompt(name, url, cfg), cfg["ai"], cfg["collect"]["ai_fallback_budget_usd"], label=name)
    jobs = []
    for d in res.jobs:
        if not isinstance(d, dict) or not d.get("url"):
            continue
        try:
            score = float(d.get("score"))
        except (TypeError, ValueError):
            score = 0.5
        jobs.append(Job(title=str(d.get("title", "")), url=d["url"],
                        location=str(d.get("location") or ""), score=score))
    error = None
    if res.error:
        error = TIMED_OUT if res.timed_out else "erreur claude -p"
    return jobs, res.cost_usd, error
