"""Radancy / TalentBrew (Ford, L'Oréal, Sanofi, Veolia, Chevron…).

Site carrières sur le domaine de l'entreprise ; la recherche est servie par
`GET {base}/search-jobs/results?CurrentPage=N&RecordsPerPage=100&Keywords=…`
qui renvoie du JSON dont `results` est le fragment HTML de la liste
(liens `…/{org}/{jobId}` avec `data-job-id`, titre en h2/h3, lieu
`job-location`)."""
import re
from urllib.parse import quote, urlsplit

from .base import Board, FetchError, Job, strip_html
from .registry import Provider, register

PAGE = 100
MAX_PAGES = 20
_MARK = re.compile(r"talentbrew|cdn\.radancy\.|id=\"search-results-list\"", re.I)
_Q = ("ActiveFacetID=0&CurrentPage={page}&RecordsPerPage={size}&Distance=50&RadiusUnitType=0"
      "&Keywords={kw}&Location=&ShowRadius=False&IsPagination=False&CustomFacetName=&FacetTerm="
      "&FacetType=0&SearchResultsModuleName=Search+Results&SearchFiltersModuleName=Search+Filters"
      "&SortCriteria=0&SortDirection=0&SearchType=5&PostalCode=&fc=&fl=&fcf=&afc=&afl=&afcf=")
_ITEM = re.compile(r'<a\b[^>]*href="(?P<href>[^"]+)"[^>]*data-job-id="(?P<id>\d+)"[^>]*>(?P<inner>.*?)</a>'
                   r'|<a\b[^>]*data-job-id="(?P<id2>\d+)"[^>]*href="(?P<href2>[^"]+)"[^>]*>(?P<inner2>.*?)</a>',
                   re.I | re.S)
_H = re.compile(r"<h\d[^>]*>(.*?)</h\d>", re.I | re.S)
_LOC = re.compile(r'class="[^"]*(?:job-location|job-info location)[^"]*"[^>]*>((?:(?!</a>|</li>|class="job-|class="search-results__|<button|</h\d).)*)', re.I | re.S)


def parse_results(html: str, origin: str) -> list[Job]:
    jobs, seen = [], set()
    matches = list(_ITEM.finditer(html))
    for i, m in enumerate(matches):
        href = m.group("href") or m.group("href2")
        jid = m.group("id") or m.group("id2")
        inner = m.group("inner") or m.group("inner2") or ""
        if jid in seen or "/job" not in href and "/emploi" not in href and "/empleo" not in href:
            continue
        h = _H.search(inner)
        # titre : h2/h3 dans le lien, sinon texte du lien (sans le lieu), sinon h2 juste avant
        title = strip_html(h.group(1)) if h else strip_html(re.sub(_LOC, "", inner))
        if not title:
            before = html[max(0, m.start() - 400):m.start()]
            hb = list(_H.finditer(before))
            title = strip_html(hb[-1].group(1)) if hb else ""
        if not title:
            continue
        seen.add(jid)
        end = matches[i + 1].start() if i + 1 < len(matches) else len(html)
        loc = _LOC.search(html, m.start(), end)
        location = strip_html(re.sub(r"<[^>]*$", "", loc.group(1))) if loc else ""
        location = re.sub(r"^(Site|Lieu|Location)\s*:\s*", "", location, flags=re.I)
        half = len(location) // 2
        if location and location[:half].strip() == location[half:].strip():   # « X X » (version mobile + bureau)
            location = location[:half].strip()
        url = href if href.startswith("http") else origin + href
        jobs.append(Job(title=title, url=url, location=location, extra={"id": jid}))
    return jobs


@register
class Radancy(Provider):
    name, label = "radancy", "Radancy (TalentBrew)"
    url_patterns: list = []

    def from_page(self, text, url):
        if not _MARK.search(text):
            return None
        u = urlsplit(url)
        seg = u.path.strip("/").split("/")[0] if u.path.strip("/") else ""
        prefix = f"/{seg}" if re.fullmatch(r"[a-z]{2}(-[a-z]{2})?", seg, re.I) else ""
        return Board(self.name, {"base": f"{u.scheme}://{u.netloc}{prefix}"})

    def fetch(self, board: Board, http, queries=None):
        base = board.params["base"]
        origin = "{0.scheme}://{0.netloc}".format(urlsplit(base))
        jobs, seen = [], set()
        for kw in (queries or [""]):
            for page in range(1, MAX_PAGES + 1):
                data = http.get_json(f"{base}/search-jobs/results?" + _Q.format(page=page, size=PAGE, kw=quote(kw)))
                if not isinstance(data, dict) or "results" not in data:
                    raise FetchError("Radancy : réponse inattendue", transient=False)
                items = parse_results(data.get("results") or "", origin)
                new = [j for j in items if j.url not in seen]
                seen.update(j.url for j in new)
                jobs += new
                if len(items) < PAGE or not new:
                    break
        return jobs
