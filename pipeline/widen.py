"""Élargissement automatique : ajoute de nouvelles entreprises à la liste suivie.

Une entreprise n'entre que si au moins une de ses offres correspond au profil, dans la
zone. On cherche d'abord à la lire SANS IA ; si c'est impossible, l'IA lit sa page, et
l'entreprise entre quand même si elle y trouve une offre : elle passe alors dans les
lectures quotidiennes prioritaires (service.reading_first), et son API est recherchée à
nouveau tous les `ai_locate_retry_days`. Elle est à l'essai : sans AUCUNE offre pendant
`discovery.trial_days` jours, elle est retirée (core/company_store.trial_over).

Du gratuit vers le payant, avec ce qui reste du budget du run :
  1. pistes en attente, employeurs vus dans les alertes LinkedIn / Indeed, puis
     catalogue : API cherchée sans IA ;
  2. pistes prometteuses sans API reconnue : recherche IA de l'API (payée une fois) ;
  3. pages restées sans API : lues une fois par l'IA ;
  4. recherche web de nouveaux employeurs, dimensionnée pour que le reste du budget
     suffise à identifier l'API de chacun, puis mêmes étapes 1 à 3.
On s'arrête dès que `max_added_per_run` entreprises sont ajoutées."""
from __future__ import annotations

import logging
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date

from collect import ai_fallback, ai_locate, ats, jobsites
from collect.ats import Http
from collect.ats.identity import same_name
from collect.tracker import CheckResult
from core import claude_query
from core import company_store as store
from core import leads_store as leads
from discovery import catalog, discover_companies
from match import convincing, in_zone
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
          allow_paid: bool = True, save: bool = True) -> Widening:
    """`save=False` (--dry-run) : rien n'est enregistré."""
    w = _Widener(cfg, http, companies, allow_paid, save)
    if cfg["discovery"]["auto"]:
        w.process(w.free_candidates(sites))
        w.read_waiting()
        w.process(w.web_search())
        w.read_waiting()
        logging.info(f"Élargissement : {w.result.tried} entreprise(s) essayée(s), {len(w.result.added)} ajoutée(s)")
    return w.result


