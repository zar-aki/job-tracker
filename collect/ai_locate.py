"""Recherche IA PONCTUELLE de l'API d'une entreprise : quand aucune API n'est
reconnue (page maison, page carrières qui refuse les robots), `claude -p`
(WebSearch) cherche UNE fois l'adresse publique du tableau d'offres chez son ATS
(Workday, Greenhouse, iCIMS…). L'adresse proposée n'est retenue que si un de nos
connecteurs la reconnaît ET en tire des offres ; elle est alors mémorisée et le
relevé quotidien redevient gratuit. À la différence du repli IA, aucun appel
n'est refait à chaque run. C'est donc la dépense prioritaire du bot."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from collect import ats
from collect.ats import Board, FetchError, Job
from collect.ats.base import absolute
from core.claude_query import TIMED_OUT, ask_json

MAX_URLS = 3
EXAMPLES = ("{x}.wd5.myworkdayjobs.com/{site}, boards.greenhouse.io/{x}, jobs.lever.co/{x}, "
            "jobs.ashbyhq.com/{x}, careers.smartrecruiters.com/{x}, {x}.icims.com, {x}.taleo.net, "
            "{x}.oraclecloud.com/hcmUI/CandidateExperience/…, career{N}.successfactors.com/…?company={x}, "
            "{x}.eightfold.ai, apply.workable.com/{x}, {x}.breezy.hr, {x}.bamboohr.com")


@dataclass
class Located:
    board: Optional[Board] = None
    jobs: list[Job] = field(default_factory=list)
    cost: float = 0.0
    error: Optional[str] = None
    urls: list[str] = field(default_factory=list)   # adresses proposées par l'IA
    url: Optional[str] = None                       # celle qui a donné `board`
    attempted: bool = True     # False : l'IA n'a pas pu chercher (plafond, abonnement épuisé…)


def build_prompt(name: str, url: Optional[str]) -> str:
    known = f" (page carrières : {url})" if url else (
        " (si c'est un cabinet de recrutement ou une agence d'intérim, et non un employeur direct, réponds [])")
    return (
        f"Trouve le tableau d'offres d'emploi PUBLIC de l'entreprise « {name} »{known} "
        f"chez son prestataire de recrutement (ATS), par exemple : {EXAMPLES}. "
        "Utilise WebSearch (et WebFetch si besoin). Donne l'adresse de la LISTE des offres, pas d'une offre "
        "isolée, et seulement si elle appartient bien à cette entreprise (pas un homonyme, pas un agrégateur "
        "type LinkedIn/Indeed). N'invente rien. Réponds avec UNIQUEMENT un objet JSON brut (pas de ```) : "
        f'{{"job_board_urls": ["..."]}} ({MAX_URLS} adresses maximum, la plus probable d\'abord ; [] si introuvable).'
    )


def _tries(last: dict) -> int:
    """Essais sans résultat à la suite (fiche ancienne, sans compteur : un seul)."""
    return last.get("tries", 0 if last.get("found") else 1)


def due(company: dict, cfg: dict) -> bool:
    """Faut-il (re)payer une recherche ? Jamais essayée : oui. Sans résultat : après
    `ai_locate_retry_days`, `ai_locate_retries` fois, puis abandon (null = sans fin). Une
    adresse trouvée qui cesse de répondre plus tard redonne droit à ces essais."""
    c, last = cfg["collect"], company.get("ai_locate")
    if not last:
        return True
    if c["ai_locate_retries"] is not None and _tries(last) > c["ai_locate_retries"]:
        return False
    try:
        return date.fromisoformat(last["date"]) <= date.today() - timedelta(days=c["ai_locate_retry_days"])
    except (KeyError, ValueError):
        return True


def stamp(loc: Located, company: dict, kept: bool) -> dict:
    """Trace de l'essai. `kept` : l'adresse trouvée sert désormais à lire l'entreprise
    (trouvée mais pas meilleure que la source actuelle = essai sans résultat)."""
    last = company.get("ai_locate")
    return {"date": date.today().isoformat(), "found": bool(loc.board),
            "tries": 0 if kept else (_tries(last) if last else 0) + 1,
            "urls": loc.urls, **({"error": loc.error} if loc.error else {})}


def locate(name: str, url: Optional[str], cfg: dict, http, queries=None) -> Located:
    """`url` : page carrières si elle est connue. Les essais étant comptés (voir `due`),
    aucun n'est lancé sans tout son budget."""
    data, cost, err = ask_json(build_prompt(name, url), cfg["ai"], cfg["collect"]["ai_locate_budget_usd"],
                               label=name, whole=True)
    loc = Located(cost=cost, error=err, attempted=not err or cost > 0 or err == TIMED_OUT)
    urls = data.get("job_board_urls") if isinstance(data, dict) else data if isinstance(data, list) else []
    loc.urls = [u for u in (urls or []) if isinstance(u, str) and absolute("", u).startswith("http")][:MAX_URLS]
    pending = None    # ATS reconnu dans l'adresse mais momentanément indisponible (429, 5xx)
    for u in loc.urls:
        try:
            board = ats.detect(u, http, name)
        except FetchError as e:
            board = ats.from_url(u)
            if board and e.transient and not pending:
                pending = (board, f"API {ats.label(board.ats)} trouvée par l'IA, momentanément indisponible ({e})", u)
            logging.info(f"{name}: adresse proposée par l'IA inutilisable ({u} : {e})")
            continue
        if board is None or board.ats == "learned":
            continue
        try:
            jobs = ats.fetch_jobs(board, http, queries)
        except FetchError as e:
            if e.transient and not pending:
                pending = (board, f"API {ats.label(board.ats)} trouvée par l'IA, momentanément indisponible ({e})", u)
            logging.info(f"{name}: adresse proposée par l'IA inutilisable ({u} : {e})")
            continue
        if ats.is_test_board(jobs):
            logging.info(f"{name}: tableau de test, fausses offres ({u})")
            continue
        if jobs:
            loc.board, loc.jobs, loc.error, loc.url = board, jobs, None, u
            return loc
    if pending:
        # mémorisée quand même : le relevé de demain réessaie l'API, sans nouvel appel IA
        loc.board, loc.error, loc.url = pending
        return loc
    if not loc.error:
        loc.error = "IA : aucune adresse exploitable" if loc.urls else "IA : tableau d'offres introuvable"
    return loc
