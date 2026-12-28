"""Élargissement automatique : ajoute de nouvelles entreprises à la liste suivie.

Une entreprise qui se lit GRATUITEMENT est ajoutée sans condition et lue chaque nuit :
la surveiller ne coûte rien, et une offre peut paraître demain. Sinon, l'IA lit sa page,
et l'entreprise n'entre que si elle y trouve une offre pour le profil. Elle est relue au
rythme de ses nouvelles offres (service.reading_due) et retirée après
`discovery.trial_days` jours sans aucune offre (core/company_store.trial_over). Son API
est recherchée à nouveau après `ai_locate_retry_days`, `ai_locate_retries` fois.

D'abord les pages en attente de lecture depuis une nuit précédente (moitié du budget au
plus), puis du gratuit vers le payant, dans la limite de `pipeline.budget_discovery_usd` :
  1. catalogue entier (la première nuit surtout : ensuite, il est déjà suivi), pistes en
     attente et employeurs vus dans les alertes LinkedIn / Indeed : API cherchée sans IA ;
  2. pistes sans API reconnue : recherche IA de l'API (payée une fois) ;
  3. pages restées sans API : lues une fois par l'IA ;
  4. recherche web de nouveaux employeurs, dimensionnée pour que le reste du budget
     suffise à identifier l'API de chacun, puis mêmes étapes 1 à 3."""
from __future__ import annotations

import logging
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date

from collect import ai_fallback, ai_locate, ats, jobsites
from collect.ats import Http
from collect.ats.identity import same_name
from collect.tracker import CheckResult, learn_recipe
from core import claude_query, memory
from core import company_store as store
from core import leads_store as leads
from discovery import catalog, discover_companies
from match import in_zone
from pipeline import service
from pipeline.service import Outcome, SiteOutcome

MAX_SUGGESTIONS = 12       # noms demandés au plus à une recherche web
CATALOG = "catalogue"
_ANONYMOUS = re.compile(r"confidenti|anonym", re.I)


@dataclass
class Candidate:
    name: str
    url: str | None            # page carrières, si elle est connue
    origin: str


@dataclass
class Widening:
    added: list[tuple[dict, Outcome]] = field(default_factory=list)
    tried: int = 0
    error: str | None = None


def widen(cfg: dict, http: Http, companies: list[dict], sites: list[SiteOutcome] = (),
          allow_paid: bool = True) -> Widening:
    """Chaque ajout et chaque résultat sont enregistrés aussitôt. Toutes les dépenses, y
    compris la recherche de l'API des nouvelles entreprises, vont au budget d'extension."""
    with claude_query.purse(claude_query.DISCOVERY):
        return _widen(cfg, http, companies, sites, allow_paid and claude_query.left() >= claude_query.MIN_CALL_BUDGET_USD)


def _widen(cfg, http, companies, sites, allow_paid) -> Widening:
    w = _Widener(cfg, http, companies, allow_paid)
    if cfg["discovery"]["auto"]:
        # Pages en attente depuis une nuit précédente : jusqu'à la moitié du budget. Sans cela,
        # les recherches d'API de nouvelles pistes passeraient toujours avant elles.
        w.read_waiting(reserve=claude_query.left() / 2)
        w.process(w.free_candidates(sites))
        w.read_waiting()
        w.process(w.web_search())
        w.read_waiting()
        logging.info(f"Élargissement : {w.result.tried} entreprise(s) essayée(s), {len(w.result.added)} ajoutée(s)")
    return w.result


def is_free(out: Outcome | None) -> bool:
    """Offres lisibles sans IA ? (Une source générique vide ne prouve pas qu'on sait la lire.)"""
    return bool(out and out.result.status == "ok" and out.result.board and not out.result.weak)


