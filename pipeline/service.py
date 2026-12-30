"""Opérations unitaires de l'orchestrateur, partagées entre le run quotidien
et les commandes Telegram : l'interface n'appelle que ce module (et le stockage)."""
from __future__ import annotations

import logging
from datetime import date, timedelta
from dataclasses import dataclass, field

from collect import ai_fallback, ai_locate, ats, jobsites, quality
from collect.ats import Http
from collect.jobsites import SITES, SiteResult, email_alerts, indeed_connector
from collect.tracker import CheckResult, check_company, learn_recipe
from core import claude_query
from core import company_store as store
from core import leads_store as leads
from core.models import Job
from discovery import discover_companies
from collect import details
from match import convincing, filter_jobs, screen, title_matches

JOBSITES = SITES                   # sites d'emploi {clé: nom}, pour l'interface
# Page lue par l'IA (payante) : (dernière nouvelle offre il y a moins de N jours, relue tous les M jours)
READ_EVERY = ((7, 1), (15, 3))
READ_RARELY = 7                    # aucune nouvelle offre depuis plus longtemps


@dataclass
class Outcome:
    result: CheckResult
    relevant: list[Job] = field(default_factory=list)
    ai_used: bool = False          # repli IA : offres lues par l'IA
    ai_cost: float = 0.0
    ai_located: bool = False       # API trouvée par la recherche IA ponctuelle
    postponed: bool = False        # lecture par l'IA reportée faute de budget
    waiting: bool = False          # lue par l'IA, mais pas ce soir (voir reading_due)
    n_new: int = 0                 # offres jamais envoyées, parmi les pertinentes
    kept: bool = False             # /add d'une entreprise trouvée par le bot : gardée définitivement


def queries_for(cfg: dict) -> list[str]:
    """Mots-clés transmis aux API qui savent chercher côté serveur (Workday)."""
    return list(cfg["profile"].get("keywords") or [])


def _upgrade_due(company: dict, res: CheckResult, retry_days: int) -> bool:
    """Chercher une meilleure source ? Toujours s'il n'y a aucune offre (page non
    reconnue ou refusée) ; pour une source médiocre, une fois par `retry_days`."""
    if res.status == "error" and not res.blocked:
        return False                     # panne passagère : on réessaie au prochain run
    if res.status == "ok" and quality.satisfactory(res.board and res.board["type"], res.jobs):
        return False
    if res.status == "ok" and res.board and quality.tier(res.board["type"]) == "A" and not res.jobs:
        return False                     # API officielle vide : sans doute aucun poste ouvert
    if not res.jobs:
        return True
    last = company.get("upgrade")
    try:
        return not last or date.fromisoformat(last["date"]) <= date.today() - timedelta(days=retry_days)
    except (KeyError, ValueError):
        return True


def judge(company: dict, res: CheckResult, cfg: dict) -> list[Job]:
    """Offres du relevé qui correspondent au profil (critère plus strict pour une
    entreprise ajoutée par le bot)."""
    relevant = filter_jobs(res.jobs, cfg) if res.status == "ok" else []
    if company["added_by"] == store.AUTO:
        relevant = [j for j in relevant if convincing(j, cfg)]
    for j in relevant:
        j.company = j.company or company["name"]
    return relevant


