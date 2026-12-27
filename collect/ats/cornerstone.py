"""Cornerstone OnDemand (csod.com) — sites carrières `{corp}.csod.com/ux/ats/careersite/{id}/home`.

La page publique fournit à chaque visiteur anonyme un jeton invité
(`csod.context.token`) et l'adresse de l'API régionale (`endpoints.cloud`) ;
la recherche d'offres est un POST `{cloud}rec-job-search/external/jobs`."""
import json
import re

from .base import Board, FetchError, Job, join_location, strip_html
from .registry import Provider, register

PAGE, MAX_JOBS = 100, 2000
_CTX = re.compile(r"csod\.context\s*=\s*(\{.*?\})\s*;", re.S)


@register
class Cornerstone(Provider):
    name, label = "cornerstone", "Cornerstone OnDemand"
    url_patterns = [re.compile(r"(?P<corp>[\w-]+)\.csod\.com/ux/ats/careersite/(?P<site>\d+)", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"www"}

    def _context(self, corp, site, http):
        _, text = http.get_text(f"https://{corp}.csod.com/ux/ats/careersite/{site}/home?c={corp}")
        m = _CTX.search(text)
        try:
            ctx = json.loads(m.group(1)) if m else None
            return ctx, ctx["token"], ctx["endpoints"]["cloud"]
        except (ValueError, KeyError, TypeError):
            raise FetchError("Cornerstone : contexte public introuvable", transient=False)

    def fetch(self, board: Board, http, queries=None):
        corp, site = board.params["corp"], int(board.params["site"])
        ctx, token, cloud = self._context(corp, site, http)
        culture = ctx.get("cultureName") or "en-US"
        jobs, seen = [], set()
        for kw in (queries or [""]):
            page = 1
            while len(jobs) < MAX_JOBS:
                body = {"careerSiteId": site, "careerSitePageId": site, "pageNumber": page, "pageSize": PAGE,
                        "cultureId": ctx.get("cultureID") or 1, "searchText": kw, "cultureName": culture,
                        "states": [], "countryCodes": [], "cities": [], "placeID": "", "radius": None,
                        "postingsWithinDays": None, "customFieldCheckboxKeys": [], "customFieldDropdowns": [],
                        "customFieldRadios": []}
                d = http.request_json("POST", f"{cloud.rstrip('/')}/rec-job-search/external/jobs",
                                      body=json.dumps(body),
                                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
                data = (d or {}).get("data") or {}
                reqs = data.get("requisitions") or []
                for r in reqs:
                    rid = str(r.get("requisitionId"))
                    if rid in seen or not r.get("displayJobTitle"):
                        continue
                    seen.add(rid)
                    locs = r.get("locations") or [{}]
                    jobs.append(Job(
                        title=r["displayJobTitle"].strip(),
                        url=f"https://{corp}.csod.com/ux/ats/careersite/{site}/home/requisition/{rid}?c={corp}",
                        location=join_location(locs[0].get("city"), locs[0].get("state"), locs[0].get("country")),
                        posted=_date(r.get("postingEffectiveDate"), culture),
                        description=strip_html(r.get("externalDescription") or "")[:2000],
                        extra={"id": rid}))
                if not reqs or page * PAGE >= int(data.get("totalCount") or 0):
                    break
                page += 1
        return jobs


def _date(s, culture):
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", (s or "").strip())
    if not m:
        return None
    a, b, y = m.groups()
    mo, d = (a, b) if culture == "en-US" else (b, a)
    return f"{y}-{int(mo):02d}-{int(d):02d}" if int(mo) <= 12 and int(d) <= 31 else None
