import re
import xml.etree.ElementTree as ET

from .base import Board, FetchError, Job, strip_html
from .registry import Provider, register


@register
class Personio(Provider):
    name, label = "personio", "Personio"
    url_patterns = [re.compile(r"(?P<token>[\w-]+)\.jobs\.personio\.(?P<tld>de|com)", re.I)]

    def fetch(self, board: Board, http, queries=None):
        t, tld = board.params["token"], board.params.get("tld", "de")
        _, text = http.get_text(f"https://{t}.jobs.personio.{tld}/xml")
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            raise FetchError("XML Personio invalide", transient=False)
        jobs = []
        for pos in root.iter("position"):
            def g(tag):
                el = pos.find(tag)
                return (el.text or "").strip() if el is not None else ""
            desc = " ".join(strip_html(v.text) for v in pos.iter("value") if v.text)
            jobs.append(Job(
                title=g("name"),
                url=f"https://{t}.jobs.personio.{tld}/job/{g('id')}",
                location=g("office"),
                posted=g("createdAt")[:10] or None,
                description=desc[:3000],
                extra={"id": g("id")},
            ))
        return jobs
