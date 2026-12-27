"""Sites carrières maison de très grands employeurs, à l'API publique simple.

* Amazon : GET amazon.jobs/en/search.json (JSON).
* Apple : jobs.apple.com/{locale}/search?page=N — résultats inclus dans la page
  (`__staticRouterHydrationData`), 20 par page.
* Google : google.com/about/careers/applications/jobs/results?page=N — HTML
  rendu côté serveur, 20 par page."""
import json
import re
from urllib.parse import quote

from .base import Board, FetchError, Job, strip_html
from .registry import Provider, register

MAX_PAGES = 15


@register
class Amazon(Provider):
    name, label = "amazon", "Amazon Jobs"
    url_patterns = [re.compile(r"(?P<site>amazon)\.jobs", re.I)]

    def board_from_match(self, m):
        return {"site": "amazon.jobs"}

    def fetch(self, board, http, queries=None):
        jobs, seen = [], set()
        for q in (queries or [""]):
            for page in range(MAX_PAGES if q else 10):
                d = http.get_json(f"https://www.amazon.jobs/en/search.json?offset={page * 100}"
                                  f"&result_limit=100&sort=recent&base_query={quote(q)}")
                items = d.get("jobs") or []
                for j in items:
                    url = "https://www.amazon.jobs" + j.get("job_path", "")
                    if url in seen or not j.get("title"):
                        continue
                    seen.add(url)
                    jobs.append(Job(title=j["title"], url=url,
                                    location=j.get("normalized_location") or j.get("location") or "",
                                    posted=None, description=strip_html(j.get("description_short") or ""),
                                    extra={"id": str(j.get("id_icims") or j.get("id"))}))
                if len(items) < 100:
                    break
        return jobs


_HYDRA = re.compile(r'__staticRouterHydrationData\s*=\s*JSON\.parse\((".*?")\);', re.S)


@register
class Apple(Provider):
    name, label = "apple", "Apple Jobs"
    url_patterns = [re.compile(r"jobs\.apple\.com(?:/(?P<locale>[a-z]{2}-[a-z]{2}))?", re.I)]

    def board_from_match(self, m):
        return {"locale": (m.group("locale") or "en-us").lower()}

    def fetch(self, board, http, queries=None):
        loc = board.params.get("locale", "en-us")
        jobs, seen = [], set()
        for q in (queries or [""]):
            for page in range(1, MAX_PAGES + 1):
                _, t = http.get_text(f"https://jobs.apple.com/{loc}/search?page={page}"
                                     + (f"&search={quote(q)}" if q else ""))
                m = _HYDRA.search(t)
                if not m:
                    raise FetchError("Apple : données de page absentes", transient=False)
                try:
                    data = json.loads(json.loads(m.group(1)))
                    items = data["loaderData"]["search"]["searchResults"] or []
                except (ValueError, KeyError, TypeError):
                    raise FetchError("Apple : format inattendu", transient=False)
                for j in items:
                    pid = j.get("positionId") or j.get("id")
                    url = f"https://jobs.apple.com/{loc}/details/{pid}/{j.get('transformedPostingTitle', '')}"
                    if url in seen:
                        continue
                    seen.add(url)
                    locs = [l.get("name") for l in j.get("locations") or [] if l.get("name")]
                    jobs.append(Job(title=j.get("postingTitle", ""), url=url, location="; ".join(locs[:3]),
                                    posted=(j.get("postDateInGMT") or "")[:10] or None,
                                    description=strip_html(j.get("jobSummary") or "")[:1500],
                                    extra={"id": str(pid)}))
                if len(items) < 20:
                    break
        return jobs


_G_ITEM = re.compile(r"<li class=\"[^\"]*\"\s+ssk='[^']*?:(\d{8,})'>(.*?)(?=<li class=\"[^\"]*\"\s+ssk=|</ul>)", re.S)
_G_TITLE = re.compile(r"<h3[^>]*>(.*?)</h3>", re.S)
_G_LOC = re.compile(r">place</i>\s*<span[^>]*>(.*?)</span>", re.S)


@register
class Google(Provider):
    name, label = "google", "Google Careers"
    url_patterns = [re.compile(r"(?P<site>careers\.google\.com|google\.com/about/careers)", re.I)]

    def board_from_match(self, m):
        return {"site": "google"}

    def fetch(self, board, http, queries=None):
        base = "https://www.google.com/about/careers/applications/jobs/results"
        jobs, seen = [], set()
        for q in (queries or [""]):
            for page in range(1, MAX_PAGES + 1):
                _, t = http.get_text(f"{base}?page={page}" + (f"&q={quote(q)}" if q else ""))
                items = _G_ITEM.findall(t)
                for jid, chunk in items:
                    title = _G_TITLE.search(chunk)
                    if not title or jid in seen:
                        continue
                    seen.add(jid)
                    locs = [strip_html(x) for x in _G_LOC.findall(chunk)]
                    jobs.append(Job(title=strip_html(title.group(1)), url=f"{base}/{jid}",
                                    location="; ".join(locs), extra={"id": jid}))
                if len(items) < 20:
                    break
        return jobs


@register
class IBM(Provider):
    """IBM : POST www-api.ibm.com/search/api/v2 (appId « careers »), 100 par page."""
    name, label = "ibm", "IBM Careers"
    url_patterns = [re.compile(r"(?P<site>careers\.ibm\.com|ibm\.com/careers)", re.I)]
    MAX_JOBS = 1000

    def board_from_match(self, m):
        return {"site": "ibm"}

    def fetch(self, board, http, queries=None):
        jobs, seen = [], set()
        for q in (queries or [""]):
            offset = 0
            while offset < self.MAX_JOBS:
                body = {"appId": "careers", "scopes": ["careers2"], "query": {"bool": {"must": []}},
                        "size": 100, "from": offset, "sort": [{"_score": "desc"}, {"pageviews": "desc"}],
                        "lang": "zz", "localeSelector": {}, "sm": {"query": q, "lang": "zz"},
                        "_source": ["_id", "title", "url", "description", "field_keyword_19"]}
                d = http.post_json("https://www-api.ibm.com/search/api/v2", body)
                try:
                    hits = d["hits"]["hits"]
                    total = int(d["hits"]["total"]["value"])
                except (KeyError, TypeError, ValueError):
                    raise FetchError("IBM : réponse inattendue", transient=False)
                for h in hits:
                    s = h.get("_source") or {}
                    if not s.get("title") or s.get("url") in seen:
                        continue
                    seen.add(s.get("url"))
                    jid = (re.search(r"jobId=(\d+)", s.get("url", "")) or [None, h.get("_id")])[1]
                    jobs.append(Job(title=s["title"], url=s["url"], location=s.get("field_keyword_19") or "",
                                    description=s.get("description") or "", extra={"id": str(jid)}))
                offset += len(hits)
                if not hits or offset >= total:
                    break
        return jobs
