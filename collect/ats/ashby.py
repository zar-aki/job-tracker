import re

from .base import Board, Job, join_location, strip_html
from .registry import Provider, register


@register
class Ashby(Provider):
    name, label = "ashby", "Ashby"
    url_patterns = [re.compile(r"jobs\.ashbyhq\.com/(?P<token>[\w%.-]+)", re.I)]

    def fetch(self, board: Board, http, queries=None):
        data = http.get_json(
            f"https://api.ashbyhq.com/posting-api/job-board/{board.params['token']}",
            {"includeCompensation": "false"})
        jobs = []
        for j in data.get("jobs", []):
            if j.get("isListed") is False:
                continue
            secondary = [s.get("location") for s in j.get("secondaryLocations") or []]
            jobs.append(Job(
                title=j.get("title", ""),
                url=j.get("jobUrl", ""),
                location=join_location(j.get("location"), *secondary),
                posted=(j.get("publishedAt") or "")[:10] or None,
                description=(j.get("descriptionPlain") or strip_html(j.get("descriptionHtml")))[:3000],
                # isRemote est vrai aussi pour un poste hybride, qui demande d'être sur place
                remote=j["workplaceType"] == "Remote" if j.get("workplaceType") else j.get("isRemote"),
                extra={"id": str(j.get("id", ""))},
            ))
        return jobs
