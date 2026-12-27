"""Générique : liste d'offres rendue côté serveur en HTML simple.

Repère sur une page un groupe d'au moins MIN_LINKS liens vers des fiches
d'offres (même préfixe de chemin, chemin d'offre reconnu par le motif du
sitemap) dont les intitulés ressemblent à des postes (vocabulaire métier).
Le relevé relit la même page : seules les offres affichées sont vues (pas
de pagination), ce qui suffit pour un suivi des nouveautés.
"""
import html as htmllib
import re
from collections import defaultdict
from urllib.parse import urljoin, urlsplit

from .base import FetchError, Board, Job, strip_html
from .registry import Provider, register
from .sitemap import _JOB_PATH, title_from_url

MIN_LINKS = 5
# Comme sitemap._JOB_PATH, mais le titre vient ici du texte du lien : un identifiant
# numérique nu suffit (/offer/view/197335).
_ID_PATH = re.compile(r"/(jobs?|positions?|postings?|openings?|vacanc(?:y|ies)|requisitions?|offers?|offres?|"
                      r"emplois?|postes?|annonces?)/(?:[^?#]*/)?\d{3,}/?$", re.I)
_A = re.compile(r"<a\b[^>]*?href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
_HEAD = re.compile(r"<h[1-6][^>]*>(.*?)</h[1-6]>", re.I | re.S)
_PLACE = re.compile(r'class="([^"]*(?:location|city|country|lieu|ville|localisation)[^"]*)"[^>]*>(.*?)</(?:span|div|p|li|h\d)>',
                    re.I | re.S)
_TITLED = re.compile(r"<(?:h[1-6]|span|div|p)[^>]*class=[\"'][^\"']*title[^\"']*[\"'][^>]*>(.*?)</", re.I | re.S)


def _prefix(path: str) -> str:
    """Chemin du dossier, segments « intitulé » remplacés par * :
    /310j-trailer-mechanic/job/R1 et /adops-specialist/job/R2 → /*/job."""
    parent = path.rstrip("/").rsplit("/", 1)[0]
    return "/".join("*" if re.fullmatch(r"[\w%]+(?:-[\w%]+){2,}", seg) else seg for seg in parent.split("/"))


def extract(text: str, url: str, prefix: str = None) -> tuple[str, list[Job]]:
    """(préfixe retenu, offres) — le groupe de liens d'offres le plus fourni."""
    from .learned import JOB_WORDS
    site = ".".join(urlsplit(url).netloc.lower().split(".")[-2:])
    groups: dict[str, dict[str, tuple]] = defaultdict(dict)
    for am in _A.finditer(text):
        href, inner = am.group(1), am.group(2)
        full = urljoin(url, htmllib.unescape(href.strip()))
        u = urlsplit(full)
        if not u.netloc.lower().endswith(site) or not (_JOB_PATH.search(u.path) or _ID_PATH.search(u.path)):
            continue
        head = _TITLED.search(inner) or _HEAD.search(inner)
        title = strip_html(head.group(1) if head else inner)
        if not title or len(title) > 150:
            title = title_from_url(u.path)
        # lieu : dans la carte (lien) ou juste après, classe « location / city / country… »
        zone = inner + text[am.end():am.end() + 600]
        found = sorted(_PLACE.findall(zone), key=lambda cm: "country" in cm[0].lower())   # pays en dernier
        places = list(dict.fromkeys(p for p in (strip_html(x) for _, x in found) if p and len(p) < 80))[:2]
        key = _prefix(u.path)
        if prefix is None or key == prefix:
            groups[key].setdefault(full.split("?")[0], (title, ", ".join(places)))
    best, jobs = "", []
    for key, links in groups.items():
        if len(links) < MIN_LINKS or len(links) <= len(jobs):
            continue
        titles = [t for t, _ in links.values()]
        share = sum(bool(JOB_WORDS.search(t)) for t in titles) / len(titles)
        if prefix is None and share < 0.4:
            continue
        best, jobs = key, [Job(title=t, url=l, location=p) for l, (t, p) in links.items()]
    return best, jobs


@register
class HtmlList(Provider):
    name, label = "htmllist", "Liste HTML (générique)"

    def fetch(self, board: Board, http, queries=None):
        url = board.params["url"]
        final, text = http.get_text(url)
        prefix, jobs = extract(text, url, board.params.get("prefix"))
        # Pagination simple : lien vers la page 2 (?page=2, /page/2, ?p=2…) → pages suivantes
        tpl = _pager(text, final)
        seen = {j.url for j in jobs}
        for n in range(2, MAX_PAGES + 1) if tpl else ():
            try:
                _, more = http.get_text(tpl.format(n=n))
            except FetchError:
                break
            new = [j for j in extract(more, url, prefix)[1] if j.url not in seen]
            if not new:
                break
            seen.update(j.url for j in new)
            jobs += new
        return jobs


MAX_PAGES = 25
_PAGER = re.compile(r"""href=["']([^"'#]*?(?:[?&](?:page|p|pg|paged)=|/page/))2(?=["'&/])([^"'#]*)["']""", re.I)


def _pager(text: str, url: str):
    m = _PAGER.search(text)
    if not m:
        return None
    return urljoin(url, htmllib.unescape(m.group(1))).replace("{", "{{").replace("}", "}}") + "{n}" + \
        htmllib.unescape(m.group(2)).replace("{", "{{").replace("}", "}}")
