"""iCIMS — deux produits :

* iCIMS classique (`careers-acme.icims.com`) : pages de résultats HTML
  `/jobs/search?pr=N&in_iframe=1`, une ligne par offre avec un lien
  `/jobs/{id}/{slug}/job`, le titre en `<h3>` (ou attribut `title`) et le lieu
  sous un libellé « Location ».
* iCIMS Jibe (domaine de l'entreprise, ex. careers.rivian.com) : API JSON
  `GET {origine}/api/jobs?page=N&limit=100`, offres dans `jobs[].data`.

Formats d'après la documentation publique et des pages observées ; les hôtes
icims.com n'étant pas joignables depuis l'environnement de développement,
ces connecteurs sont couverts par des tests sur réponses simulées."""
import re
from urllib.parse import quote, urlsplit

from .base import Board, FetchError, Job, join_location, strip_html
from .registry import Provider, register

MAX_PAGES = 20
JIBE_PAGE = 100
JIBE_MAX = 1000

_ROW = re.compile(r'<a\b[^>]*href="(?P<href>(?:https?://[\w.-]+\.icims\.com)?/jobs/(?P<id>\d+)/[^"/]+/job[^"]*)"'
                  r'(?P<attrs>[^>]*)>(?P<inner>.*?)</a>', re.I | re.S)
_TITLE_ATTR = re.compile(r'title="(?:\d+\s*-\s*)?([^"]+)"', re.I)
_H = re.compile(r"<h\d[^>]*>(.*?)</h\d>", re.I | re.S)
_LOC = re.compile(r'(?:field-label">\s*(?:Location|Lieu|Job Locations?|Emplacement)[^<]*</span>\s*'
                  r'(?:</?\w+[^>]*>\s*)*)([^<]{2,120})<', re.I)
_JIBE = re.compile(r"jibecdn\.com|jibeapply\.com|jibe-|\"jibe\"|cms\.jibe|window\._jibe", re.I)


def parse_search(html: str, base: str) -> list[Job]:
    jobs, seen = [], set()
    matches = list(_ROW.finditer(html))
    for i, m in enumerate(matches):
        jid = m.group("id")
        if jid in seen:
            continue
        h = _H.search(m.group("inner"))
        title = strip_html(h.group(1)) if h else strip_html(m.group("inner"))
        if not title:
            t = _TITLE_ATTR.search(m.group("attrs"))
            title = strip_html(t.group(1)) if t else ""
        if not title:
            continue
        seen.add(jid)
        end = matches[i + 1].start() if i + 1 < len(matches) else len(html)
        loc = _LOC.search(html, m.end(), end)
        href = m.group("href").split("?")[0]
        jobs.append(Job(title=title, url=href if href.startswith("http") else base + href,
                        location=strip_html(loc.group(1)) if loc else "", extra={"id": jid}))
    return jobs


@register
class Icims(Provider):
    name, label = "icims", "iCIMS"
    url_patterns = [re.compile(r"(?P<token>[\w-]+)\.icims\.com", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"www", "api", "cdn", "login", "static", "assets",
                                                "developer", "community", "care", "support"}

    # Un lien iCIMS (souvent « connexion candidat ») ne prouve pas que les offres
    # y sont : vérifié, pour laisser la place à un autre ATS de la page (Radancy…).
    needs_verify = True

    def verify(self, board, http):
        try:
            if board.params.get("jibe"):
                return bool(self._jibe(board.params["jibe"], http, None))
            _, html = http.get_text(f"https://{board.params['token']}.icims.com/jobs/search?pr=0&in_iframe=1&schemaId=&o=")
            return bool(parse_search(html, f"https://{board.params['token']}.icims.com"))
        except FetchError as e:
            return None if e.transient and e.status is None else False

    def from_page(self, text, url):
        if _JIBE.search(text):
            u = urlsplit(url)
            return Board(self.name, {"jibe": f"{u.scheme}://{u.netloc}"})
        return None

    # --- classique
    def _classic(self, token: str, http, queries) -> list[Job]:
        base = f"https://{token}.icims.com"
        jobs, seen = [], set()
        for kw in (queries or [""]):
            for page in range(MAX_PAGES):
                url = f"{base}/jobs/search?pr={page}&in_iframe=1&schemaId=&o="
                if kw:
                    url += f"&searchKeyword={quote(kw)}&searchRelation=keyword_all"
                _, html = http.get_text(url)
                new = [j for j in parse_search(html, base) if j.url not in seen]
                if not new:
                    break
                seen.update(j.url for j in new)
                jobs += new
        return jobs

    # --- Jibe
    def _jibe(self, base: str, http, queries) -> list[Job]:
        jobs, seen = [], set()
        for kw in (queries or [""]):
            page = 1
            while len(jobs) < JIBE_MAX:
                url = f"{base}/api/jobs?page={page}&limit={JIBE_PAGE}&sortBy=relevance&descending=false&internal=false"
                if kw:
                    url += f"&keywords={quote(kw)}"
                data = http.get_json(url)
                if not isinstance(data, dict) or "jobs" not in data:
                    raise FetchError("Jibe : réponse inattendue", transient=False)
                items = data.get("jobs") or []
                for it in items:
                    d = it.get("data", it) if isinstance(it, dict) else {}
                    slug = d.get("slug") or d.get("req_id")
                    if not d.get("title") or not slug:
                        continue
                    job = Job(
                        title=d["title"].strip(), url=f"{base}/jobs/{slug}",
                        location=d.get("full_location") or d.get("location_name")
                        or join_location(d.get("city"), d.get("state"), d.get("country")),
                        posted=(d.get("posted_date") or d.get("create_date") or "")[:10] or None,
                        description=strip_html(d.get("description") or "")[:2000],
                        extra={"id": str(d.get("req_id") or slug)})
                    if job.url not in seen:
                        seen.add(job.url)
                        jobs.append(job)
                total = int(data.get("totalCount") or data.get("count") or 0)
                if len(items) < JIBE_PAGE or page * JIBE_PAGE >= total:
                    break
                page += 1
        return jobs

    def fetch(self, board: Board, http, queries=None):
        if board.params.get("jibe"):
            return self._jibe(board.params["jibe"], http, queries)
        return self._classic(board.params["token"], http, queries)