class _Widener:
    def __init__(self, cfg, http, companies, allow_paid):
        self.cfg, self.http = cfg, http
        self.d = cfg["discovery"]
        self.locate_budget = cfg["collect"]["ai_locate_budget_usd"]
        self.paid = allow_paid                  # devient faux si l'IA ne répond plus
        self.can_locate = cfg["collect"]["ai_locate_enabled"]
        self.can_read = cfg["collect"]["ai_fallback_enabled"]
        self.followed = list(companies)
        self.memory = leads.load()
        self.closed = leads.closed(self.memory, self.d["retry_days"])
        self.to_read = [Candidate(l["name"], l["url"], "en attente") for l in self.memory
                        if l["status"] == leads.TO_READ and not self.is_followed(l["name"], l["url"])]
        # recherches payantes déjà faites, par nom : comptées d'un run à l'autre
        self.searches = {l["name"].casefold(): l["ai_locate"] for l in self.memory if l.get("ai_locate")}
        self.checked: dict[str, tuple] = {}     # contrôles gratuits de ce soir, par page
        self.result = Widening()

    # --- candidats -----------------------------------------------------------------

    @staticmethod
    def among(companies: list[dict], name: str, url: str | None) -> bool:
        key = store.normalize_url(url) if url else None
        return any((key and key == (c["url"] and store.normalize_url(c["url"]))) or same_name(name, c["name"])
                   for c in companies)

    def is_followed(self, name: str, url: str | None) -> bool:
        return self.among(self.followed, name, url)

    def known(self, name: str, url: str | None) -> bool:
        return self.is_followed(name, url) or self.among(self.closed, name, url)

    def free_candidates(self, sites) -> list[Candidate]:
        tries = max(0, self.d["tries_per_run"])
        waiting = [Candidate(l["name"], l["url"], "en attente") for l in self.memory if l["status"] == leads.PENDING]
        seen = Counter(j.company.strip() for s in sites for j in s.relevant)
        employers = [Candidate(n, None, "site d'emploi") for n, _ in seen.most_common()
                     if len(n) > 1 and not _ANONYMOUS.search(n)]
        found: list[Candidate] = []

        def keep(source, limit):
            n = 0
            for cand in source:
                if n >= limit:
                    break
                if not self.known(cand.name, cand.url) and not any(same_name(cand.name, o.name) for o in found):
                    found.append(cand)
                    n += 1
        # Une piste connue par son seul nom coûte des dizaines de requêtes : nombre limité par
        # nuit. Celles en attente d'une recherche payante n'avanceraient pas sans budget, et
        # laissent toujours la moitié des essais aux nouvelles.
        keep(waiting, tries // 2 if self.paid else 0)
        keep(employers, tries - len(found))
        keep((Candidate(r["name"], r["url"], CATALOG) for r in catalog(self.cfg["location"]["countries"])), float("inf"))
        return found

    def web_search(self) -> list[Candidate]:
        """Recherche web payante : autant de noms que le reste du budget permet d'en identifier."""
        budget = self.d["max_budget_usd"]
        if not self.paid or not claude_query.can_afford(budget):
            return []
        wanted = MAX_SUGGESTIONS
        if self.can_locate:
            wanted = int(min(wanted, (claude_query.left() - budget) / self.locate_budget)) if self.locate_budget else wanted
        if wanted < 1:
            return []
        names = {c["name"] for c in self.followed + self.closed + self.memory}
        found, _, self.result.error = discover_companies(self.cfg, names, wanted)
        # adresse LinkedIn / Indeed : jamais interrogée, mais le nom reste une piste
        cands = [Candidate(f["name"], None if f["careers_url"] and jobsites.site_of(f["careers_url"])
                           else f["careers_url"], "recherche web") for f in found]
        return [c for c in cands if not self.known(c.name, c.url)]

    # --- essais --------------------------------------------------------------------

    def full(self) -> bool:
        """Assez d'entreprises payantes ajoutées ce soir (les gratuites ne sont pas limitées)."""
        return sum(out.ai_used for _, out in self.result.added) >= self.d["max_added_per_run"]

    def process(self, cands: list[Candidate]):
        if not cands:
            return
        self.result.tried += len(cands)
        to_learn, to_locate = [], []
        with ThreadPoolExecutor(max_workers=self.cfg["pipeline"]["max_workers"]) as pool:
            # enregistrées une à une : une première nuit interrompue reprend où elle en était
            for future in as_completed([pool.submit(self.try_free, c) for c in cands]):
                cand, company, out = future.result()
                self.checked[cand.url] = (cand, company, out)
                if is_free(out):
                    self.add(cand, company, out)
                elif cand.origin == CATALOG and out and (out.result.needs_ai or out.result.weak):
                    to_learn.append((cand, company))
                elif cand.origin == CATALOG:
                    # déjà lue sans IA par le banc d'essai : l'échec est souvent passager,
                    # elle est réessayée dès demain, sauf si son site refuse les robots
                    if out and out.result.blocked:
                        self.remember(cand, leads.NOTHING)
                elif out and out.result.status == "error" and not out.result.blocked:
                    self.remember(cand, leads.ERROR)
                else:
                    to_locate.append(cand)
        memory.release()                        # place à claude
        for cand, company in to_learn:
            if not self.learn(cand, company):
                self.remember(cand, leads.ERROR)        # nouvel essai gratuit dans quelques jours
        order = [c.name for c in cands]         # pistes en attente et employeurs vus d'abord
        for cand in sorted(to_locate, key=lambda c: order.index(c.name)):
            self.locate(cand)

    def learn(self, cand: Candidate, company: dict) -> bool:
        """Entreprise du catalogue dont les offres ne s'affichent que dans un navigateur
        (Renault, Spotify…) : il apprend une fois où les lire, gratuitement."""
        if not self.cfg["collect"]["learning_enabled"]:
            return False
        try:
            res = learn_recipe(company, self.http, service.queries_for(self.cfg))
        except Exception as e:
            logging.warning(f"Élargissement : {cand.name}, navigateur interrompu ({e.__class__.__name__}: {e})")
            return False
        if not (res and res.status == "ok" and res.jobs):
            return False
        self.add(cand, company, Outcome(res, service.judge(company, res, self.cfg)))
        return True

    def try_free(self, cand: Candidate) -> tuple[Candidate, dict | None, Outcome | None]:
        """API reconnue sur la page carrières, ou à défaut d'adresse par le nom."""
        try:
            url, board = cand.url, None
            if not url:
                board = ats.find_by_name(cand.name, self.http)
                if not board:
                    return cand, None, None
                url = ats.public_url(board)
            company = store.new_company(url, cand.name, store.AUTO)
            company["ats"] = board.to_dict() if board else None
            return cand, company, service.evaluate(company, self.cfg, self.http, False, False)
        except Exception as e:                  # une piste ne doit jamais faire échouer le run
            logging.warning(f"Élargissement : {cand.name} ignorée ({e.__class__.__name__}: {e})")
            return cand, None, Outcome(CheckResult(status="error", error=str(e)))

    def locate(self, cand: Candidate):
        """Recherche IA de l'API, si le budget la couvre ; sinon la piste attend. Nombre
        d'essais épuisé : reste la lecture par l'IA."""
        done = {"ai_locate": self.searches.get(cand.name.casefold())}
        if not self.can_locate or not ai_locate.due(done, self.cfg):
            return self.wait_for_reading(cand)
        if not self.paid or not claude_query.can_afford(self.locate_budget):
            return self.remember(cand, leads.PENDING)
        loc = ai_locate.locate(cand.name, cand.url, self.cfg, self.http, service.queries_for(self.cfg))
        if not loc.attempted:                   # IA indisponible : inutile d'insister ce soir
            self.paid = False
            self.result.error = loc.error
            return self.remember(cand, leads.PENDING)
        self.searches[cand.name.casefold()] = ai_locate.stamp(loc, done, kept=bool(loc.board))
        if not loc.board:
            # à défaut de page carrières connue, celle que l'IA a trouvée chez un ATS non reconnu
            page = cand.url or next((u for u in loc.urls if not jobsites.site_of(u)), None)
            return self.wait_for_reading(Candidate(cand.name, page, cand.origin))
        found = Candidate(cand.name, loc.url, cand.origin)
        if not loc.jobs:                        # API trouvée, momentanément indisponible
            return self.remember(found, leads.ERROR)
        company = store.new_company(loc.url, cand.name, store.AUTO)
        res = CheckResult(jobs=loc.jobs, board=loc.board.to_dict(),
                          ai_locate=self.searches[cand.name.casefold()])
        self.add(found, company, Outcome(res, service.judge(company, res, self.cfg), ai_cost=loc.cost, ai_located=True))

    def wait_for_reading(self, cand: Candidate):
        if not self.can_read or not cand.url:
            return self.remember(cand, leads.NO_API)
        self.remember(cand, leads.TO_READ)      # recherche d'API déjà payée : on reprendra ici
        self.to_read.append(cand)

    def read_waiting(self, reserve: float = 0.0):
        """Pages sans accès direct : lues par l'IA tant que le budget le permet, en en
        laissant `reserve`. Les autres restent en attente pour un prochain run."""
        budget = self.cfg["collect"]["ai_fallback_budget_usd"]
        while self.can_read and self.to_read and self.paid and not self.full() and claude_query.can_afford(budget) \
                and (not reserve or claude_query.left() - budget >= reserve):
            self.read(self.to_read.pop(0))

    def read(self, cand: Candidate):
        _, company, out = self.checked.get(cand.url) or self.try_free(cand)
        if is_free(out):                        # devenue lisible gratuitement depuis
            return self.add(cand, company, out)
        if not company or not out.result.needs_ai:
            return self.remember(cand, leads.NO_API)        # page qui refuse les robots : pas de lecture
        company["ai_locate"] = self.searches.get(cand.name.casefold()) or {
            "date": date.today().isoformat(), "found": False, "tries": 1, "urls": []}
        out = service.read_by_ai(company, out, self.cfg)
        if out.result.status == "error":
            if out.result.ai_read or out.result.error == ai_fallback.TIMED_OUT:
                return self.remember(cand, leads.ERROR)
            self.paid, self.result.error = False, out.result.error      # IA indisponible
            return self.remember(cand, leads.TO_READ)
        if any(in_zone(j, self.cfg["location"]) for j in out.relevant):  # titre déjà jugé par l'IA
            self.add(cand, company, out)
        else:
            self.remember(cand, leads.NOTHING)

    # --- résultats -----------------------------------------------------------------

    def add(self, cand: Candidate, company: dict, out: Outcome):
        board = out.result.board
        if any(c["url"] == company["url"] or (board and c.get("ats") == board) for c in self.followed):
            return self.remember(cand, leads.NOTHING)       # même tableau d'offres qu'une entreprise suivie
        service.record(company, out)
        if not store.mutate(lambda cs: store.add_company_obj(cs, company))[1]:
            return
        logging.info(f"Élargissement : {company['name']} ajoutée ({cand.origin}, "
                     f"{service.api_label(out)}, {len(out.relevant)} offre(s) pertinente(s))")
        self.followed.append(company)
        self.result.added.append((company, out))

    def remember(self, cand: Candidate, status: str):
        self.closed.append({"name": cand.name, "url": cand.url, "status": status})     # pas deux fois ce soir
        leads.remember(cand.name, cand.url, status, self.searches.get(cand.name.casefold()))
