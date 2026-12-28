"""Recherche d'offres sur Indeed par son connecteur officiel pour Claude.

Indeed n'a plus d'API publique de recherche et répond 403 au bot sur ses pages de
résultats, mais publie un connecteur (serveur MCP `mcp.indeed.com/claude/mcp`,
outil `search_jobs`), réservé à Claude. Le bot appelle déjà `claude -p` : il lui
fait lancer les recherches (mots-clés × lieux) et lit la réponse brute d'Indeed.

À connecter une fois, avec un compte Indeed :

    claude mcp add --transport http --scope user indeed https://mcp.indeed.com/claude/mcp
    claude mcp login indeed

(ou l'ajouter sur claude.ai → Connecteurs, si `claude` est connecté au même compte).

Particularités constatées : 10 offres au plus par recherche, sans pagination ni
filtre de date (des offres de plusieurs mois remontent : voir `max_age_days`), et
un lien `to.indeed.com/…` DIFFÉRENT à chaque appel pour la même offre — la
déduplication se fait donc sur le contenu (core/seen_jobs.py)."""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Optional

from core import claude_query
from core.models import Job

from . import SiteResult, is_remote

# Même outil, nommé selon l'origine du connecteur : `claude mcp add indeed` / claude.ai / session cloud
TOOLS = ["mcp__indeed__search_jobs", "mcp__claude_ai_Indeed__search_jobs", "mcp__Indeed__search_jobs"]
SETUP = ("connecteur non connecté : `claude mcp add --transport http --scope user indeed "
         "https://mcp.indeed.com/claude/mcp` puis `claude mcp login indeed`")

COUNTRY_CODES = {
    "france": "FR", "canada": "CA", "belgique": "BE", "belgium": "BE", "suisse": "CH", "switzerland": "CH",
    "luxembourg": "LU", "allemagne": "DE", "germany": "DE", "espagne": "ES", "spain": "ES", "italie": "IT",
    "italy": "IT", "pays bas": "NL", "netherlands": "NL", "portugal": "PT", "irlande": "IE", "ireland": "IE",
    "royaume uni": "GB", "united kingdom": "GB", "uk": "GB", "etats unis": "US", "états unis": "US",
    "united states": "US", "usa": "US", "us": "US", "autriche": "AT", "austria": "AT", "suède": "SE",
    "sweden": "SE", "danemark": "DK", "denmark": "DK", "pologne": "PL", "poland": "PL",
    "australie": "AU", "australia": "AU", "singapour": "SG", "singapore": "SG",
}


def country_code(name: str) -> Optional[str]:
    name = name.strip()
    if re.fullmatch(r"[A-Z]{2}", name):
        return "GB" if name == "UK" else name
    return COUNTRY_CODES.get(re.sub(r"[\W_]+", " ", name.casefold()).strip())


def places(cfg: dict) -> tuple[list[tuple[str, str]], Optional[str]]:
    """Lieux de recherche [(lieu, code pays)], ou une erreur de réglage. Par défaut :
    les villes de `location` et le télétravail, dans le pays de `location`."""
    c, loc = cfg["collect"]["indeed_connector"], cfg["location"]
    countries = [country_code(x) for x in loc["countries"]]
    default = (country_code(c["country"]) if c["country"] else
               countries[0] if len(countries) == 1 else None)
    if c["locations"]:
        out = []
        for item in c["locations"]:
            where, code = (item.get("where"), item.get("country")) if isinstance(item, dict) else (item, None)
            code = country_code(str(code)) if code else default
            if not where or not code:
                return [], f"collect.indeed_connector.locations : pays inconnu pour « {where or item} »"
            out.append((str(where), code))
        return out, None
    if not default:
        # « Paris » cherché au Canada donnerait Paris (Ontario) : on ne devine pas
        return [], ("collect.indeed_connector : préciser `country`, ou `locations` avec un pays par lieu "
                    "(plusieurs pays, ou pays non reconnu, dans `location.countries`)")
    out = [(city, default) for city in loc["cities"]] or [(c["country"] or loc["countries"][0], default)]
    if loc["remote_ok"]:
        out.append(("remote", default))
    return out, None


