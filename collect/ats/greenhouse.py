import re

from .base import Board, Job, join_location, strip_html
from .registry import Provider, register


@register
class Greenhouse(Provider):
    name, label = "greenhouse", "Greenhouse"
    url_patterns = [
        re.compile(r"(?:job-)?boards(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?(?P<token>[\w-]+)", re.I),
        re.compile(r"greenhouse\.io/embed/job_board(?:/js)?\?(?:[^\"'\s]*&)?for=(?P<token>[\w-]+)", re.I),
    ]
    ignored_tokens = Provider.ignored_tokens | {"embed", "job_board", "jobs"}

    def fetch(self, board: Board, http, queries=None):
        t = board.params["token"]
        data = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{t}/jobs", {"content": "true"})
        jobs = []
        for j in data.get("jobs", []):
            jobs.append(Job(
                title=j.get("title", ""),
                url=j.get("absolute_url", ""),
                location=(j.get("location") or {}).get("name", ""),
                posted=(j.get("updated_at") or "")[:10] or None,
                description=strip_html(j.get("content")),
                extra={"id": str(j.get("id", ""))},
            ))
        return jobs
