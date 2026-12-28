"""Avature (TotalEnergies…) : site rendu côté serveur, liste à
`{base}/careers/SearchJobs/[{mot-clé}]?jobOffset=N`, fiches `/careers/JobDetail/{slug}/{id}`."""
import html as htmllib
import re
from urllib.parse import quote

from .base import Board, FetchError, Job, absolute, read_pages, strip_html
from .registry import Provider, register

MAX_PAGES = 40
_PAGE = re.compile(r"https?://([\w.-]+)/([a-z]{2}_[A-Z]{2})/(\w+)/(?:SearchJobs|JobDetail)", re.I)
_ITEM = re.compile(r'<a[^>]+href="(?P<href>[^"]*/JobDetail/[^"?]*?/(?P<id>\d+))(?:\?[^"]*)?"[^>]*>(?P<title>.*?)</a>', re.I | re.S)
_LOC = re.compile(r'class="[^"]*list-item-(?:location|jobLocation|jobCity|city|jobCountry|country)\b[^"]*"[^>]*>(.*?)</li>',
                  re.I | re.S)
# présentation en tableau (emplois.bnc.ca) : « <td>Montreal, Quebec</td> » juste après le titre
_CELL = re.compile(r"</th>\s*<td[^>]*>\s*([^<,\d]{2,40},[^<\d]{2,40}?)\s*</td>", re.I)
_DATE = re.compile(r'class="[^"]*list-item-jobCreationDate[^"]*"[^>]*>\s*(\d{2})-(\d{2})-(\d{4})', re.I)


@register
class Avature(Provider):
    name, label = "avature", "Avature"
    url_patterns = [re.compile(r"(?P<host>[\w-]+\.avature\.(?:net|cn))(?:/(?P<locale>[a-z]{2}_[A-Z]{2}))?", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"www.avature.net"}
    needs_verify = True   # un lien vers une autre filiale (danonechina.avature.cn) n'est pas la bonne

    def verify(self, board, http):
        try:
            _, text = http.get_text(f"{board.params['base']}/SearchJobs/?jobOffset=0")
        except FetchError:
            return False
        return bool(_ITEM.search(text))

    def board_from_match(self, m):
        return {"base": f"https://{m.group('host')}/{m.group('locale') or 'en_US'}/careers"}

    def from_page(self, text, url):
        m = _PAGE.search(url) or _PAGE.search(text)
        if m and ("avature" in text.lower() or "JobDetail" in text or "SearchJobs" in text):
            return Board(self.name, {"base": f"https://{m.group(1)}/{m.group(2)}/{m.group(3)}"})
        return None

    def fetch(self, board: Board, http, queries=None):
        base, sizes = board.params["base"], {}

        def page(query, n):
            offset = n * sizes.get(query, 0)
            final, text = http.get_text(f"{base}/SearchJobs/{quote(query, safe='')}?jobOffset={offset}")
            jobs = self.parse(text, final)
            sizes.setdefault(query, len(jobs))
            return jobs
        return read_pages(page, queries, MAX_PAGES)

    def parse(self, text: str, page_url: str) -> list[Job]:
        jobs, seen = [], set()
        items = list(_ITEM.finditer(text))
        for i, m in enumerate(items):
            jid, title = m.group("id"), strip_html(m.group("title"))
            if jid in seen or not title:
                continue
            seen.add(jid)
            end = items[i + 1].start() if i + 1 < len(items) else min(len(text), m.end() + 3000)
            loc = _LOC.search(text, m.end(), end) or _CELL.search(text, m.end(), end)
            date = _DATE.search(text, m.end(), end)
            jobs.append(Job(title=title, url=absolute(page_url, htmllib.unescape(m.group("href"))),
                            location=strip_html(loc.group(1)).split("•")[0].strip() if loc else "",
                            posted=f"{date.group(3)}-{date.group(2)}-{date.group(1)}" if date else None,
                            extra={"id": jid}))
        return jobs
