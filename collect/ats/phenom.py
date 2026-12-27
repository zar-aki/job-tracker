"""Phenom (careers.adobe.com, jobs.rbc.com, jobs.bmo.com…).

Les sites Phenom sont servis sur le domaine de l'entreprise. La page de
recherche contient `phApp.ddo` (identifiant du site `refNum`, langue) et
interroge `POST {origine}/widgets` (ddoKey « refineSearch »), qui accepte
jusqu'à 100 offres par page sans session."""
import json
import re
from urllib.parse import urlsplit

from .base import Board, FetchError, Job, strip_html
from .registry import Provider, register

PAGE = 100
MAX_JOBS = 3000
_REFNUM = re.compile(r'"refNum"\s*:\s*"([\w-]+)"')
_LOCALE = re.compile(r'"locale"\s*:\s*"([a-z]{2})_([a-z]{2})"', re.I)
_PATH = re.compile(r"^/([a-z]{2})/([a-z]{2})(?:/|$)", re.I)
_MARK = re.compile(r"cdn\.phenompeople\.com|phApp\.|assets\.phenompeople\.com", re.I)


def _site(text: str, url: str) -> dict:
    """refNum + langue/pays d'après la page ; chemin d'après l'URL (/ca/en)."""
    u = urlsplit(url)
    params = {"base": f"{u.scheme}://{u.netloc}"}
    m = _REFNUM.search(text)
    if m:
        params["refNum"] = m.group(1)
    p = _PATH.match(u.path)
    loc = _LOCALE.search(text)
    if loc:
        lang, country = loc.group(1).lower(), loc.group(2).lower()
    elif p:
        country, lang = p.group(1).lower(), p.group(2).lower()
    else:
        lang, country = "en", "us"
    params.update(lang=lang, country=country, path=f"/{country}/{lang}")
    return params


@register
class Phenom(Provider):
    name, label = "phenom", "Phenom"
    url_patterns: list = []

    def from_page(self, text, url):
        """Exige le marqueur Phenom ET l'identifiant de site : une simple image
        restée sur le CDN Phenom (Honeywell, passé à Oracle) ne suffit pas."""
        if _MARK.search(text) and _REFNUM.search(text):
            return Board(self.name, _site(text, url))
        return None

    def _resolve(self, board: Board, http) -> dict:
        """refNum absent (page d'accueil sans phApp) : lu sur la page de recherche."""
        p = dict(board.params)
        if not p.get("refNum"):
            final, text = http.get_text(f"{p['base']}{p['path']}/search-results")
            p.update(_site(text, final))
            if not p.get("refNum"):
                raise FetchError("Phenom : refNum introuvable", transient=False)
        return p

    def _search(self, p: dict, http, keywords: str, offset: int):
        body = {"lang": f"{p['lang']}_{p['country']}", "deviceType": "desktop", "country": p["country"],
                "pageName": "search-results", "ddoKey": "refineSearch", "sortBy": "", "subsearch": "",
                "from": offset, "jobs": True, "counts": False, "all_fields": [], "size": PAGE,
                "clearAll": False, "jdsource": "facets", "isSliderEnable": False, "siteType": "external",
                "keywords": keywords, "global": True, "selected_fields": {}, "locationData": {},
                "refNum": p["refNum"]}
        data = http.post_json(f"{p['base']}/widgets", body)
        try:
            rs = data["refineSearch"]
            return rs["data"]["jobs"], int(rs.get("totalHits") or 0)
        except (KeyError, TypeError, ValueError):
            raise FetchError("Phenom : réponse inattendue", transient=False)

    def _job(self, p: dict, j: dict) -> Job:
        jid = j.get("jobId") or j.get("reqId") or j.get("jobSeqNo")
        loc = j.get("location") or j.get("cityStateCountry") or ", ".join(
            x for x in (j.get("city"), j.get("state"), j.get("country")) if x)
        posted = j.get("postedDate") or j.get("dateCreated")
        return Job(title=j.get("title", "").strip(), url=f"{p['base']}{p['path']}/job/{jid}",
                   location=loc, posted=posted[:10] if isinstance(posted, str) else None,
                   description=strip_html(j.get("descriptionTeaser") or ""),
                   extra={"id": str(jid)})

    def fetch(self, board: Board, http, queries=None):
        p = self._resolve(board, http)
        jobs, seen = [], set()
        for kw in (queries or [""]):
            offset = 0
            while offset < MAX_JOBS:
                items, total = self._search(p, http, kw, offset)
                for j in items:
                    job = self._job(p, j)
                    if job.title and job.url not in seen:
                        seen.add(job.url)
                        jobs.append(job)
                offset += PAGE
                if len(items) < PAGE or offset >= total:
                    break
        return jobs