class _Widener:
    def __init__(self, cfg, http, companies, allow_paid, save):
        self.cfg, self.http, self.save = cfg, http, save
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
        out: list[Candidate] = []
        # sans budget, les pistes en attente d'une recherche payante n'avanceraient pas ;
        # sinon elles laissent toujours la moitié des essais aux nouvelles
        sources = [(waiting, tries // 2 if self.paid else 0), (employers, tries),
                   ([Candidate(r["name"], r["url"], CATALOG) for r in catalog(self.cfg["location"]["countries"])], tries)]
        for source, limit in sources:
            for cand in source:
                if len(out) >= limit:
                    break
                if not self.known(cand.name, cand.url) and not any(same_name(cand.name, o.name) for o in out):
                    out.append(cand)
        return out

    def web_search(self) -> list[Candidate]:
        """Recherche web payante : autant de noms que le reste du budget permet d'en identifier."""
        budget = self.d["max_budget_usd"]
        if not self.paid or self.full() or not claude_query.can_afford(budget):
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
        return len(self.result.added) >= self.d["max_added_per_run"]

    def process(self, cands: list[Candidate]):
        if not cands:
            return
        self.result.tried += len(cands)
        with ThreadPoolExecutor(max_workers=self.cfg["pipeline"]["max_workers"]) as pool:
            trials = list(pool.map(self.try_free, cands))
        self.checked.update({t[0].url: t for t in trials if t[0].url})
        to_locate = []
        for cand, company, out in sorted(trials, key=lambda t: -self.matching(t[2])):
            if self.matching(out):
                self.add(cand, company, out)
            elif out and out.result.status == "error" and not out.result.blocked:
                self.remember(cand, leads.ERROR)
            elif (not out or out.result.upgradable) and (cand.origin != CATALOG or (out and out.relevant)):
                to_locate.append(cand)          # pas d'accès direct reconnu, mais piste sérieuse
            else:
                self.remember(cand, leads.NOTHING)
        order = [c.name for c in cands]         # pistes en attente et employeurs vus d'abord
        for cand in sorted(to_locate, key=lambda c: order.index(c.name)):
            self.locate(cand)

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

    def matching(self, out: Outcome | None) -> int:
        """Nombre d'offres qui justifient l'ajout : lues sans IA, titre et lieu convaincants."""
        if not out or out.result.status != "ok" or not out.result.board:
            return 0
        return sum(convincing(j, self.cfg) for j in out.relevant)

    def locate(self, cand: Candidate):
        """Recherche IA de l'API, si le budget la couvre ; sinon la piste attend."""
        if not self.can_locate:
            return self.wait_for_reading(cand)
        if not self.paid or self.full() or not claude_query.can_afford(self.locate_budget):
            return self.remember(cand, leads.PENDING)
        loc = ai_locate.locate(cand.name, cand.url, self.cfg, self.http, service.queries_for(self.cfg))
        if not loc.attempted:                   # IA indisponible : inutile d'insister ce soir
            self.paid = False
            self.result.error = loc.error
            return self.remember(cand, leads.PENDING)
        if not loc.board:
            # à défaut de page carrières connue, celle que l'IA a trouvée chez un ATS non reconnu
            page = cand.url or next((u for u in loc.urls if not jobsites.site_of(u)), None)
            return self.wait_for_reading(Candidate(cand.name, page, cand.origin))
        found = Candidate(cand.name, loc.url, cand.origin)
        if not loc.jobs:                        # API trouvée, momentanément indisponible
            return self.remember(found, leads.ERROR)
        company = store.new_company(loc.url, cand.name, store.AUTO)
        res = CheckResult(jobs=loc.jobs, board=loc.board.to_dict(), ai_locate=ai_locate.stamp(loc))
        out = Outcome(res, service.judge(company, res, self.cfg), ai_cost=loc.cost, ai_located=True)
        if self.matching(out):
            self.add(found, company, out)
        else:
            self.remember(found, leads.NOTHING)

    def wait_for_reading(self, cand: Candidate):
        if not self.can_read or not cand.url:
            return self.remember(cand, leads.NO_API)
        self.remember(cand, leads.TO_READ)      # recherche d'API déjà payée : on reprendra ici
        self.to_read.append(cand)

    def read_waiting(self):
        """Pages sans accès direct : lues par l'IA tant que le budget le permet. Les
        autres restent en attente pour un prochain run."""
        budget = self.cfg["collect"]["ai_fallback_budget_usd"]
        while self.can_read and self.to_read and self.paid and not self.full() and claude_query.can_afford(budget):
            self.read(self.to_read.pop(0))

    def read(self, cand: Candidate):
        _, company, out = self.checked.get(cand.url) or self.try_free(cand)
        if self.matching(out):                  # lisible sans IA depuis
            return self.add(cand, company, out)
        if not company or not out.result.needs_ai:
            return self.remember(cand, leads.NO_API)        # page qui refuse les robots : pas de lecture
        company["ai_locate"] = {"date": date.today().isoformat(), "found": False, "urls": []}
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
        if self.full():
            return self.remember(Candidate(cand.name, company["url"], cand.origin), leads.PENDING)
        service.record(company, out)
        if self.save and not store.mutate(lambda cs: store.add_company_obj(cs, company))[1]:
            return
        logging.info(f"Élargissement : {company['name']} ajoutée à l'essai ({cand.origin}, "
                     f"{service.api_label(out)}, {len(out.relevant)} offre(s) pertinente(s))")
        self.followed.append(company)
        self.result.added.append((company, out))

    def remember(self, cand: Candidate, status: str):
        self.closed.append({"name": cand.name, "url": cand.url, "status": status})     # pas deux fois ce soir
        if self.save:
            leads.remember(cand.name, cand.url, status)
