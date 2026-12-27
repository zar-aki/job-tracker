import re
from datetime import datetime, timezone

from .base import Board, Job, join_location
from .registry import Provider, register


@register
class Lever(Provider):
    name, label = "lever", "Lever"
    url_patterns = [re.compile(r"jobs(?P<eu>\.eu)?\.lever\.co/(?P<token>[\w.-]+)", re.I)]

    def board_from_match(self, m):
        return {"token": m.group("token"), "eu": bool(m.group("eu"))}

    def fetch(self, board: Board, http, queries=None):
        host = "api.eu.lever.co" if board.params.get("eu") else "api.lever.co"
        data = http.get_json(f"https://{host}/v0/postings/{board.params['token']}", {"mode": "json"})
        jobs = []
        for j in data if isinstance(data, list) else []:
            cat = j.get("categories") or {}
            ts = j.get("createdAt")
            posted = (datetime.fromtimestamp(ts / 1000, timezone.utc).strftime("%Y-%m-%d")
                      if isinstance(ts, (int, float)) else None)
            locs = cat.get("allLocations") or [cat.get("location")]
            jobs.append(Job(
                title=j.get("text", ""),
                url=j.get("hostedUrl", ""),
                location=join_location(*locs),
                posted=posted,
                description=(j.get("descriptionPlain") or "")[:3000],
                remote=(j.get("workplaceType") == "remote") or None,
                extra={"id": str(j.get("id", ""))},
            ))
        return jobs
