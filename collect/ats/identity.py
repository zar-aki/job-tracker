"""Identité d'un tableau d'offres hébergé chez un ATS : nom de l'employeur
(et site web quand l'ATS le publie). Sert à valider une sonde « au nom de
l'entreprise » quand les offres ne peuvent pas être recoupées avec la page
carrières (page rendue en JavaScript, ou site qui refuse les robots)."""
from __future__ import annotations

import html
import re
import unicodedata
from typing import Optional
from urllib.parse import urlsplit

from .base import Board, FetchError

STOP = {"inc", "llc", "ltd", "limited", "corp", "corporation", "company", "co", "sa", "sas", "se", "ag",
        "group", "groupe", "plc", "gmbh", "bv", "nv", "technologies", "technology", "tech", "labs", "lab",
        "hq", "careers", "career", "jobs", "job", "at", "the", "international", "holdings", "global",
        "ai", "io", "official", "carrieres", "emplois", "recrutement", "join", "us", "openings", "of",
        "board", "page", "positions", "current", "industries", "systems", "software", "solutions",
        "services", "platforms", "studio", "studios"}
# ATS où le nom vient du compte de l'employeur (et non de l'URL tapée)
NAME_TRUSTED = {"greenhouse", "workable", "ashby", "lever", "recruitee", "smartrecruiters"}
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_OG = re.compile(r'<meta[^>]+property="og:site_name"[^>]+content="([^"]+)"', re.I)


# Mots descriptifs tolérés en fin de nom du compte : « Chime Financial, Inc »
DESCRIPTORS = {"financial", "finance", "bank", "health", "healthcare", "therapeutics", "bio", "energy",
               "power", "robotics", "games", "networks", "network", "media", "pharma",
               "pharmaceuticals", "foods", "airlines", "partners", "capital", "security", "data", "cloud",
               "nuclear", "usa", "canada", "france"}


def words(name: str) -> list[str]:
    s = unicodedata.normalize("NFKD", html.unescape(name or "")).encode("ascii", "ignore").decode()
    s = s.casefold().replace("&", " and ").replace("+", " and ")
    return [w for w in re.split(r"[^a-z0-9]+", s) if w and w not in STOP]


def key(name: str) -> str:
    """« Johnson & Johnson Inc. » → « johnsonandjohnson »."""
    s = unicodedata.normalize("NFKD", html.unescape(name or "")).encode("ascii", "ignore").decode()
    s = s.casefold().replace("&", " and ").replace("+", " and ")
    words = [w for w in re.split(r"[^a-z0-9]+", s) if w and w not in STOP]
    return "".join(words)


def same_name(a: str, b: str) -> bool:
    ka, kb = key(a), key(b)
    if not ka or not kb:
        return False
    if ka == kb:   # suffixes d'entreprise (Inc, Industries, Technologies…) déjà retirés
        return True
    wa, wb = words(a), words(b)
    short, long_ = sorted((wa, wb), key=len)
    return (len("".join(short)) >= 4 and long_[:len(short)] == short
            and all(w in DESCRIPTORS for w in long_[len(short):]))


def registrable(url_or_host: str) -> str:
    host = urlsplit(url_or_host).netloc if "//" in url_or_host else url_or_host
    parts = host.lower().split(":")[0].split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "gouv", "gov", "ac", "org") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _title(text: str) -> str:
    og = _OG.search(text)
    if og:
        return html.unescape(og.group(1)).strip()
    m = _TITLE.search(text)
    if not m:
        return ""
    t = html.unescape(re.sub(r"\s+", " ", m.group(1))).strip()
    t = re.sub(r"^(jobs|careers|current openings|offres d'emploi)\s+(at|chez|@)\s+", "", t, flags=re.I)
    t = re.split(r"\s+[-|–—:]\s+", t)[0]
    return re.sub(r"\s+(jobs|careers|career site)$", "", t, flags=re.I)


def identity(board: Board, http) -> tuple[str, str]:
    """(nom, site web) de l'employeur derrière ce tableau ; chaînes vides si inconnu."""
    p, a = board.params, board.ats
    try:
        if a == "greenhouse":
            d = http.get_json(f"https://boards-api.greenhouse.io/v1/boards/{p['token']}")
            return d.get("name") or "", ""
        if a == "workable":
            d = http.get_json(f"https://apply.workable.com/api/v1/widget/accounts/{p['token']}")
            return d.get("name") or "", d.get("url") or ""
        if a == "ashby":
            _, t = http.get_text(f"https://jobs.ashbyhq.com/{p['token']}")
            m = re.search(r'"organization"\s*:\s*\{[^{}]*?"name"\s*:\s*"([^"]+)"[^{}]*?"publicWebsite"\s*:\s*"?([^",]*)', t)
            return (m.group(1), m.group(2).replace("null", "")) if m else (_title(t), "")
        if a == "recruitee":
            d = http.get_json(f"https://{p['token']}.recruitee.com/api/offers/")
            offers = d.get("offers") or []
            return (offers[0].get("company_name") or "", "") if offers else ("", "")
        pages = {
            "lever": f"https://jobs{'.eu' if p.get('eu') else ''}.lever.co/{p.get('token')}",
            "smartrecruiters": f"https://careers.smartrecruiters.com/{p.get('token')}",
            "teamtailor": f"https://{p.get('token')}.teamtailor.com/",
            "personio": f"https://{p.get('token')}.jobs.personio.{p.get('tld', 'de')}/",
            "bamboohr": f"https://{p.get('token')}.bamboohr.com/careers",
        }
        if a in pages:
            _, t = http.get_text(pages[a])
            site = ""
            m = re.search(r'class="main-header-logo"[^>]*href="(https?://[^"]+)"', t)
            if m:
                site = m.group(1)
            return _title(t), site
    except (FetchError, ValueError, AttributeError):
        pass
    return "", ""


def belongs(board: Board, jobs: list, http, name: Optional[str], site_url: str) -> bool:
    """Le tableau est-il celui de cette entreprise ? Site web de l'employeur ou
    liens d'offres sur le domaine de l'entreprise ; sinon nom identique."""
    domain = registrable(site_url) if site_url else ""
    for j in jobs[:50]:
        if domain and registrable(j.url) == domain:
            return True
    who, web = identity(board, http)
    if domain and web:
        # site web publié par l'employeur : preuve, dans un sens ou dans l'autre
        # (homonymes : « Vinci » → getvinci.ai, « Radiant » → radiant.co)
        return registrable(web) == domain
    if board.ats not in NAME_TRUSTED and key(who) == key(str(board.params.get("token", ""))):
        return False   # BambooHR, Personio, Teamtailor : page qui reprend le jeton tapé (démos)
    if who and name and same_name(who, name):
        return True
    host_label = domain.split(".")[0] if domain else ""
    return bool(who and host_label and len(host_label) >= 5 and key(who) == host_label)
