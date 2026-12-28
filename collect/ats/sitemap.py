"""Repli générique : offres listées dans le sitemap du site.

Beaucoup de sites (y compris rendus en JavaScript) publient un `sitemap.xml`
— déclaré dans `robots.txt` — qui liste chaque fiche d'offre pour les moteurs
de recherche. On en tire une offre par URL : titre déduit de l'adresse
(`/jobs/senior-mechanical-engineer-12345` → « Senior Mechanical Engineer »),
date = `lastmod`. Les fiches dont le titre déduit contient un mot recherché sont
ensuite ouvertes (JSON-LD `JobPosting`) pour obtenir le vrai titre et le lieu."""
from __future__ import annotations

import re
import time
from collections import Counter
from urllib.parse import unquote, urlsplit

from .base import Board, FetchError, Job
from .registry import PROVIDERS, Provider, register

MIN_JOBS = 3
MAX_SITEMAPS = 6           # sous-sitemaps ouverts par passe
MAX_ENRICH = 60            # fiches ouvertes pour préciser titre / lieu, les plus proches d'abord
ENRICH_SECONDS = 60        # et temps maximum pour le faire
MAX_BYTES = 8_000_000      # un sitemap est tronqué au-delà (XML partiel toléré)
DEADLINE = 15              # secondes max par sitemap
_JOB_PATH = re.compile(
    r"/(jobs?|positions?|postings?|openings?|vacanc(?:y|ies)|requisitions?|opportunit(?:y|ies)|"
    r"offres?(?:-d-emploi)?|offers?|emplois?|postes?|annonces?|careers?/(?:jobs?|openings?|positions?))"
    r"/(?:[^?#]*/)?(?P<slug>[^/?#]*[a-z][^/?#]{4,})/?$", re.I)
_ID_TAIL = re.compile(r"[-_](?:(?:r|req|jr|job)[-_]?)?\d{3,}$|^\d+[-_]?", re.I)
_SITEMAP_HINT = re.compile(r"job|career|offre|emploi|position|vacanc|posting", re.I)
_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def _origin(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}"


def title_from_url(url: str) -> str:
    slug = unquote(_JOB_PATH.search(url).group("slug"))
    slug = re.sub(r"\.(html?|aspx?|php)$", "", slug)
    slug = re.sub(r"[-_][a-z]{2}[-_][a-z]{2}$", "", slug)   # suffixe de langue (-en-us)
    slug = _ID_TAIL.sub("", slug)
    words = [w for w in re.split(r"[-_+\s]+", slug) if w]
    return " ".join(w if w.isupper() else w.capitalize() for w in words)


_LOC = re.compile(r"<(sitemap|url)>\s*(?:<!\[CDATA\[)?.*?<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)"
                  r"(?:.*?<lastmod>\s*([^<\s]+))?", re.S)


def _parse(xml_text: str) -> tuple[list[str], list[tuple[str, str | None]]]:
    """(sous-sitemaps, [(url, lastmod)]). Regex plutôt que parseur XML :
    tolère un fichier tronqué (lecture plafonnée) et les espaces de noms exotiques."""
    subs, urls = [], []
    for block in re.split(r"(?=<(?:sitemap|url)>)", xml_text):
        m = _LOC.match(block)
        if not m:
            continue
        if m.group(1) == "sitemap":
            subs.append(m.group(2))
        else:
            urls.append((m.group(2), m.group(3)))
    return subs, urls


def _job_urls(entries, site: str) -> list[tuple[str, str | None]]:
    """Fiches d'offres du même site, regroupées sous le préfixe le plus fréquent
    (élimine les pages isolées qui ressemblent à une offre par hasard)."""
    cands = [(u, m) for u, m in entries
             if _JOB_PATH.search(u) and urlsplit(u).netloc.endswith(site)
             and len(re.findall(r"[^\W\d]{2,}", title_from_url(u))) >= 1]  # titre lisible requis
    if not cands:
        return []
    prefix = Counter("/".join(urlsplit(u).path.split("/")[:2]) for u, _ in cands).most_common(1)[0][0]
    return [(u, m) for u, m in cands if "/".join(urlsplit(u).path.split("/")[:2]) == prefix]


def find_job_urls(page_url: str, http) -> list[tuple[str, str | None]]:
    origin = _origin(page_url)
    site = ".".join(urlsplit(page_url).netloc.split(".")[-2:])
    roots = []
    try:
        _, robots = http.get_text(origin + "/robots.txt")
        roots = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", robots)
    except FetchError:
        pass
    roots = roots or [origin + "/sitemap.xml"]
    # Si certains sitemaps évoquent les offres (jobs, careers…), on n'ouvre qu'eux.
    hinted = [r for r in roots if _SITEMAP_HINT.search(r)]
    queue, seen, found = list(dict.fromkeys(hinted or roots)), set(), []
    while queue and len(seen) < MAX_SITEMAPS:
        sm = queue.pop(0)
        if sm in seen:
            continue
        seen.add(sm)
        try:
            _, text = http.get_text(sm, max_bytes=MAX_BYTES, deadline=DEADLINE)
        except FetchError:
            continue
        subs, entries = _parse(text)
        found += _job_urls(entries, site)
        sub_hinted = [s for s in subs if _SITEMAP_HINT.search(s)]
        queue = sub_hinted + queue + [s for s in subs if s not in sub_hinted]
        # offres trouvées : on finit les sitemaps « jobs/careers », pas les autres
        if len(found) >= MIN_JOBS:
            queue = [q for q in queue if _SITEMAP_HINT.search(q)]
    found = list(dict(found).items())
    return found if len(found) >= MIN_JOBS else []


def closest(jobs: list[Job], queries: list[str]) -> list[Job]:
    """Offres dont le titre partage un mot avec un mot-clé, la plus grande part du mot-clé
    d'abord : sans sa fiche, une offre n'a pas de lieu et peut être écartée à tort."""
    wanted = [set(re.findall(r"\w{4,}", q.casefold())) for q in queries]

    def share(job: Job) -> float:
        title = set(re.findall(r"\w{4,}", job.title.casefold()))
        return max((len(w & title) / len(w) for w in wanted if w), default=0)
    scored = [(share(j), j) for j in jobs]
    return [j for n, j in sorted(scored, key=lambda t: -t[0]) if n]


@register
class Sitemap(Provider):
    name, label = "sitemap", "Sitemap du site"
    url_patterns: list = []

    def fetch(self, board: Board, http, queries=None):
        entries = find_job_urls(board.params["url"], http)
        jobs = [Job(title=title_from_url(u), url=u, posted=(m or "")[:10] or None) for u, m in entries]
        if queries:
            hits = closest(jobs, queries)
            ld, start = PROVIDERS["jsonld"], time.monotonic()
            for j in hits[:MAX_ENRICH]:
                if time.monotonic() - start > ENRICH_SECONDS:
                    break
                try:
                    final, text = http.get_text(j.url)
                except FetchError:
                    continue
                found = ld.extract(text, final)
                if found:
                    j.title = found[0].title or j.title
                    j.location = found[0].location
                    j.description = found[0].description
                    j.posted = found[0].posted or j.posted
        return jobs
