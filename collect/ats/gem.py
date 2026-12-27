"""Gem (jobs.gem.com/{token}) : GET api.gem.com/job_board/v0/{token}/job_posts/."""
import re

from .base import Board, FetchError, Job, strip_html
from .registry import Provider, register


@register
class Gem(Provider):
    name, label = "gem", "Gem"
    url_patterns = [re.compile(r"jobs\.gem\.com/(?P<token>[\w-]+)", re.I)]

    def fetch(self, board: Board, http, queries=None):
        data = http.get_json(f"https://api.gem.com/job_board/v0/{board.params['token']}/job_posts/")
        if not isinstance(data, list):
            raise FetchError("Gem : réponse inattendue", transient=False)
        jobs = []
        for j in data:
            loc = j.get("location") or {}
            jobs.append(Job(title=j.get("title", "").strip(), url=j.get("absolute_url", ""),
                            location=loc.get("name", "") if isinstance(loc, dict) else str(loc),
                            posted=(j.get("first_published_at") or j.get("updated_at") or "")[:10] or None,
                            description=strip_html(j.get("content") or "")[:2000],
                            extra={"id": str(j.get("id"))}))
        return [j for j in jobs if j.title and j.url]
