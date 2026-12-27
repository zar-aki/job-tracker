import re

from .base import Board, Job, join_location, strip_html
from .registry import Provider, register


@register
class Recruitee(Provider):
    name, label = "recruitee", "Recruitee"
    url_patterns = [re.compile(r"(?P<token>[\w-]+)\.recruitee\.com", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"careers", "jobs", "app"}

    def fetch(self, board: Board, http, queries=None):
        data = http.get_json(f"https://{board.params['token']}.recruitee.com/api/offers/")
        jobs = []
        for j in data.get("offers", []):
            if j.get("status") not in (None, "published"):
                continue
            jobs.append(Job(
                title=j.get("title", ""),
                url=j.get("careers_url", ""),
                company=j.get("company_name", ""),
                location=j.get("location") or join_location(j.get("city"), j.get("country")),
                posted=(j.get("published_at") or "")[:10] or None,
                description=strip_html(j.get("description")),
                remote=j.get("remote"),
                extra={"id": str(j.get("id", "")), "slug": j.get("slug", "")},
            ))
        return jobs
