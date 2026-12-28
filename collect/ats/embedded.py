"""Repli générique : liste d'offres présente en JSON dans le HTML de la page.

Les sites modernes (Next.js `__NEXT_DATA__`, Nuxt, Gatsby, état initial
`window.__INITIAL_STATE__ = {...}`, blocs `<script type="application/json">`)
livrent souvent toutes leurs offres dans la page, même quand elles s'affichent
en JavaScript. On cherche dans ce JSON le meilleur « tableau d'offres » :
des objets avec un titre ET au moins un attribut propre à une offre (lieu,
département, date, identifiant de réquisition…) — ce qui écarte les menus de
navigation, qui ont aussi titre + lien."""
from __future__ import annotations

import json
import re

from .base import Board, Job, absolute, join_location, strip_html
from .registry import Provider, register

MIN_ITEMS = 3

_SCRIPT_JSON = re.compile(
    r'<script[^>]+type=["\']application/json["\'][^>]*>(.*?)</script>', re.I | re.S)
_ASSIGN = re.compile(
    r"(?:window\.)?(__INITIAL_STATE__|__PRELOADED_STATE__|__APOLLO_STATE__|__DATA__|"
    r"__INITIAL_DATA__|__remixContext|__APP_DATA__|phApp\.ddo)\s*=\s*", re.I)

TITLE_KEYS = ("title", "jobTitle", "job_title", "postingTitle", "positionTitle", "name", "text", "jobName")
URL_KEYS = ("url", "absolute_url", "absoluteUrl", "jobUrl", "job_url", "applyUrl", "apply_url",
            "hostedUrl", "canonicalUrl", "link", "href", "externalPath", "path", "detailUrl", "jobDetailUrl")
SLUG_KEYS = ("slug", "jobSlug", "seoUrl")
ID_KEYS = ("id", "jobId", "job_id", "requisitionId", "reqId", "jobReqId", "greenhouseId", "shortcode", "uuid")
LOC_KEYS = ("location", "locations", "locationName", "location_name", "city", "jobLocation",
            "locationsText", "primaryLocation", "office", "offices", "workplace", "cityState")
JOB_KEYS = set(LOC_KEYS) | {"department", "departments", "team", "teams", "category", "employmentType",
                            "employment_type", "jobType", "postedDate", "datePosted", "posted_at",
                            "publishedAt", "published_at", "createdAt", "updated_at", "requisitionId",
                            "reqId", "jobReqId", "greenhouseId", "workplaceType", "remote", "isRemote",
                            "contractType", "seniority", "jobFamily", "businessUnit", "country"}
LIST_HINT = re.compile(r"job|position|posting|opening|vacanc|requisition|listing|offre|career|role", re.I)


def _blobs(text: str):
    """Tous les JSON candidats de la page."""
    for raw in _SCRIPT_JSON.findall(text):
        try:
            yield json.loads(raw.strip())
        except ValueError:
            pass
    for m in _ASSIGN.finditer(text):
        try:
            obj, _ = json.JSONDecoder().raw_decode(text, m.end())
            yield obj
        except ValueError:
            pass


def _first(d: dict, keys):
    for k in keys:
        v = d.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


def _loc_text(v) -> str:
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        return _loc_text(_first(v, ("name", "label", "text", "city", "displayName", "locationName")) or "")
    if isinstance(v, list):
        return join_location(*[_loc_text(x) for x in v[:4]])
    return ""


def _is_job(d) -> bool:
    if not isinstance(d, dict):
        return False
    title = _first(d, TITLE_KEYS)
    return isinstance(title, str) and 3 <= len(title) <= 200 and bool(JOB_KEYS & d.keys())


def _arrays(node, path=""):
    """Parcourt le JSON et produit (chemin, liste de dicts)."""
    if isinstance(node, list):
        if len(node) >= MIN_ITEMS and sum(isinstance(x, dict) for x in node) >= MIN_ITEMS:
            yield path, node
        for i, x in enumerate(node[:200]):
            yield from _arrays(x, path)
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _arrays(v, f"{path}/{k}")


def _to_job(d: dict, page_url: str) -> Job | None:
    title = strip_html(str(_first(d, TITLE_KEYS)))
    url = _first(d, URL_KEYS)
    jid = _first(d, ID_KEYS)
    if isinstance(url, str) and not url.startswith(("http", "/")) and "/" not in url:
        url = None
    if not isinstance(url, str):
        slug = _first(d, SLUG_KEYS)
        if isinstance(slug, str):
            url = absolute(page_url.rstrip("/") + "/", slug)
        elif jid is not None:
            url = f"{page_url.split('#')[0]}#job-{jid}"   # pas d'URL de fiche : identifiant stable
        else:
            return None
    url = absolute(page_url, url)
    if not url:
        return None
    posted = _first(d, ("postedDate", "datePosted", "posted_at", "publishedAt", "published_at", "createdAt"))
    desc = _first(d, ("description", "descriptionPlain", "summary", "shortDescription", "teaser"))
    return Job(title=title, url=url, location=_loc_text(_first(d, LOC_KEYS)),
               posted=posted[:10] if isinstance(posted, str) else None,
               description=strip_html(desc) if isinstance(desc, str) else "",
               remote=d.get("isRemote") if isinstance(d.get("isRemote"), bool) else None,
               extra={"id": str(jid)} if jid is not None else {})


def extract(text: str, page_url: str) -> list[Job]:
    """Meilleur tableau d'offres trouvé dans le JSON de la page ([] sinon)."""
    best, best_score = [], 0.0
    for blob in _blobs(text):
        for path, arr in _arrays(blob):
            items = [d for d in arr if isinstance(d, dict)]
            jobs_like = [d for d in items if _is_job(d)]
            if len(jobs_like) < MIN_ITEMS or len(jobs_like) < 0.6 * len(items):
                continue
            score = len(jobs_like) * (2 if LIST_HINT.search(path) else 1)
            if score > best_score:
                best, best_score = jobs_like, score
    seen, jobs = set(), []
    for d in best:
        j = _to_job(d, page_url)
        if j and j.url not in seen:
            seen.add(j.url)
            jobs.append(j)
    return jobs if len(jobs) >= MIN_ITEMS else []


@register
class Embedded(Provider):
    name, label = "embedded", "Page web (JSON embarqué)"
    url_patterns: list = []

    def extract(self, text, page_url):
        return extract(text, page_url)

    def fetch(self, board: Board, http, queries=None):
        final_url, text = http.get_text(board.params["url"])
        return extract(text, final_url)
