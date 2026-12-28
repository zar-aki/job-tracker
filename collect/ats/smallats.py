"""ATS de moindre diffusion, chacun avec une API publique simple.

* HiBob : GET https://{x}.careers.hibob.com/api/job-ad (en-tête
  `companyidentifier: {x}`, comme la page publique).
* Kula : GET careers.kula.ai/api/internal/ats_job_posts?accountName={x}.
* Njoyn (CGI…) : tableau HTML de `xweb.asp?CLID={id}&page=joblisting`, les 50 offres les
  plus récentes (les pages suivantes et la recherche ne sont pas servies aux robots)."""
import html as htmllib
import re
from urllib.parse import quote, urlsplit

from .base import Board, FetchError, Job, Partial, join_location, read_pages, strip_html
from .registry import Provider, register


@register
class HiBob(Provider):
    name, label = "hibob", "HiBob"
    url_patterns = [re.compile(r"(?P<token>[\w-]+)\.careers\.hibob\.com", re.I)]

    def fetch(self, board: Board, http, queries=None):
        t = board.params["token"]
        d = http.request_json("GET", f"https://{t}.careers.hibob.com/api/job-ad",
                              headers={"companyidentifier": t})
        if not isinstance(d, dict):
            raise FetchError("HiBob : réponse inattendue", transient=False)
        items = d.get("jobAdDetails") or []
        return [Job(title=j.get("title", "").strip(), url=f"https://{t}.careers.hibob.com/jobs/{j.get('id')}",
                    location=join_location(j.get("site"), j.get("country")),
                    remote=True if (j.get("site") or "").casefold() == "remote" else None,
                    description=strip_html(j.get("description") or "")[:2000], extra={"id": str(j.get("id"))})
                for j in items if j.get("title")]


