"""Repli générique : données structurées schema.org/JobPosting dans le HTML
(utilisées par beaucoup de sites carrières pour Google for Jobs)."""
import json
import re

from .base import Board, Job, join_location, strip_html
from .registry import Provider, register

_LD_RE = re.compile(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', re.I | re.S)


def _walk(node):
    if isinstance(node, list):
        for n in node:
            yield from _walk(n)
    elif isinstance(node, dict):
        t = node.get("@type")
        if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
            yield node
        for k in ("@graph", "itemListElement", "item", "mainEntity"):
            if k in node:
                yield from _walk(node[k])


def _location(jp: dict) -> str:
    locs = jp.get("jobLocation")
    locs = locs if isinstance(locs, list) else [locs] if locs else []
    parts = []
    for l in locs:
        a = (l or {}).get("address") or {}
        if isinstance(a, dict):
            parts.append(join_location(a.get("addressLocality"), a.get("addressRegion"),
                                       a.get("addressCountry") if isinstance(a.get("addressCountry"), str) else ""))
    return " / ".join(p for p in parts if p)


@register
class JsonLd(Provider):
    name, label = "jsonld", "Page web (JSON-LD)"
    url_patterns: list = []   # jamais reconnu par URL

    def extract(self, text: str, page_url: str) -> list[Job]:
        jobs = []
        for raw in _LD_RE.findall(text):
            try:
                data = json.loads(raw.strip())
            except ValueError:
                continue
            for jp in _walk(data):
                org = jp.get("hiringOrganization")
                jobs.append(Job(
                    title=strip_html(jp.get("title")),
                    url=jp.get("url") or page_url,
                    company=(org.get("name") if isinstance(org, dict) else org) or "",
                    location=_location(jp),
                    posted=(jp.get("datePosted") or "")[:10] or None,
                    description=strip_html(jp.get("description")),
                    remote=True if jp.get("jobLocationType") == "TELECOMMUTE" else None,
                ))
        return jobs

    def fetch(self, board: Board, http, queries=None):
        final_url, text = http.get_text(board.params["url"])
        return self.extract(text, final_url)
