import re

from .base import Board, Job, join_location
from .registry import Provider, register

PAGE, MAX_PAGES = 100, 20


@register
class SmartRecruiters(Provider):
    name, label = "smartrecruiters", "SmartRecruiters"
    url_patterns = [re.compile(
        r"(?:careers|jobs)\.smartrecruiters\.com/(?P<token>[\w%-]+)|"
        r"api\.smartrecruiters\.com/v1/companies/(?P<token2>[\w%-]+)", re.I)]

    def board_from_match(self, m):
        return {"token": m.group("token") or m.group("token2")}

    def fetch(self, board: Board, http, queries=None):
        t = board.params["token"]
        jobs, offset = [], 0
        for _ in range(MAX_PAGES):
            data = http.get_json(f"https://api.smartrecruiters.com/v1/companies/{t}/postings",
                                 {"limit": PAGE, "offset": offset})
            content = data.get("content", [])
            for j in content:
                loc = j.get("location") or {}
                jobs.append(Job(
                    title=j.get("name", ""),
                    url=f"https://jobs.smartrecruiters.com/{t}/{j.get('id')}",
                    company=(j.get("company") or {}).get("name", ""),
                    location=join_location(loc.get("city"), loc.get("region"),
                                           (loc.get("country") or "").upper()),
                    posted=(j.get("releasedDate") or "")[:10] or None,
                    remote=loc.get("remote"),
                    extra={"id": str(j.get("id", ""))},
                ))
            offset += PAGE
            if not content or offset >= data.get("totalFound", 0):
                break
        return jobs
