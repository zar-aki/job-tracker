"""Talentsoft / Cegid (Air France, CEA… très répandu en France).

Sites rendus côté serveur : liste à `/offre-de-emploi/liste-toutes-offres.aspx`
(ou `liste-offres.aspx`) paginée par `?page=N`, recherche par `&keywords=…`, fiches
`/offre-de-emploi/emploi-{slug}_{id}.aspx`."""
import re
from urllib.parse import quote, urlsplit

from .base import Board, Job, read_pages, strip_html
from .registry import Provider, register

MAX_PAGES = 30
_MARK = re.compile(r"ts-offer-(?:list-item|card)|talent-soft\.com|/offre-de-emploi/liste-[\w-]+\.aspx", re.I)
_LIST = re.compile(r"(/offre-de-emploi/liste-[\w-]+\.aspx)", re.I)
_ITEM = re.compile(r'<a[^>]+href="(?P<href>[^"]*/offre-de-emploi/emploi-[^"]*?_(?P<id>\d+)\.aspx)"[^>]*>(?P<title>.*?)</a>',
                   re.I | re.S)
_CARD_LIST = re.compile(r'class="ts-offer-(?:card-content__list|list-item__description)[^"]*"[^>]*>(.*?)</ul>', re.I | re.S)
_LI = re.compile(r"<li[^>]*>(.*?)</li>", re.I | re.S)
_NOT_PLACE = re.compile(r"^(r[ée]f\b|cdi|cdd|stage|alternance|apprentissage|int[ée]rim|th[èe]se|post-?doc|v\.?i\.?e\b|"
                        r"freelance|permanent|temporary|fixed|internship|full|part|contrat|\d+ (?:mois|months?)|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}$)", re.I)
_LOC = re.compile(r'(?:Localisation|Location|Lieu|Ville)\s*:?\s*</?[^>]*>\s*(?:<[^>]+>\s*)*([^<]{2,80})<', re.I)


@register
class Talentsoft(Provider):
    name, label = "talentsoft", "Talentsoft (Cegid)"
    url_patterns: list = []

    def from_page(self, text, url):
        if not _MARK.search(text) or "/offre-de-emploi/" not in text:
            return None
        u = urlsplit(url)
        lists = _LIST.findall(text) + ([u.path] if _LIST.search(u.path) else [])
        path = next((p for p in lists if "toutes" in p), lists[0] if lists else "/offre-de-emploi/liste-toutes-offres.aspx")
        return Board(self.name, {"base": f"{u.scheme}://{u.netloc}", "list": path})

    def fetch(self, board: Board, http, queries=None):
        base, path = board.params["base"], board.params.get("list", "/offre-de-emploi/liste-toutes-offres.aspx")

        def page(query, n):
            search = f"&keywords={quote(query)}" if query else ""
            return self.parse(http.get_text(f"{base}{path}?page={n + 1}{search}")[1], base)
        return read_pages(page, queries, MAX_PAGES)

    def parse(self, text: str, base: str) -> list[Job]:
        jobs, seen = [], set()
        items = list(_ITEM.finditer(text))
        for i, m in enumerate(items):
            jid = m.group("id")
            title = strip_html(m.group("title"))
            if jid in seen or not title:
                continue
            seen.add(jid)
            end = items[i + 1].start() if i + 1 < len(items) else min(len(text), m.end() + 3000)
            loc = _LOC.search(text, m.end(), end)
            place = strip_html(loc.group(1)) if loc else ""
            card = _CARD_LIST.search(text, m.end(), end)
            if not place and card:
                # carte : <li>Réf.</li><li>CDI</li><li>Département</li><li>Ville</li>
                parts = [strip_html(x) for x in _LI.findall(card.group(1))]
                parts = [x for x in parts if x and not _NOT_PLACE.search(x)]
                place = ", ".join(reversed(parts[-2:]))
            href = m.group("href")
            jobs.append(Job(title=title, url=href if href.startswith("http") else base + href,
                            location=place, extra={"id": jid}))
        return jobs
