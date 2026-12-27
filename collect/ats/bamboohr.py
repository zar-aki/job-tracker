import re

from .base import Board, Job, join_location
from .registry import Provider, register


@register
class BambooHR(Provider):
    name, label = "bamboohr", "BambooHR"
    url_patterns = [re.compile(r"(?P<token>[\w-]+)\.bamboohr\.com", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"resources", "documentation"}

    def fetch(self, board: Board, http, queries=None):
        t = board.params["token"]
        data = http.get_json(f"https://{t}.bamboohr.com/careers/list")
        jobs = []
        for j in data.get("result", []):
            loc = j.get("location") or {}
            jobs.append(Job(
                title=j.get("jobOpeningName", ""),
                url=f"https://{t}.bamboohr.com/careers/{j.get('id')}",
                location=join_location(loc.get("city"), loc.get("state")),
                remote=True if j.get("isRemote") else None,
                extra={"id": str(j.get("id", ""))},
            ))
        return jobs