def evaluate(company: dict, cfg: dict, http: Http, allow_ai: bool = True,
             allow_learn: bool = True, allow_reading: bool | None = None) -> Outcome:
    """Contrôle une entreprise de bout en bout, la QUALITÉ d'abord, le COÛT ensuite :

    1. détection gratuite (API officielle, puis JSON du site, puis sitemap / liste HTML) ;
    2. si la source est absente ou médiocre (voir collect/quality.py) :
       a. recherche IA de l'API (palier A, mémorisée ; nombre d'essais limité) ;
       b. apprentissage par navigateur (palier B, gratuit mais lourd) ;
       on garde la meilleure source ;
    3. toujours rien → repli IA (palier D, payé à chaque run) ; `allow_reading=False` :
       laissé à l'appelant, qui décide de l'ordre des dépenses (run quotidien) ;
    4. filtrage local."""
    c = cfg["collect"]
    refusal = jobsite_refusal(company["url"])
    if refusal:                              # jamais interrogé par le bot
        return Outcome(CheckResult(status="unsupported", error=refusal))
    learn = allow_learn and c["learning_enabled"]
    use_ai = allow_ai and c["ai_locate_enabled"]
    res = check_company(company, http, queries_for(cfg))
    cost, located, searched = 0.0, False, True
    if _upgrade_due(company, res, c["ai_locate_retry_days"]):
        if not (learn or use_ai):
            res.upgradable = True        # pool parallèle : la recherche se fera en séquentiel
        else:
            res.upgrade = {"date": date.today().isoformat(),
                           "from": res.board["type"] if res.board and res.jobs else None}
            best_ats = res.board["type"] if res.board and res.jobs else None
            if use_ai and ai_locate.due(company, cfg):
                logging.info(f"{company['name']}: source absente ou médiocre, recherche IA de l'API")
                loc = ai_locate.locate(company["name"], company["url"], cfg, http, queries_for(cfg))
                cost, searched = loc.cost, loc.attempted
                waiting = bool(loc.board) and not loc.jobs and not res.jobs
                better = bool(loc.board) and quality.better(loc.board.ats, loc.jobs, best_ats, res.jobs)
                if searched:                 # sinon (budget épuisé) : à refaire dès le prochain run
                    res.ai_locate = ai_locate.stamp(loc, company, kept=waiting or better)
                if waiting:
                    # API trouvée mais momentanément limitée : mémorisée, relevée au prochain run
                    res.status, res.error, res.board, res.needs_ai = "error", loc.error, loc.board.to_dict(), False
                    return Outcome(res, [], ai_cost=cost, ai_located=True)
                if better:
                    logging.info(f"{company['name']}: API {loc.board.ats} trouvée par l'IA, mémorisée")
                    res.status, res.error, res.jobs, res.needs_ai = "ok", None, loc.jobs, False
                    res.board, best_ats, located = loc.board.to_dict(), loc.board.ats, True
            # jamais de navigateur sur une page qui refuse les robots
            if learn and not res.blocked and not quality.satisfactory(best_ats, res.jobs):
                try:
                    got = learn_recipe(company, http, queries_for(cfg))
                except Exception:            # page au contenu imprévu : ne pas perdre la recherche déjà payée
                    logging.exception(f"{company['name']}: apprentissage par navigateur interrompu")
                    got = None
                if got and got.jobs and quality.better(got.board["type"], got.jobs, best_ats, res.jobs):
                    logging.info(f"{company['name']}: recette apprise par navigateur retenue")
                    res.status, res.error, res.jobs, res.needs_ai = "ok", None, got.jobs, False
                    res.board, res.learned, best_ats, located = got.board, True, got.board["type"], False
            res.upgrade["to"] = best_ats
            if not searched and not quality.satisfactory(best_ats, res.jobs):
                res.upgrade = None
    out = Outcome(res, judge(company, res, cfg), ai_cost=cost, ai_located=located)
    for j in res.jobs:                       # texte complet : ne sert qu'à juger l'offre
        j.description = ""
    if needs_reading(out, cfg) and (allow_ai if allow_reading is None else allow_reading):
        return read_by_ai(company, out, cfg)
    return out


def needs_reading(out: Outcome, cfg: dict) -> bool:
    """Aucun accès direct aux offres : seule l'IA peut lire la page."""
    return out.result.needs_ai and cfg["collect"]["ai_fallback_enabled"]


