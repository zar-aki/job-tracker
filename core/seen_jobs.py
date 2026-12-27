"""Offres déjà vues (data/jobs_seen.csv) : évite de notifier deux fois la même.

Une offre est reconnue par son adresse. Pour les sites d'emploi (LinkedIn, Indeed)
cela ne suffit pas : la même offre arrive par plusieurs sources (page carrières,
alerte LinkedIn, Indeed) et son lien Indeed change à chaque recherche. Elle est
donc aussi reconnue par son contenu : même titre, même entreprise, même lieu."""
from __future__ import annotations

import csv
import os
import re
import unicodedata
from collections import defaultdict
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


class SeenJobs:
    """Offres déjà notifiées, complétées au fil du run."""

    def __init__(self, rows: list[dict] = (), today: date | None = None):
        self.urls: set[str] = set()
        self._by_title: dict[str, list[tuple[str, str, bool]]] = defaultdict(list)
        oldest = ((today or date.today()) - timedelta(days=CONTENT_DAYS)).isoformat()
        for r in rows:
            self.urls.add(r["url"])
            if (r.get("date_found") or "") >= oldest:
                self._remember(r["title"], r["company"], r["location"], r["source"] in JOBSITES)

    def _remember(self, title: str, company: str, location: str, jobsite: bool):
        self._by_title[_title(title)].append((_company(company), location or "", jobsite))

    def add(self, job: Job, jobsite: bool = False):
        self.urls.add(job.url)
        self._remember(job.title, job.company or job.source, job.location, jobsite)

    def __contains__(self, job: Job) -> bool:
        return self.known(job)

    def known(self, job: Job, jobsite: bool = False) -> bool:
        """Déjà vue ? Une offre d'un site d'emploi est comparée par son contenu à
        toutes les autres ; une offre de page carrières (adresse stable, une par
        poste) seulement à celles des sites d'emploi."""
        if job.url in self.urls:
            return True
        company = _company(job.company or job.source)
        return any((jobsite or from_jobsite) and _same_company(company, c) and _same_place(job.location, loc)
                   for c, loc, from_jobsite in self._by_title.get(_title(job.title), []))


def load_seen(today: date | None = None) -> SeenJobs:
    if not os.path.exists(CSV_PATH):
        return SeenJobs()
    with open(CSV_PATH, newline="") as f:
        return SeenJobs(list(csv.DictReader(f)), today)


def append_jobs(jobs: list[Job]):
    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    new_file = not os.path.exists(CSV_PATH)
    with open(CSV_PATH, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            writer.writeheader()
        for j in jobs:
            row = {"source": j.source, "title": j.title, "company": j.company or j.source,
                   "location": j.location, "url": j.url}
            writer.writerow({**row, "date_found": date.today().isoformat()})
