import re
import time
from typing import Optional
from urllib.parse import quote

from .base import Board, FetchError, Job
from .registry import Provider, register

PAGE, MAX_JOBS = 20, 400


@register
class Workday(Provider):
    name, label = "workday", "Workday"
    # {tenant}.wd{N}.myworkdayjobs.com/[fr-CA/]{site}[/...]
    url_patterns = [re.compile(
        r"(?P<tenant>[\w-]+)\.(?P<wd>wd\d+)\.myworkdayjobs\.com"
        r"(?:/(?P<locale>[a-z]{2}(?:-[A-Za-z]{2})?)(?=/))?/(?P<site>[\w%-]+)", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"wday", "job", "details", "login"}

    def board_from_match(self, m):
        return {"tenant": m.group("tenant"), "wd": m.group("wd"), "site": m.group("site"),
                **({"locale": m.group("locale")} if m.group("locale") else {})}

    # Vérifié avant d'être retenu : un tenant derrière un défi anti-robot
    # (Cloudflare) laisse la détection essayer une autre source publique.
    needs_verify = True

    # 1re page lue par la vérification, réutilisée par le relevé qui suit
    # (une requête de moins vers un service qui limite sévèrement le débit)
    _first: dict = {}

    def verify(self, board, http):
        p = board.params
        api = f"https://{p['tenant']}.{p['wd']}.myworkdayjobs.com/wday/cxs/{p['tenant']}/{p['site']}/jobs"
        try:
            data = http.post_json(api, {"appliedFacets": {}, "limit": PAGE, "offset": 0, "searchText": ""})
            self._first[api] = (time.monotonic(), data)
        except FetchError as e:
            if e.status in (401, 404, 422):
                return False                 # tenant ou site inexistant
            return None                      # limité (429) / défi : indéterminé
        return True

    def _ignored(self, params):  # seul `site` peut être un faux positif
        return params["site"].casefold() in self.ignored_tokens

    def fetch(self, board: Board, http, queries=None):
        p = board.params
        host = f"{p['tenant']}.{p['wd']}.myworkdayjobs.com"
        api = f"https://{host}/wday/cxs/{p['tenant']}/{p['site']}/jobs"
        base = f"https://{host}" + (f"/{p['locale']}" if p.get("locale") else "") + f"/{p['site']}"
        # Un tenant Workday peut avoir des milliers d'offres : on interroge par
        # mot-clé (searchText) plutôt que de tout paginer.
        searches = queries or [""]
        seen, jobs = set(), []
        for q in searches:
            offset, total = 0, None
            while offset < MAX_JOBS:
                memo = self._first.pop(api, None) if (offset == 0 and not q) else None
                if memo and time.monotonic() - memo[0] < 120:
                    data = memo[1]
                else:
                    data = http.post_json(api, {"appliedFacets": {}, "limit": PAGE,
                                                "offset": offset, "searchText": q})
                postings = data.get("jobPostings", [])
                for j in postings:
                    path = j.get("externalPath", "")
                    if not path or path in seen:
                        continue
                    seen.add(path)
                    jobs.append(Job(
                        title=j.get("title", ""),
                        url=base + quote(path, safe="/-_.~"),
                        location=j.get("locationsText", ""),
                        posted=j.get("postedOn"),   # texte relatif ("Posted 3 Days Ago")
                    ))
                offset += PAGE
                # `total` n'est renseigné que sur la 1re page (0 ensuite) : on le retient.
                total = data.get("total") or total or 0
                if len(postings) < PAGE or offset >= total:
                    break
        return jobs


# ---------------------------------------------------------------------------
# Sonde par nom : l'entreprise est-elle cliente Workday ?
# Le robots.txt public d'un tenant liste ses sites carrières (Sitemap: …/{site}/siteMap.xml) ;
# un tenant inexistant répond 422. Un défi anti-robot (429) est un « on ne sait pas » :
# on passe au serveur suivant sans insister.
# serveurs existants, du plus courant au plus rare (wd2/4/6/101 n'existent pas)
SERVERS = ("wd1", "wd3", "wd5", "wd12", "wd10", "wd103", "wd108", "wd501", "wd502", "wd105", "wd102", "wd503")
_SECONDARY = re.compile(r"intern|student|grad|campus|internal|alumni|employee|referral|"
                        r"contingent|temp|universit|early|retire|staffing|agency", re.I)


def probe_sites(tenant: str, http) -> Optional[Board]:
    """Premier serveur où `tenant` publie un robots.txt de sites carrières.
    Retient le site principal (pas celui des stages / jeunes diplômés / interne)."""
    for wd in SERVERS:
        url = f"https://{tenant}.{wd}.myworkdayjobs.com/robots.txt"
        try:
            if hasattr(http, "peek"):
                status, txt = http.peek(url)
                if status != 200:
                    continue            # 422 : pas ce tenant ici ; 429 défi : on n'insiste pas
            else:
                _, txt = http.get_text(url)
        except FetchError:
            continue
        sites = re.findall(rf"{re.escape(tenant)}\.{wd}\.myworkdayjobs\.com/(?:[a-z]{{2}}-[A-Za-z]{{2}}/)?"
                           r"([\w%-]+)/siteMap\.xml", txt, re.I)
        sites = list(dict.fromkeys(sites))
        if not sites:
            continue
        main = next((s for s in sites if not _SECONDARY.search(s)), sites[0])
        return Board("workday", {"tenant": tenant, "wd": wd, "site": main})
    return None


def employer(board: Board, http, jobs: list) -> str:
    """Raison sociale publiée sur une fiche d'offre (« 609 Salesforce Taiwan Ltd. »)."""
    p = board.params
    for j in jobs[:2]:
        m = re.search(r"myworkdayjobs\.com(?:/[a-z]{2}-[A-Za-z]{2})?/[\w%-]+(/job/.+)$", j.url)
        if not m:
            continue
        try:
            d = http.get_json(f"https://{p['tenant']}.{p['wd']}.myworkdayjobs.com/wday/cxs/"
                              f"{p['tenant']}/{p['site']}{m.group(1)}")
            name = ((d or {}).get("hiringOrganization") or {}).get("name") or ""
            if name:
                return name
        except (FetchError, ValueError):
            continue
    return ""


def sample(board: Board, http) -> list:
    """1re page d'offres seulement (20) : assez pour juger, sans tout paginer."""
    p = board.params
    host = f"{p['tenant']}.{p['wd']}.myworkdayjobs.com"
    data = http.post_json(f"https://{host}/wday/cxs/{p['tenant']}/{p['site']}/jobs",
                          {"appliedFacets": {}, "limit": PAGE, "offset": 0, "searchText": ""})
    return [Job(title=j.get("title", ""), url=f"https://{host}/{p['site']}" + quote(j["externalPath"], safe="/-_.~"),
                location=j.get("locationsText", ""), posted=j.get("postedOn"))
            for j in (data or {}).get("jobPostings", []) if j.get("externalPath")]


def owned_by(org: str, tenant: str, name: Optional[str], site_url: str) -> bool:
    """Le tenant est-il celui de l'entreprise ? La raison sociale des offres fait foi
    (« 609 Salesforce Taiwan Ltd. » → Salesforce ; un homonyme est écarté) ; à défaut,
    le tenant doit être le nom complet de l'entreprise ou le libellé de son domaine."""
    from .identity import key, registrable, words
    full = key(name) if name else ""
    label = registrable(site_url).split(".")[0] if site_url else ""
    if org:
        wo = [w for w in words(org) if not w.isdigit()]
        wn = words(name) if name else []
        run = any(wo[i:i + len(wn)] == wn for i in range(len(wo))) if wn else False
        return run or (len(label) >= 4 and (label in wo or "".join(wo).startswith(label)))
    return len(tenant) >= 4 and tenant in (full, label)
