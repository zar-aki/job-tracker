"""Oracle Recruiting Cloud — « Candidate Experience » (Oracle, Dell, Honeywell,
JPMorgan, Technip Energies…).

La page (sur domaine de l'entreprise ou {x}.fa.{dc}.oraclecloud.com) cite le
numéro de site `CX_…` et l'hôte Oracle. API publique :
  GET https://{hôte}/hcmRestApi/resources/latest/recruitingCEJobRequisitions
      ?onlyData=true&finder=findReqs;siteNumber=CX_…,limit=100,offset=N[,keyword="…"]
Offres dans items[0].requisitionList, total dans items[0].TotalJobsCount."""
import re
from urllib.parse import quote, urlsplit

from .base import Board, FetchError, Job
from .registry import Provider, register

PAGE = 100   # maximum accepté par l'API
MAX_JOBS = 1500
_FA = re.compile(r"([\w-]+\.fa(?:\.[\w-]+)?\.oraclecloud\.com)", re.I)
_UI = re.compile(r"https?://([\w.-]+)/hcmUI/CandidateExperience/", re.I)
_SITE = re.compile(r"\b(CX(?:_\d+)?)\b")
_SITE_ANY = re.compile(r"siteNumber[\"']?\s*[:=]\s*[\"']?([\w-]+)|CandidateExperience/[a-z]{2}(?:-[A-Z]{2})?/sites/([\w-]+)", re.I)


@register
class OracleCX(Provider):
    name, label = "oraclecx", "Oracle Recruiting Cloud"
    url_patterns: list = []
    needs_verify = True

    def from_page(self, text, url):
        if "CandidateExperience" not in text and "oraclecloud.com" not in text and "/hcmUI/" not in url:
            return None
        named = [a or b for a, b in _SITE_ANY.findall(text)]    # CX_1001, CNRL-Professional…
        sites = [s for s in dict.fromkeys(named + _SITE.findall(text)) if s.upper().startswith("CX") or s in named]
        hosts = list(dict.fromkeys(_UI.findall(text) + _FA.findall(text)))
        if "/hcmUI/" in url:
            hosts.insert(0, urlsplit(url).netloc)
        hosts = [h for h in hosts if "oracleinfinity" not in h and "digitalassistant" not in h]
        if not sites or not hosts:
            return None
        return Board(self.name, {"hosts": ",".join(hosts[:3]), "sites": ",".join(sites[:3])})

    def _api(self, http, host, site, offset, kw=""):
        finder = f"findReqs;siteNumber={site},limit={PAGE},offset={offset},sortBy=POSTING_DATES_DESC"
        if kw:
            finder += f',keyword="{kw}"'
        d = http.get_json(f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
                          f"?onlyData=true&expand=requisitionList.secondaryLocations&finder={quote(finder, safe=';=,')}")
        try:
            it = d["items"][0]
            return it.get("requisitionList") or [], int(it.get("TotalJobsCount") or 0)
        except (KeyError, IndexError, TypeError, ValueError):
            raise FetchError("Oracle : réponse inattendue", transient=False)

    def _resolve(self, board, http):
        p = board.params
        if p.get("resolved"):
            return p["resolved"].split("|")
        down = refused = 0
        for host in p["hosts"].split(","):
            for site in p["sites"].split(","):
                try:
                    reqs, total = self._api(http, host, site, 0)
                except FetchError as e:
                    # page HTML d'indisponibilité (« Unplanned Outage »), 5xx, réseau : panne Oracle
                    if e.status is None or e.status >= 500 or "non-JSON" in str(e):
                        down += 1
                    else:
                        refused += 1
                    continue
                if reqs:
                    p["resolved"] = f"{host}|{site}"
                    return host, site
                refused += 1
        if down and not refused:
            raise FetchError("Oracle : service indisponible", transient=True)
        raise FetchError("Oracle : aucun site ne répond", transient=False)

    def verify(self, board, http):
        try:
            self._resolve(board, http)
            return True
        except FetchError as e:
            return None if e.transient else False   # panne : indéterminé, la détection garde la piste

    def fetch(self, board: Board, http, queries=None):
        host, site = self._resolve(board, http)
        jobs, seen = [], set()
        for kw in (queries or [""]):
            offset = 0
            while offset < MAX_JOBS:
                reqs, total = self._api(http, host, site, offset, kw)
                for r in reqs:
                    jid = str(r.get("Id"))
                    if jid in seen or not r.get("Title"):
                        continue
                    seen.add(jid)
                    jobs.append(Job(
                        title=r["Title"].strip(),
                        url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{jid}",
                        location=r.get("PrimaryLocation") or "",
                        posted=(r.get("PostedDate") or "")[:10] or None,
                        description=r.get("ShortDescriptionStr") or "",
                        remote=True if r.get("WorkplaceTypeCode") == "ORA_REMOTE" else None,
                        extra={"id": jid}))
                offset += len(reqs)
                if not reqs or offset >= total:
                    break
        return jobs