def searches(cfg: dict, today: Optional[date] = None) -> tuple[list[dict], Optional[str]]:
    """Recherches du jour : mots-clés × lieux, au plus `max_searches`. S'il y en a
    davantage, une tranche différente chaque jour, pour toutes les couvrir."""
    where, error = places(cfg)
    keywords = [k.strip() for k in cfg["profile"]["keywords"] if k.strip()]
    if error or not keywords:
        return [], error or "aucun mot-clé dans `profile.keywords`"
    every = [{"search": k, "location": w, "country_code": code} for k in keywords for w, code in where]
    cap = max(1, int(cfg["collect"]["indeed_connector"]["max_searches"]))
    if len(every) <= cap:
        return every, None
    start = (today or date.today()).toordinal() * cap % len(every)
    return (every + every)[start: start + cap], None


_FIELD = re.compile(r"^\s*\*\*(Job Title|Company|Location|Posted on|Job Type|Compensation|View Job URL):\*\*[ \t]*(.*)$", re.M)


def parse(text: str) -> Optional[list[Job]]:
    """Réponse de `search_jobs` → offres ; None si le format n'est pas reconnu."""
    try:
        data = json.loads(text)
        text = data["result"] if isinstance(data, dict) and isinstance(data.get("result"), str) else text
    except ValueError:
        pass
    jobs = []
    for block in re.split(r"(?=\*\*Job Title:\*\*)", text)[1:]:
        f = {k: ("" if v.strip() in ("N/A", "None") else v.strip()) for k, v in _FIELD.findall(block)}
        url = f.get("View Job URL", "")
        if not f.get("Job Title") or not re.match(r"https://([\w-]+\.)*indeed\.com/", url):
            continue
        try:
            posted = datetime.strptime(f.get("Posted on", ""), "%B %d, %Y").date().isoformat()
        except ValueError:
            posted = None
        place = f.get("Location", "")
        jobs.append(Job(title=f["Job Title"], url=url, company=f.get("Company", ""), location=place, posted=posted,
                        remote=is_remote(place),
                        extra={k: v for k, v in (("type", f.get("Job Type")), ("salary", f.get("Compensation"))) if v}))
    if not jobs and not re.search(r"no job results", text, re.I):
        return None
    return jobs


def recent(job: Job, max_age_days: int, today: Optional[date] = None) -> bool:
    """Offre publiée depuis moins de `max_age_days` (0 = pas de limite ; date inconnue = gardée)."""
    if not max_age_days or not job.posted:
        return True
    return date.fromisoformat(job.posted) >= (today or date.today()) - timedelta(days=max_age_days)


def collect(cfg: dict) -> SiteResult:
    """Lance les recherches du jour. À n'appeler que si Indeed et son connecteur sont activés."""
    c = cfg["collect"]["indeed_connector"]
    res = SiteResult("indeed", trust_location=c["trust_location"])
    calls, res.error = searches(cfg)
    if res.error:
        return res
    run = claude_query.call_tool(TOOLS, calls, cfg["ai"], c["budget_usd"], label="Indeed")
    res.cost_usd = run.cost_usd
    found, unread = {}, 0
    for args, text in run.results:
        if {k: args.get(k) for k in calls[0]} not in calls:
            logging.warning(f"Indeed : recherche non demandée ignorée ({args})")
            continue
        jobs = parse(text)
        if jobs is None:
            unread += 1
            continue
        for j in jobs:                          # même offre dans plusieurs recherches, lien différent
            if recent(j, c["max_age_days"]):
                found.setdefault((j.title.casefold(), j.company.casefold(), j.location.casefold()), j)
    res.jobs = list(found.values())
    if not run.results:
        state = {n: s for n, s in run.servers.items() if "indeed" in (n or "").casefold()}
        res.error = run.error or SETUP
        if not run.error and "connected" in state.values():
            res.error = "le connecteur Indeed est connecté mais aucune recherche n'a été lancée"
    elif unread:
        res.error = f"{unread} réponse(s) d'Indeed illisible(s) (format changé ?)"
    elif run.error:
        res.error = run.error
    elif len(run.results) < len(calls):
        logging.warning(f"Indeed : {len(run.results)} recherche(s) faite(s) sur {len(calls)}")
    logging.info(f"Indeed (connecteur) : {len(run.results)} recherche(s), {len(res.jobs)} offre(s) récente(s), "
                 f"coût ${run.cost_usd:.3f}")
    return res
