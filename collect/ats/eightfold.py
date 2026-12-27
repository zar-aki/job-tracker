"""Eightfold (Netflix, Microsoft, Northrop Grumman, Twilio…).

Le site carrières est servi par Eightfold sur un hôte de l'entreprise
(jobs.twilio.com, explore.jobs.netflix.net) ou sur {x}.eightfold.ai. Deux API
publiques coexistent selon les clients :
  GET /api/pcsx/search?domain={domaine}&start=N&num=…   (positions sous data)
  GET /api/apply/v2/jobs?domain={domaine}&start=N&num=…
Le « domaine » est celui de l'entreprise côté Eightfold (ngc.com pour
Northrop) : lu dans la page (`domain=`) ou déduit des URL."""
import re
from urllib.parse import quote, urlsplit

from .base import Board, FetchError, Job
from .registry import Provider, register

PAGE = 100
MAX_JOBS = 1000
_HOSTS = re.compile(r'https?://([\w.-]+)/careers(?:/job/\d+|\?|"|/?\s)', re.I)
_EF = re.compile(r"([\w-]+\.eightfold\.ai)", re.I)
_DOMAIN = re.compile(r"[?&;]domain=([\w-]+\.[\w.-]+)", re.I)


def _registrable(host: str) -> str:
    return ".".join(host.lower().split(".")[-2:])


@register
class Eightfold(Provider):
    name, label = "eightfold", "Eightfold"
    url_patterns = [re.compile(r"(?P<host>[\w-]+\.eightfold\.ai)", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"app.eightfold.ai", "eightfold.ai", "www.eightfold.ai"}
    needs_verify = True   # hôte/domaine devinés : vérifiés par un appel avant d'être retenus

    def board_from_match(self, m):
        return {"hosts": m.group("host").lower(), "domains": ""}

    def verify(self, board, http) -> bool:
        try:
            self._resolve(board, http)
            return True
        except FetchError:
            return False

    def from_page(self, text, url):
        """Hôtes candidats : liens « …/careers » d'un autre hôte (Netflix →
        explore.jobs.netflix.net), la page elle-même si elle mentionne
        Eightfold (jobs.twilio.com), hôtes *.eightfold.ai. Vérifiés ensuite."""
        page_host = urlsplit(url).netloc.lower()
        marker = "eightfold" in text.lower()
        hosts = [h.lower() for h in dict.fromkeys(_HOSTS.findall(text))
                 if h.lower() != page_host and not h.lower().endswith("eightfold.ai")]
        if marker:
            hosts.insert(0, page_host)
        hosts += [h.lower() for h in dict.fromkeys(_EF.findall(text)) if not h.lower().startswith(("app.", "www."))]
        hosts = list(dict.fromkeys(hosts))
        if not hosts or (not marker and not any(re.search(r"jobs|career|apply|explore", h) for h in hosts)):
            return None
        domains = list(dict.fromkeys(_DOMAIN.findall(text) + [_registrable(page_host)]
                                     + [_registrable(h) for h in hosts if "eightfold" not in h]))
        return Board(self.name, {"hosts": ",".join(hosts[:3]), "domains": ",".join(domains[:3])})

    def _page(self, http, host, domain, variant, start, query):
        if variant == "pcsx":
            u = f"https://{host}/api/pcsx/search?domain={domain}&query={quote(query)}&location=&start={start}&num={PAGE}"
        else:
            u = f"https://{host}/api/apply/v2/jobs?domain={domain}&query={quote(query)}&start={start}&num={PAGE}"
        data = http.get_json(u)
        d = data.get("data", data) if isinstance(data, dict) else {}
        return d.get("positions") or [], int(d.get("count") or 0)

    def _resolve(self, board, http):
        """Premier couple (hôte, domaine, variante d'API) qui répond."""
        p = board.params
        if "resolved" in p:
            return tuple(p["resolved"].split("|"))
        hosts = [h for h in p["hosts"].split(",") if h]
        domains = [d for d in p.get("domains", "").split(",") if d] or [_registrable(h) for h in hosts]
        for host in hosts:
            for domain in domains:
                for variant in ("pcsx", "v2"):
                    try:
                        pos, total = self._page(http, host, domain, variant, 0, "")
                    except FetchError:
                        continue
                    if pos:
                        p["resolved"] = f"{host}|{domain}|{variant}"   # mémorisé avec la détection
                        return host, domain, variant
        raise FetchError("Eightfold : aucune API ne répond", transient=False)

    def fetch(self, board: Board, http, queries=None, max_jobs: int | None = None):
        max_jobs = MAX_JOBS if max_jobs is None else max_jobs
        host, domain, variant = self._resolve(board, http)
        jobs, seen = [], set()
        for q in (queries or [""]):
            start = 0
            while start < max_jobs:
                pos, total = self._page(http, host, domain, variant, start, q)
                for j in pos:
                    url = j.get("canonicalPositionUrl") or j.get("positionUrl") or f"/careers/job/{j.get('id')}"
                    if url.startswith("/"):
                        url = f"https://{host}{url}"
                    if url in seen or not j.get("name"):
                        continue
                    seen.add(url)
                    locs = j.get("locations") or ([j["location"]] if j.get("location") else [])
                    ts = j.get("postedTs") or j.get("t_create")
                    jobs.append(Job(title=j["name"].strip(), url=url, location="; ".join(map(str, locs[:3])),
                                    posted=_date(ts), extra={"id": str(j.get("id"))}))
                start += len(pos)      # pcsx sert 10 offres par page quel que soit `num`
                if not pos or start >= total:
                    break
        return jobs


def _date(ts):
    import datetime
    try:
        ts = int(ts or 0)
    except (TypeError, ValueError):
        return None
    if ts <= 0:
        return None
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%d")
