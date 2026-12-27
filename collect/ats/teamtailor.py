import re
import xml.etree.ElementTree as ET

from urllib.parse import urlsplit

from .base import Board, FetchError, Job, strip_html
from .registry import Provider, register

_ns = {"tt": "https://teamtailor.com/locations"}


@register
class Teamtailor(Provider):
    name, label = "teamtailor", "Teamtailor"
    url_patterns = [re.compile(r"(?P<token>[\w-]+)\.teamtailor\.com", re.I)]
    ignored_tokens = Provider.ignored_tokens | {"career", "careers", "app", "support"}

    def from_page(self, text, url):
        """Site Teamtailor sur domaine personnalisé (career.spendesk.com) : le
        flux RSS est servi à la racine du même domaine."""
        if "teamtailor-cdn.com" in text:
            u = urlsplit(url)
            return Board(self.name, {"base": f"{u.scheme}://{u.netloc}"})
        return None

    def fetch(self, board: Board, http, queries=None):
        base = board.params.get("base") or f"https://{board.params['token']}.teamtailor.com"
        _, text = http.get_text(f"{base}/jobs.rss")
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            raise FetchError("RSS Teamtailor invalide", transient=False)
        jobs = []
        for it in root.iter("item"):
            def g(tag):
                el = it.find(tag)
                return (el.text or "").strip() if el is not None else ""
            cities = [c.text.strip() for c in it.iter("{https://teamtailor.com/locations}city") if c.text]
            jobs.append(Job(
                title=g("title"),
                url=g("link"),
                location=", ".join(dict.fromkeys(cities)),
                description=strip_html(g("description")),
                remote=True if g("remoteStatus") in ("fully", "hybrid") else None,
                extra={"id": (re.search(r"/jobs/(\d+)", g("link")) or [None, ""])[1]},
            ))
        return jobs
