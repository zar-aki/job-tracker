"""Réseau « .jobs » de DirectEmployers (aecom.jobs…) :
GET https://{hôte}.jobs/api/v1/solr/search?page=N[&q=…] (10 offres par page),
fiche à https://{hôte}/{guid}/job/ (redirigée vers l'URL canonique)."""
import re
from urllib.parse import quote, urlsplit

from .base import Board, FetchError, Job, strip_html
from .registry import Provider, register

MAX_PAGES = 30


@register
class DotJobs(Provider):
    name, label = "dotjobs", "DirectEmployers (.jobs)"
    url_patterns = [re.compile(r"https?://(?:www\.)?(?P<host>[\w-]+\.jobs)(?:/|$)", re.I)]
    needs_verify = True

    def board_from_match(self, m):
        return {"host": m.group("host").lower()}

    def _page(self, http, host, page, q):
        d = http.get_json(f"https://{host}/api/v1/solr/search?page={page}" + (f"&q={quote(q)}" if q else ""))
        if not isinstance(d, dict) or "jobs" not in d:
            raise FetchError(".jobs : réponse inattendue", transient=False)
        return d["jobs"] or [], (d.get("pagination") or {}).get("has_more_pages", False)

    def verify(self, board, http):
        try:
            return bool(self._page(http, board.params["host"], 1, "")[0])
        except FetchError:
            return False

    def fetch(self, board: Board, http, queries=None):
        host = board.params["host"]
        jobs, seen = [], set()
        for q in (queries or [""]):
            for page in range(1, MAX_PAGES + 1):
                items, more = self._page(http, host, page, q)
                for j in items:
                    guid = j.get("guid")
                    title = j.get("title_exact") or j.get("title")
                    if not guid or not title or guid in seen:
                        continue
                    seen.add(guid)
                    jobs.append(Job(title=title, url=f"https://{host}/{guid}/job/",
                                    location=j.get("location_exact") or "",
                                    posted=(j.get("date_new") or "")[:10] or None,
                                    description=strip_html(j.get("description") or "")[:1500],
                                    extra={"id": str(j.get("reqid") or guid)}))
                if not more:
                    break
        return jobs