def read_by_ai(company: dict, out: Outcome, cfg: dict) -> Outcome:
    """Repli IA : complète un contrôle resté sans source."""
    res, name = out.result, company["name"]
    if not claude_query.can_afford(cfg["collect"]["ai_fallback_budget_usd"]):
        res.status, res.error, out.postponed = "error", "lecture par l'IA reportée (budget du run atteint)", True
        return out
    logging.info(f"{name}: aucune source, repli IA")
    jobs, cost, err = ai_fallback.query(name, company["url"], cfg)
    if err and not jobs:
        res.status, res.error = "error", err
    else:
        res.status, res.error, res.jobs = "ok", None, jobs
    if res.status == "ok" or cost:
        res.ai_read = date.today().isoformat()
    res.board = None   # pas d'API : on retentera la détection au prochain run
    out.relevant = filter_jobs(jobs, cfg, prefiltered=True) if res.status == "ok" else []
    out.ai_used, out.ai_cost = True, out.ai_cost + cost
    return out


def _recent(day: str | None, days: int) -> bool:
    return bool(day) and date.fromisoformat(day) > date.today() - timedelta(days=days)


def worth_paying(company: dict, out: Outcome, cfg: dict) -> bool:
    """Mérite-t-elle une dépense (IA) ou un navigateur pour être mieux lue ? Toujours si
    l'utilisateur l'a ajoutée. Ajoutée par le bot : si elle a donné une offre récemment,
    ou si elle en a une au bon titre dont il ne manque que le lieu."""
    if company["added_by"] != store.AUTO or _recent(company["stats"]["last_hit_at"], cfg["discovery"]["trial_days"]):
        return True
    return any(not j.location.strip() and title_matches(j, cfg) for j in out.result.jobs)


def reading_due(company: dict) -> bool:
    """La page payante doit-elle être relue ce soir ? D'autant plus souvent que
    l'entreprise a donné une NOUVELLE offre récemment (ou vient d'être ajoutée) : relire
    chaque nuit une page qui ne change pas prive de budget la recherche d'accès gratuits."""
    if not company.get("ai_read"):
        return True
    s = company["stats"]
    last_new = s.get("last_new_at", s["last_hit_at"]) or company["added_at"]     # fiche ancienne : à défaut
    every = next((every for days, every in READ_EVERY if _recent(last_new, days)), READ_RARELY)
    return not _recent(company["ai_read"], every)


def jobsite_refusal(url: str) -> str | None:
    """Explication si `url` est une page LinkedIn ou Indeed, sinon None."""
    site = jobsites.site_of(url)
    if not site:
        return None
    return (f"{SITES[site]} refuse les robots : suis-le par ses alertes e-mail (README, « LinkedIn et Indeed »), "
            "ou ajoute la page carrières de l'entreprise")


@dataclass
class SiteOutcome:
    """Bilan d'un site d'emploi pour le run, tous canaux confondus."""
    site: str                      # clé de SITES
    label: str
    total: int = 0                 # offres lues
    relevant: list[Job] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    note: str | None = None
    cost_usd: float = 0.0


MAIL, CONNECTOR = "alertes e-mail", "connecteur"


def jobsite_channels(cfg: dict, allow_ai: bool = True) -> dict[str, list[str]]:
    """Sites ACTIVÉS (`collect.jobsites`) et leurs canaux utilisables :
    {"linkedin": ["alertes e-mail"], "indeed": []}. Liste vide = activé mais rien
    de configuré ; site absent = désactivé, jamais consulté."""
    c = cfg["collect"]
    out: dict[str, list[str]] = {}
    for site in SITES:
        if not c["jobsites"][site]:
            continue
        out[site] = [MAIL] if email_alerts.credentials() and c["email_alerts"]["senders"].get(site) else []
        if site == "indeed" and allow_ai and c["indeed_connector"]["enabled"]:
            out[site].append(CONNECTOR)
    return out


def jobsite_problem(site: str, cfg: dict) -> str | None:
    """Pourquoi ce site ne peut pas être consulté (None : tout est prêt)."""
    channels = jobsite_channels(cfg)
    if site not in channels:
        return f"désactivé : mettre `collect.jobsites.{site}: true` dans config.local.yaml"
    if not channels[site]:
        return "activé, mais rien à lire : renseigner MAIL_USER et MAIL_APP_PASSWORD dans .env" + (
            ", ou activer collect.indeed_connector" if site == "indeed" else "")
    return None


