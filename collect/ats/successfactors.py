"""SAP SuccessFactors « Career Site Builder » (RMK / jobs2web) : sites carrières
rendus côté serveur, recherche à `/search/?q=…&startrow=N`, ex. careers.kinectrics.com."""
import html
import re
from datetime import datetime
from urllib.parse import quote, unquote, urlsplit

from .base import Board, FetchError, Job, read_query, strip_html
from .registry import Provider, register

MAX_PAGES = 20
_MARKERS = re.compile(r"rmkcdn\.successfactors\.com|jobs2web\.com|rmk-map-\d+\.jobs2web", re.I)
_ROW = re.compile(r'<tr[^>]*class="data-row"[^>]*>(.*?)</tr>', re.S)
_LINK = re.compile(r'<a[^>]*class="jobTitle-link[^"]*"[^>]*href="([^"]+)"[^>]*>([^<]*)</a>|'
                   r'<a[^>]*href="([^"]+)"[^>]*class="jobTitle-link[^"]*"[^>]*>([^<]*)</a>', re.S)
_LOC = re.compile(r'<span class="jobLocation[^"]*">\s*(.*?)\s*</span>', re.S)
_DATE = re.compile(r'<span class="jobDate">\s*(.*?)\s*</span>', re.S)
# Mise en page « tuiles » (careers.ovhcloud.com) : <li class="job-tile …">
_TILE = re.compile(r'<li[^>]*class="job-tile[^"]*"[^>]*>(.*?)(?=<li[^>]*class="job-tile|</ul>)', re.S)
_TILE_LOC = re.compile(r'id="[^"]*-section-(?:location|multilocation|city)-value"[^>]*>\s*([^<]{2,120})<'
                       r'|class="[^"]*\blocation\b[^"]*"[^>]*>(?:\s*<[^>]+>)*\s*([^<]{2,120})<', re.S)
_CSRF = re.compile(r'(?:CSRFToken|csrfToken)["\']?\s*[:=]\s*["\']([\w-]{16,})')
_LOCALE = re.compile(r'locale["\']?\s*[:=]\s*["\']([a-z]{2}_[A-Z]{2})')


