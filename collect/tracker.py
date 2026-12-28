"""Contrôle d'une entreprise : détection de l'API (mise en cache), récupération
des offres, repli IA optionnel. Aucune écriture ici : renvoie un CheckResult."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from collect import ats
from collect.ats import Board, FetchError, Http, Job
from collect.ats.base import Partial
from collect.quality import tier


@dataclass
class CheckResult:
    jobs: list[Job] = field(default_factory=list)
    status: str = "ok"                 # ok | error | unsupported
    error: Optional[str] = None
    board: Optional[dict] = None       # détection à (re)mettre en cache
    needs_ai: bool = False             # aucune API → candidat au repli IA
    weak: bool = False                 # connecteur générique à 0 offre → candidat à l'apprentissage
    learned: bool = False              # recette apprise pendant ce contrôle
    ai_locate: Optional[dict] = None   # trace de la recherche IA de l'API (à mémoriser)
    blocked: bool = False              # page carrières refusée (403…), aucune source trouvée
    upgrade: Optional[dict] = None     # trace de la recherche d'une meilleure source (à mémoriser)
    ai_read: Optional[str] = None      # date de lecture de la page par l'IA (à mémoriser)
    upgradable: bool = False           # source absente ou médiocre : meilleure source à chercher

    @property
    def complete(self) -> bool:
        """Toutes les offres en ligne sont-elles là ? Sinon (panne, liste trop longue,
        premières pages seulement, page lue par l'IA), une offre absente n'a pas forcément été retirée."""
        source = self.board["type"] if self.board else None
        return (self.status == "ok" and not isinstance(self.jobs, Partial) and (tier(source) == "A" or source == "sitemap")
                and (bool(self.jobs) or source not in WEAK))


WEAK = {"successfactors", "jsonld", "embedded", "sitemap"}


def learn_recipe(company: dict, http: Http, queries) -> Optional[CheckResult]:
    """Apprentissage par navigateur (ats/learned.py) ; None si rien d'utilisable."""
    from collect.ats import learned
    if not learned.available():
        return None
    log: list = []
    recipe = learned.learn(company["url"], http, log)
    for line in log:
        logging.info(f"{company['name']}: {line}")
    if not recipe:
        return None
    board = Board.from_dict(recipe["known"]) if "known" in recipe else Board("learned", recipe)
    try:
        jobs = ats.fetch_jobs(board, http, queries)
    except FetchError as e:
        return CheckResult(status="error", error=f"recette apprise: {e}", board=board.to_dict(), learned=True)
    return CheckResult(jobs=jobs, board=board.to_dict(), learned=True)


def check_company(company: dict, http: Http, queries: Optional[list[str]] = None,
                  learn: bool = False) -> CheckResult:
    """1) API en cache ; 2) sinon détection ; 3) sinon apprentissage par
    navigateur (si `learn`) ; 4) sinon `needs_ai`.

    Un échec STRUCTUREL de l'API en cache (404, réponse inattendue) efface le
    cache et relance une détection dans le même passage ; un échec TRANSITOIRE
    (timeout, 5xx, 429) garde le cache et se réessaie au prochain run.
    Un connecteur générique fraîchement détecté qui renvoie 0 offre (page
    rendue en JavaScript) déclenche aussi l'apprentissage."""
    cached = company.get("ats")
    if cached:
        board = Board.from_dict(cached)
        try:
            return CheckResult(jobs=ats.fetch_jobs(board, http, queries), board=cached)
        except FetchError as e:
            if e.transient:
                return CheckResult(status="error", error=str(e), board=cached)
            logging.info(f"{company['name']}: API {board.ats} en échec ({e}), re-détection")

    try:
        board = ats.detect(company["url"], http, company.get("name"))
    except FetchError as e:
        # page qui refuse les robots (403…) : la recherche IA de l'API peut encore aider
        return CheckResult(status="error", error=f"page inaccessible: {e}", blocked=not e.transient)
    if board is None:
        if learn:
            res = learn_recipe(company, http, queries)
            if res:
                return res
        return CheckResult(status="unsupported", error="aucune API reconnue", needs_ai=True)

    try:
        jobs = ats.fetch_jobs(board, http, queries)
    except FetchError as e:
        alt = ats.alternative(company["url"], company.get("name"), board, http) if e.status in (403, 429) else None
        if alt:
            try:
                return CheckResult(jobs=ats.fetch_jobs(alt, http, queries), board=alt.to_dict())
            except FetchError:
                pass
        return CheckResult(status="error", error=f"{ats.label(board.ats)}: {e}",
                           board=None if not e.transient else board.to_dict())
    if not jobs and board.ats in WEAK:
        if learn:
            res = learn_recipe(company, http, queries)
            if res and res.jobs:
                return res
        return CheckResult(jobs=jobs, board=board.to_dict(), weak=True)
    return CheckResult(jobs=jobs, board=board.to_dict())
