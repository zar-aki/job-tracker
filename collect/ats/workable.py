import re

from .base import Board, FetchError, Job, join_location
from .registry import Provider, register

MAX_PAGES = 20


@register
class Workable(Provider):
    name, label = "workable", "Workable"
    url_patterns = [re.compile(r"apply\.workable\.com/(?:api/v\d/accounts/)?(?P<token>[\w-]+)", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"j", "api"}

    def from_page(self, text, url):
        # widget intégré : whr_embed(378737, {...}) — identifiant numérique du compte
        m = re.search(r"whr_embed\(\s*(\d+)", text)
        return Board(self.name, {"token": m.group(1), "widget": True}) if m else None

    def fetch(self, board: Board, http, queries=None):
        t = board.params["token"]
        if board.params.get("widget"):
            return self._widget(t, http)
        url = f"https://apply.workable.com/api/v3/accounts/{t}/jobs"
        body = {"query": "", "location": [], "department": [], "worktype": [], "remote": []}
        jobs, token = [], None
        for _ in range(MAX_PAGES):
            payload = dict(body, **({"token": token} if token else {}))
            try:
                data = http.post_json(url, payload)
            except FetchError as e:
                if e.status == 429 and not jobs:     # v3 limitée : widget public v1
                    return self._widget(t, http)
                raise
            for j in data.get("results", []):
                loc = j.get("location") or {}
                jobs.append(Job(
                    title=j.get("title", ""),
                    url=f"https://apply.workable.com/{t}/j/{j.get('shortcode')}/",
                    location=join_location(loc.get("city"), loc.get("region"), loc.get("country")),
                    posted=(j.get("published") or "")[:10] or None,
                    remote=j.get("remote") if j.get("remote") is not None else None,
                    extra={"id": str(j.get("shortcode") or "")},
                ))
            token = data.get("nextPage")
            if not token:
                break
        return jobs

    def _widget(self, t, http):
        data = http.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{t}")
        return [Job(title=j.get("title", ""), url=j.get("url") or f"https://apply.workable.com/{t}/j/{j.get('shortcode')}/",
                    location=join_location(j.get("city"), j.get("state"), j.get("country")),
                    posted=j.get("published_on") or None,
                    remote=True if j.get("telecommuting") else None,
                    extra={"id": str(j.get("shortcode") or "")})
                for j in data.get("jobs", []) if j.get("title")]