@register
class Kula(Provider):
    name, label = "kula", "Kula"
    url_patterns = [re.compile(r"careers\.kula\.ai/(?P<token>[\w-]+)", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"api"}

    def fetch(self, board: Board, http, queries=None):
        t = board.params["token"]
        jobs = []
        for page in range(1, 11):
            d = http.get_json(f"https://careers.kula.ai/api/internal/ats_job_posts?accountName={t}"
                              f"&page={page}&type=ats_job_post.index&items=99")
            if not isinstance(d, dict) or "data" not in d:
                raise FetchError("Kula : réponse inattendue", transient=False)
            for j in d["data"]:
                a = j.get("ats_job") or {}
                offices = a.get("offices") or []
                jobs.append(Job(title=(j.get("title") or "").strip(), url=f"https://careers.kula.ai/{t}/{j.get('id')}",
                                location="; ".join(o.get("location") or o.get("name", "") for o in offices),
                                remote=True if a.get("workplace") == "remote" else None,
                                posted=(j.get("launch_at") or "")[:10] or None,
                                description=strip_html(a.get("job_description") or "")[:2000],
                                extra={"id": str(j.get("id"))}))
            if page >= int((d.get("meta") or {}).get("pages") or 1):
                break
        return [j for j in jobs if j.title]


_NJ_ROW = re.compile(r"<tr[^>]*>\s*<td>\s*<a href='(?P<href>xweb\.asp\?[^']*Jobid=(?P<id>[^&']+)[^']*)'>[^<]*</a>\s*</td>"
                     r"\s*<td>(?P<title>.*?)</td>\s*<td>.*?</td>\s*<td>(?P<city>.*?)</td>\s*<td[^>]*>(?P<country>.*?)</td>",
                     re.I | re.S)


@register
class Njoyn(Provider):
    name, label = "njoyn", "Njoyn"
    url_patterns = [re.compile(r"(?P<host>[\w-]+)\.njoyn\.com/corp/xweb/xweb\.asp\?[^\"'\s]*?clid=(?P<clid>\d+)", re.I)]

    def fetch(self, board: Board, http, queries=None):
        p = board.params
        base = f"https://{p['host'].lower()}.njoyn.com/corp/xweb/"
        _, text = http.get_text(f"{base}xweb.asp?CLID={p['clid']}&page=joblisting")
        jobs, seen = [], set()
        for m in _NJ_ROW.finditer(text):
            if m.group("id") in seen:
                continue
            seen.add(m.group("id"))
            jobs.append(Job(title=strip_html(m.group("title")), url=base + htmllib.unescape(m.group("href")),
                            location=join_location(strip_html(m.group("city")), strip_html(m.group("country"))),
                            extra={"id": m.group("id")}))
        more = re.search(r"Page 1 of (\d+)", text)
        return Partial(jobs) if more and int(more.group(1)) > 1 else jobs


@register
class AdpWfn(Provider):
    """ADP Workforce Now : API publique du « career center » (cid dans le lien)."""
    name, label = "adp", "ADP Workforce Now"
    url_patterns = [re.compile(r"workforcenow\.adp\.com/mascsr/default/mdf/recruitment/recruitment\.html\?"
                               r"(?:[^\"'\s]*?&(?:amp;)?)?cid=(?P<cid>[0-9a-f-]{36})", re.I)]

    def fetch(self, board: Board, http, queries=None):
        cid = board.params["cid"]
        api = ("https://workforcenow.adp.com/mascsr/default/careercenter/public/events/staffing/v1/"
               f"job-requisitions?cid={cid}&lang=en_US&locale=en_US&$top=50&$skip={{}}")
        page = ("https://workforcenow.adp.com/mascsr/default/mdf/recruitment/recruitment.html"
                f"?cid={cid}&jobId={{}}&lang=en_US")
        jobs, skip = [], 0
        while skip < 1000:
            d = http.get_json(api.format(skip))
            items = d.get("jobRequisitions") if isinstance(d, dict) else None
            if items is None:
                raise FetchError("ADP : réponse inattendue", transient=False)
            for j in items:
                locs = [(l.get("nameCode") or {}).get("shortName", "") for l in j.get("requisitionLocations") or []]
                jobs.append(Job(title=(j.get("requisitionTitle") or "").strip(), url=page.format(j.get("itemID")),
                                location="; ".join(filter(None, locs)), posted=(j.get("postDate") or "")[:10] or None,
                                extra={"id": str(j.get("itemID"))}))
            skip += len(items)
            total = int(((d.get("meta") or {}).get("totalNumber")) or 0)
            if not items or skip >= total:
                break
        return [j for j in jobs if j.title]


_PX_ITEM = re.compile(r'<a[^>]+class="results-list__item-title--link"[^>]*href="(?P<href>/[^"]+/job/(?P<id>[\w-]+))"[^>]*>'
                      r'(?P<title>.*?)</a>', re.I | re.S)
_PX_LOC = re.compile(r'results-list__item-street--label">(.*?)</span>', re.I | re.S)


@register
class ParadoxSites(Provider):
    """Sites carrières hébergés par Paradox (cdn.sites.paradox.ai) :
    `{site}/jobs/page/N[?keyword=…]`, fiches `/{intitulé}/job/{id}` (HTML serveur)."""
    name, label = "paradox", "Paradox (site carrières)"
    MAX_PAGES = 40

    def from_page(self, text, url):
        if "sites.paradox.ai" in text and "results-list__item-title--link" in text:
            u = urlsplit(url)
            return Board(self.name, {"base": f"{u.scheme}://{u.netloc}"})
        return None

    def fetch(self, board: Board, http, queries=None):
        base = board.params["base"]

        def page(query, n):
            path = f"/jobs/page/{n + 1}" if n or not query else "/jobs"
            return self.parse(http.get_text(base + path + (f"?keyword={quote(query)}" if query else ""))[1], base)
        return read_pages(page, queries, self.MAX_PAGES)

    def parse(self, text: str, base: str) -> list[Job]:
        jobs, items = {}, list(_PX_ITEM.finditer(text))
        for i, m in enumerate(items):            # le lien peut être répété pour une même offre
            loc = _PX_LOC.search(text, m.end(), items[i + 1].start() if i + 1 < len(items) else len(text))
            place = strip_html(loc.group(1)) if loc else ""
            job = jobs.setdefault(m.group("id"), Job(title=strip_html(m.group("title")), url=base + m.group("href"),
                                                     location=place, extra={"id": m.group("id")}))
            job.location = job.location or place
        return list(jobs.values())


@register
class Jobvite(Provider):
    """Jobvite : page publique `jobs.jobvite.com/{x}/jobs`, tableau `jv-job-list`,
    paginé par `?p=N` (à partir de 0)."""
    name, label = "jobvite", "Jobvite"
    url_patterns = [re.compile(r"jobs\.jobvite\.com/(?P<token>[\w-]+)", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"careers", "jobs", "assets"}
    MAX_PAGES = 30
    _ROW = re.compile(r'<a[^>]+href="(?P<href>/[\w-]+/job/(?P<id>\w+))"[^>]*>(?P<title>.*?)</a>'
                      r'(?:(?:(?!<a\s).)*?class="jv-job-list-location"[^>]*>(?P<loc>.*?)</td>)?', re.S)

    def fetch(self, board: Board, http, queries=None):
        t = board.params["token"]
        jobs, seen = [], set()
        for p in range(self.MAX_PAGES):
            _, text = http.get_text(f"https://jobs.jobvite.com/{t}/jobs" + (f"?p={p}" if p else ""))
            new = 0
            for m in self._ROW.finditer(text):
                if m.group("id") in seen:
                    continue
                seen.add(m.group("id"))
                new += 1
                loc = re.sub(r"\s*,\s*", ", ", strip_html(m.group("loc") or ""))
                jobs.append(Job(title=strip_html(m.group("title")), url="https://jobs.jobvite.com" + m.group("href"),
                                location=loc, extra={"id": m.group("id")}))
            if not new:
                break
        return jobs


@register
class Rippling(Provider):
    """Rippling Recruiting : `ats.rippling.com/{x}/jobs` ou widget
    `<div id="rr-job-board" data-job-board-id="{x}">` ; API publique
    `api.rippling.com/platform/api/ats/v1/board/{x}/jobs`."""
    name, label = "rippling", "Rippling Recruiting"
    url_patterns = [re.compile(r"ats\.rippling\.com/(?:[a-z]{2}-[A-Z]{2}/)?(?P<token>[\w-]+)", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"api", "embeds", "static"}

    def from_page(self, text, url):
        m = re.search(r'data-job-board-id="([\w-]+)"', text)
        return Board(self.name, {"token": m.group(1)}) if m and "rippling" in text else None

    def fetch(self, board: Board, http, queries=None):
        t = board.params["token"]
        d = http.get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{t}/jobs")
        if not isinstance(d, list):
            raise FetchError("Rippling : réponse inattendue", transient=False)
        jobs = {}
        for j in d:                              # une ligne par lieu pour une même offre
            url = j.get("url") or f"https://ats.rippling.com/{t}/jobs/{j.get('uuid')}"
            place = (j.get("workLocation") or {}).get("label") or ""
            if url in jobs:
                jobs[url].location += f" / {place}" if place else ""
            elif j.get("name"):
                jobs[url] = Job(title=j["name"].strip(), url=url, location=place, extra={"id": j.get("uuid")})
        return list(jobs.values())


@register
class Breezy(Provider):
    """Breezy HR : `{x}.breezy.hr` ; liste publique JSON `{x}.breezy.hr/json`."""
    name, label = "breezy", "Breezy HR"
    url_patterns = [re.compile(r"(?P<token>[\w-]+)\.breezy\.hr", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"www", "app", "api", "assets", "marketing"}

    def fetch(self, board: Board, http, queries=None):
        t = board.params["token"]
        d = http.get_json(f"https://{t}.breezy.hr/json")
        if not isinstance(d, list):
            raise FetchError("Breezy : réponse inattendue", transient=False)
        jobs = []
        for j in d:
            if not j.get("name"):
                continue
            loc = j.get("location") or {}
            jobs.append(Job(title=j["name"].strip(), url=j.get("url") or f"https://{t}.breezy.hr/p/{j.get('friendly_id')}",
                            location=loc.get("name") or join_location(loc.get("city"), (loc.get("country") or {}).get("name")),
                            remote=bool(loc.get("is_remote")) or None,
                            posted=(j.get("published_date") or "")[:10] or None, extra={"id": j.get("id")}))
        return jobs
