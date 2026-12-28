"""Offres déjà vues (data/jobs_seen.csv) : évite de notifier deux fois la même.

Une offre est reconnue par son adresse, sinon par son contenu : même titre, même
entreprise, même lieu. Son adresse peut en effet changer (page lue par l'IA, nouvelle
API), et la même offre arrive par plusieurs sources (page carrières, LinkedIn, Indeed).

Seule exception, pour les pages carrières : si l'offre déjà vue y est TOUJOURS en ligne
à son ancienne adresse, la nouvelle est un autre poste au même intitulé, et compte. Les
sites d'emploi n'y ont pas droit : le lien Indeed d'une offre change à chaque recherche."""
from __future__ import annotations

import csv
import os
import re
import unicodedata
from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta

from core import DATA_DIR
from core.models import Job

CSV_PATH = os.path.join(DATA_DIR, "jobs_seen.csv")
FIELDS = ["date_found", "source", "title", "company", "location", "url"]
JOBSITES = {"LinkedIn", "Indeed"}      # valeurs de `source` des sites d'emploi
CONTENT_DAYS = 60                      # au-delà, une offre identique est une nouvelle publication

_GENDER = re.compile(r"[(\[]?\b[hfmwdxn]b?(?:\s*[/|]\s*[hfmwdxn]b?){1,3}\b[)\]]?", re.I)   # (H/F), m/f/d, F/H/NB
_LEGAL = re.compile(r"\b(?:inc|ltd|llc|corp|gmbh|sas|sasu|sarl|sa|plc|bv|ag|se|limited|corporation|group|groupe)\b")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).casefold()
    return re.sub(r"[\W_]+", " ", s).strip()


def _title(s: str) -> str:
    return _norm(_GENDER.sub(" ", s or ""))


def _company(s: str) -> str:
    n = _norm(s)
    return re.sub(r"\s+", " ", _LEGAL.sub(" ", n)).strip() or n


def _same_company(a: str, b: str) -> bool:
    """Égales, ou l'une commence par l'autre (« Ubisoft » / « Ubisoft Montréal »)."""
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    return len(short) >= 4 and long.startswith(short + " ")


def _same_place(a: str, b: str) -> bool:
    """« Paris (75) », « Paris 2e (75) » et « Paris, Île-de-France, France » : la
    ville de l'un figure dans l'autre. Lieu inconnu : ne départage pas."""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return True
    city = lambda s: _norm(re.split(r"[,(/·]| - ", s)[0]) or _norm(s)
    return f" {city(a)} " in f" {nb} " or f" {city(b)} " in f" {na} "


@dataclass
class _Seen:
    url: str
    company: str                       # noms normalisés
    source: str                        # entreprise suivie ("" pour un site d'emploi)
    location: str


def _entry(company: str, source: str, location: str, url: str) -> _Seen:
    return _Seen(url, _company(company or source), "" if source in JOBSITES else _company(source), location or "")


def _same_employer(a: _Seen, b: _Seen) -> bool:
    """Même entreprise, ou même page suivie dont l'une des lectures ne précise pas la
    filiale (« Gucci » par l'API, « Kering » par l'IA)."""
    return _same_company(a.company, b.company) or (
        bool(a.source) and a.source == b.source and a.source in (a.company, b.company))


class SeenJobs:
    """Offres déjà notifiées, complétées au fil du run."""

    def __init__(self, rows: list[dict] = (), today: date | None = None):
        self.urls: set[str] = set()
        self.moved: dict[str, str] = {}        # ancienne adresse → nouvelle, constatées ce run
        self._by_title: dict[str, list[_Seen]] = defaultdict(list)
        oldest = ((today or date.today()) - timedelta(days=CONTENT_DAYS)).isoformat()
        for r in rows:
            self.urls.add(r["url"])
            if (r.get("date_found") or "") >= oldest:
                self._by_title[_title(r["title"])].append(
                    _entry(r["company"], r["source"], r["location"], r["url"]))

    def add(self, job: Job):
        self.urls.add(job.url)
        self._by_title[_title(job.title)].append(_entry(job.company, job.source, job.location, job.url))

    def known(self, job: Job, online: Collection[str] | None = None) -> bool:
        """Déjà vue ? `online` : adresses en ligne ce soir sur la page carrières de
        l'offre (None : offre d'un site d'emploi). Une offre reconnue à une nouvelle
        adresse y est suivie désormais : l'ancienne ne vaut que pour UNE nouvelle."""
        if job.url in self.urls:
            return True
        new = _entry(job.company, job.source, job.location, job.url)
        for old in self._by_title.get(_title(job.title), []):
            if _same_employer(new, old) and _same_place(new.location, old.location) \
                    and (online is None or old.url not in online):
                if online is not None:
                    first = next((k for k, v in self.moved.items() if v == old.url), old.url)
                    self.moved[first] = job.url
                    self.urls.add(job.url)
                    old.url = job.url
                return True
        return False


def load_seen(today: date | None = None) -> SeenJobs:
    if not os.path.exists(CSV_PATH):
        return SeenJobs()
    with open(CSV_PATH, newline="") as f:
        return SeenJobs(list(csv.DictReader(f)), today)


def save_seen(jobs: list[Job], moved: dict[str, str] | None = None):
    """Ajoute les offres notifiées, et met à jour l'adresse de celles qui en ont changé."""
    today, rows, fields = date.today().isoformat(), [], FIELDS
    if os.path.exists(CSV_PATH):
        with open(CSV_PATH, newline="") as f:
            reader = csv.DictReader(f)
            rows, fields = list(reader), FIELDS + [c for c in reader.fieldnames or [] if c not in FIELDS]
    for r in rows:
        if r["url"] in (moved or {}):
            r.update(url=moved[r["url"]], date_found=today)
    rows += [{"date_found": today, "source": j.source, "title": j.title, "company": j.company or j.source,
              "location": j.location, "url": j.url} for j in jobs]
    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    with open(CSV_PATH + ".tmp", "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    os.replace(CSV_PATH + ".tmp", CSV_PATH)