def _iso(s: str):
    try:
        return datetime.strptime(s.strip(), "%b %d, %Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _city(href: str, title: str) -> str:
    """Tuile sans lieu (La Poste) : ville placée avant l'intitulé dans l'adresse,
    /job/PARIS-Gestionnaire-Middle-Office-75015/137… → « PARIS »."""
    slug = re.search(r"/job/([^/]+)/\d", unquote(href))
    words, start = slug.group(1).split("-") if slug else [], re.findall(r"\w+", title.casefold())[:2]
    for i in range(1, min(6, len(words) - 1)):
        if start and re.findall(r"\w+", " ".join(words[i:]).casefold())[:2] == start:
            return " ".join(words[:i])
    return ""


@register
class SuccessFactors(Provider):
    name, label = "successfactors", "SuccessFactors"
    # domaines personnalisés : reconnus par le contenu ; ancien lien
    # careerNN.sapsf.com/careers?company=X, résolu vers le site RMK au premier relevé
    url_patterns = [re.compile(r"(?P<dc>career\d*)\.(?P<tld>sapsf\.(?:com|eu|cn))/careers?\?(?:[^\"'\s]*?&(?:amp;)?)?company=(?P<company>[\w-]+)", re.I)]
    needs_verify = True

    def board_from_match(self, m):
        return {"legacy": f"https://{m.group('dc').lower()}.{m.group('tld').lower()}", "company": m.group("company")}

    def _base(self, board: Board, http) -> str:
        if "base" in board.params:
            return board.params["base"]
        p = board.params
        final, _ = http.get_text(f"{p['legacy']}/career?company={p['company']}"
                                 f"&career_ns=job_listing_summary&navBarLevel=JOB_SEARCH")
        u = urlsplit(final)
        if "sapsf." in u.netloc:
            raise FetchError("SuccessFactors : pas de site RMK public", transient=False)
        return f"{u.scheme}://{u.netloc}"

    def verify(self, board, http):
        if "base" in board.params:       # repéré sur la page même : déjà sûr
            return True
        try:
            return bool(self.fetch(board, http))   # le site résolu doit vraiment lister des offres
        except FetchError:
            return False

    def from_page(self, text, url):
        if _MARKERS.search(text) and "/search/" in text:
            u = urlsplit(url)
            return Board(self.name, {"base": f"{u.scheme}://{u.netloc}"})
        return None

    def parse(self, page: str, base: str) -> list[Job]:
        jobs = []
        for row in _ROW.findall(page) + _TILE.findall(page):
            m = _LINK.search(row)
            if not m:
                continue
            href, title = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            loc, date = _LOC.search(row) or _TILE_LOC.search(row), _DATE.search(row)
            href, title = html.unescape(href), strip_html(title)
            jobs.append(Job(
                title=title,
                url=base + href if href.startswith("/") else href,
                location=strip_html(next((g for g in loc.groups() if g), "")) if loc else _city(href, title),
                posted=_iso(strip_html(date.group(1))) if date else None,
            ))
        return jobs

    def _json(self, base: str, page: str, http, queries) -> list[Job]:
        """Variante rendue en JavaScript (OPG, Hydro-Québec, Engie) : la page
        interroge POST /services/recruiting/v1/jobs avec le jeton CSRF qu'elle
        fournit à tout visiteur (et le cookie de session de la même visite)."""
        csrf, loc = _CSRF.search(page), _LOCALE.search(page)
        locale = loc.group(1) if loc else "en_US"
        headers = {"Accept": "application/json", "x-csrf-token": csrf.group(1) if csrf else ""}
        jobs, seen = [], set()
        for q in queries or [""]:
            read = 0                             # par mot-clé : chacun a son propre total
            for n in range(MAX_PAGES * 3):
                body = {"locale": locale, "pageNumber": n, "sortBy": "", "keywords": q, "location": "",
                        "facetFilters": {}, "brand": "", "skills": [], "categoryId": 0, "alertId": "",
                        "rcmCandidateId": ""}
                r = http._request("POST", f"{base}/services/recruiting/v1/jobs", json=body, headers=headers)
                try:
                    d = r.json()
                    items = [x.get("response", x) for x in d.get("jobSearchResult") or []]
                    total = int(d.get("totalJobs") or 0)
                except (ValueError, AttributeError):
                    raise FetchError("SuccessFactors : réponse inattendue", transient=False)
                read += len(items)
                for it in items:
                    jid = str(it.get("id"))
                    title = it.get("unifiedStandardTitle") or it.get("title") or ""
                    if not title or jid in seen:
                        continue
                    seen.add(jid)
                    slug = html.unescape(it.get("unifiedUrlTitle") or it.get("urlTitle") or "job")
                    locs = it.get("jobLocationShort") or []
                    jobs.append(Job(title=strip_html(title), url=f"{base}/job/{slug}/{jid}-{locale}",
                                    location="; ".join(strip_html(l) for l in locs if isinstance(l, str)),
                                    extra={"id": jid}))
                if not items or read >= total:
                    break
        return jobs

    def fetch(self, board: Board, http, queries=None):
        base = self._base(board, http)
        jobs: dict[str, Job] = {}
        script = ""                              # page sans offres, remplies ensuite en JavaScript
        start = 0

        def page(q, n):
            nonlocal start, script
            start = start if n else 0
            _, text = http.get_text(f"{base}/search/?q={quote(q)}&startrow={start}")
            rows = self.parse(text, base)
            if not rows and ("services/recruiting" in text or "rmk-jobs-search" in text):
                script = text
            start += len(rows)
            return rows
        for q in queries or [""]:
            read_query(jobs, page, q, MAX_PAGES)
            if script and not jobs:
                return self._json(base, script, http, queries)
        return list(jobs.values())