def check_jobsites(cfg: dict, allow_ai: bool = True, only: str | None = None) -> list[SiteOutcome]:
    """Sites d'emploi activés : récupère puis filtre les offres de chaque canal.
    Les alertes e-mail passent en premier : leurs liens Indeed sont stables."""
    active = {s: ch for s, ch in jobsite_channels(cfg, allow_ai).items() if only in (None, s)}
    results = [SiteResult(s, error=jobsite_problem(s, cfg)) for s in active if jobsite_problem(s, cfg)]
    by_mail = [s for s, ch in active.items() if MAIL in ch]
    if by_mail:
        results += email_alerts.collect(cfg["collect"]["email_alerts"], by_mail)
    if CONNECTOR in active.get("indeed", []):
        results.append(indeed_connector.collect(cfg))
    outcomes: dict[str, SiteOutcome] = {}
    for res in results:
        out = outcomes.setdefault(res.site, SiteOutcome(res.site, SITES[res.site]))
        kept = filter_jobs(res.jobs, cfg, trust_location=res.trust_location)
        for j in kept:
            j.source = out.label
        out.total += len(res.jobs)
        out.relevant += kept
        out.cost_usd += res.cost_usd
        out.note = out.note or res.note
        if res.error:
            out.errors.append(res.error)
    for out in outcomes.values():
        out.relevant.sort(key=lambda j: (j.score, j.posted or ""), reverse=True)
    return list(outcomes.values())


def api_label(outcome_or_type) -> str:
    """Nom lisible de la source d'offres (« API Workday », « repli IA »…)."""
    if isinstance(outcome_or_type, Outcome):
        res = outcome_or_type.result
        if outcome_or_type.ai_used:
            return "repli IA"
        if res.board and outcome_or_type.ai_located:
            return f"API {ats.label(res.board['type'])}, trouvée par l'IA"
        return f"API {ats.label(res.board['type'])}" if res.board else "?"
    return ats.label(outcome_or_type) if outcome_or_type else "—"


def record(company: dict, out: Outcome):
    """Reporte le résultat d'un contrôle sur la fiche de l'entreprise."""
    s = company["stats"]
    if out.waiting:                # pas lue ce soir : le dernier bilan reste valable
        company["ats"] = None
        company.update({k: v for k, v in (("ai_locate", out.result.ai_locate), ("upgrade", out.result.upgrade)) if v})
        return
    s.setdefault("last_new_at", s["last_hit_at"])
    res, errors = out.result, s["consecutive_errors"]
    store.record_check(company, res.status, res.error, len(res.jobs), len(out.relevant), res.board,
                       res.ai_locate, res.upgrade, res.ai_read)
    if out.postponed:
        s["consecutive_errors"] = errors      # pas une panne
        company.setdefault("postponed_since", date.today().isoformat())      # passera en premier
    elif out.ai_used or res.board:
        company.pop("postponed_since", None)
    if out.n_new:
        s["last_new_at"] = date.today().isoformat()


def save_search(company: dict, out: Outcome):
    """Enregistre aussitôt une recherche payante de l'API : si le run est interrompu avant
    la fin, elle n'est ni perdue ni repayée. (Le reste est noté à la fin, avec l'envoi.)"""
    def update(companies):
        live = next((c for c in companies if c["url"] == company["url"]), None)
        if live:
            live["ai_locate"] = out.result.ai_locate
            if out.ai_located:
                live["ats"] = out.result.board
    if out.result.ai_locate:
        store.mutate(update)


def screen_offers(outcomes: list, queue: list[Job], cfg: dict, http: Http, seen_urls: set,
                  allow_ai: bool = True, save: bool = True) -> tuple[list[Job], list[Job]]:
    """Second tri des offres pas encore envoyées, celles reportées d'abord. Retire de chaque
    `relevant` (entreprises et sites d'emploi) les écartées et les reportées. Retourne
    (offres reportées un soir précédent et maintenant retenues, nouvelle file d'attente)."""
    if not screen.enabled(cfg):
        return [j for j in queue if j.url not in seen_urls], []
    waiting = {j.url: j for j in queue if j.url not in seen_urls}
    candidates = dict(waiting)
    for out in outcomes:
        for j in out.relevant:
            if j.url not in seen_urls:
                if j.url in waiting:
                    j.extra.update(waiting[j.url].extra)
                candidates[j.url] = j
    try:
        rejected, deferred = screen.screen(list(candidates.values()), cfg,
                                           lambda j: details.description(j, http), allow_ai, save)
    except Exception:                       # rien n'est envoyé sans avoir été trié, rien n'est perdu
        logging.exception("second tri interrompu : offres reportées")
        rejected, deferred = set(), set(candidates)
    logging.info(f"Second tri : {len(candidates)} offre(s) examinée(s), {len(rejected)} écartée(s), "
                 f"{len(deferred)} reportée(s)")
    tonight = set()
    for out in outcomes:
        out.relevant = [j for j in out.relevant if j.url not in rejected | deferred]
        tonight.update(j.url for j in out.relevant)
    late = [j for url, j in candidates.items() if url in waiting and url not in tonight | rejected | deferred]
    return late, [j for url, j in candidates.items() if url in deferred]


def remove_company(ref: str) -> dict | None:
    """Retire une entreprise à la demande de l'utilisateur : elle ne sera plus reproposée."""
    c = store.mutate(lambda cs: store.remove_company(cs, ref))
    if c:
        leads.remember(c["name"], c["url"], leads.REFUSED)
    return c


def add_company(url: str, name: str | None, cfg: dict, http: Http,
                added_by: str = "telegram") -> tuple[dict, Outcome, bool]:
    """Crée l'entreprise, la contrôle aussitôt (aperçu) puis l'enregistre.
    Retourne (entreprise, résultat du contrôle, créée ?) — False si déjà suivie
    (par le bot : elle est alors gardée définitivement)."""
    company = store.new_company(url, name, added_by=added_by)
    outcome = Outcome(CheckResult())

    def keep(companies):                     # déjà suivie : pas de contrôle, il peut être payant
        live = store.find(companies, company["url"])
        if live and live["added_by"] == store.AUTO:
            live["added_by"], outcome.kept = added_by, True
        return live
    live = store.mutate(keep, cfg)
    if live:
        return live, outcome, False
    outcome = evaluate(company, cfg, http)
    record(company, outcome)
    live, created = store.mutate(lambda cs: store.add_company_obj(cs, company))
    return live, outcome, created


@dataclass
class Suggestion:
    name: str
    careers_url: str | None
    api: str | None = None        # ATS reconnu sur la page, si vérifié
    error: str | None = None
    reason: str | None = None     # justification donnée par l'IA


def discover(cfg: dict, http: Http) -> tuple[list[Suggestion], float, str | None]:
    """Découverte → vérification de chaque page carrières proposée (API reconnue ?).
    Rien n'est ajouté : l'utilisateur choisit. Retourne (suggestions, coût, erreur)."""
    companies = store.load_companies(cfg)
    known = {c["name"] for c in companies} | {l["name"] for l in leads.load() if l["status"] == leads.REFUSED}
    known_urls = {store.normalize_url(c["url"]) for c in companies}
    with claude_query.purse(claude_query.DISCOVERY):
        found, cost, error = discover_companies(cfg, known)
    out = []
    for d in found:
        sug = Suggestion(d["name"], d["careers_url"], reason=d.get("reason"))
        if sug.careers_url and store.normalize_url(sug.careers_url) in known_urls:
            continue                      # même page carrières qu'une entreprise suivie
        if sug.careers_url:
            try:
                board = ats.detect(sug.careers_url, http, sug.name)
                sug.api = ats.label(board.ats) if board else None
            except ats.FetchError as e:
                if e.status in (404, 410):  # adresse devinée par l'IA : écartée, l'entreprise reste
                    logging.info(f"Découverte : page carrières inexistante pour {sug.name!r} : {sug.careers_url}")
                    sug.careers_url = None
                else:
                    sug.error = str(e)
        out.append(sug)
    return out, cost, error
