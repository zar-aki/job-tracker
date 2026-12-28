"""Offres déjà vues (data/jobs_seen.csv) : évite de notifier deux fois la même.

Une offre est reconnue par son adresse, sinon par son contenu : même titre, même
entreprise, même lieu. Son adresse peut en effet changer (page lue par l'IA, nouvelle
API), et la même offre arrive par plusieurs sources (page carrières, LinkedIn, Indeed).

Sur une page carrières, un même contenu à une nouvelle adresse est pourtant un AUTRE
poste dans deux cas :
  - l'offre déjà vue y est toujours en ligne à son ancienne adresse ;
  - elle en avait disparu depuis `pipeline.repost_days` jours (un simple changement
    d'adresse se fait d'une lecture à l'autre).
Quand la liste complète n'est pas connue (site d'emploi, page lue par l'IA, premières
pages seulement), un retrait est indécelable : une offre identique redevient nouvelle
après CONTENT_DAYS jours sans avoir été vue."""
from __future__ import annotations

import csv
import os
import re
import unicodedata
from collections import defaultdict
from collections.abc import Collection, Iterable
from datetime import date, timedelta

from core import DATA_DIR
from core.models import Job

CSV_PATH = os.path.join(DATA_DIR, "jobs_seen.csv")
# last_online : dernière lecture où l'offre était en ligne ; gone_since : première où elle
# n'y était plus (vides pour une offre vue seulement sur un site d'emploi)
FIELDS = ["date_found", "source", "title", "company", "location", "url", "last_online", "gone_since"]
JOBSITES = {"LinkedIn", "Indeed"}      # valeurs de `source` des sites d'emploi
CONTENT_DAYS = 60                      # vue pour la dernière fois avant : une offre identique est nouvelle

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


class _Seen:
    """Une ligne du fichier, avec ses noms normalisés."""
    def __init__(self, row: dict):
        self.row = row
        self.company = _company(row["company"] or row["source"])
        self.source = "" if row["source"] in JOBSITES else _company(row["source"])    # page carrières suivie

    @property
    def last(self) -> str:
        return self.row.get("last_online") or self.row.get("date_found") or ""

    def same_employer(self, other: _Seen) -> bool:
        """Même entreprise, ou même page suivie dont l'une des lectures ne précise pas la
        filiale (« Gucci » par l'API, « Kering » par l'IA)."""
        return _same_company(self.company, other.company) or (
            bool(self.source) and self.source == other.source and self.source in (self.company, other.company))


class SeenJobs:
    """Offres déjà notifiées, complétées au fil du run ; `save` les enregistre."""

    def __init__(self, rows: Iterable[dict] = (), today: date | None = None, repost_days: int | None = 7):
        self.today = today or date.today()
        self.repost_days = repost_days         # None : jamais considérée comme un nouveau poste
        self.fields = list(FIELDS)
        self.rows: list[dict] = []
        self.urls: set[str] = set()
        self._by_title: dict[str, list[_Seen]] = defaultdict(list)
        self._by_source: dict[str, list[_Seen]] = defaultdict(list)
        for r in rows:
            self._index(r)

    def _index(self, row: dict):
        self.rows.append(row)
        self.urls.add(row["url"])
        seen = _Seen(row)
        self._by_title[_title(row["title"])].append(seen)
        self._by_source[seen.source].append(seen)

    def _row(self, job: Job) -> dict:
        return {"date_found": self.today.isoformat(), "source": job.source, "title": job.title,
                "company": job.company or job.source, "location": job.location, "url": job.url}

    def _before(self, day: str, days: int) -> bool:
        return day <= (self.today - timedelta(days=days)).isoformat()

    def add(self, job: Job):
        self._index(self._row(job))

    def known(self, job: Job, online: Collection[str] | None = None) -> bool:
        """Déjà vue ? `online` : adresses en ligne ce soir sur la page carrières de
        l'offre (None : offre d'un site d'emploi). Une offre reconnue à une nouvelle
        adresse y est suivie désormais : l'ancienne ne vaut que pour UNE nouvelle."""
        if job.url in self.urls:
            return True
        new = _Seen(self._row(job))
        for old in self._by_title.get(_title(job.title), []):
            if self._before(old.last, CONTENT_DAYS + 1) or not new.same_employer(old) \
                    or not _same_place(job.location, old.row["location"]):
                continue
            if online is None:
                return True
            gone = old.row.get("gone_since")
            if old.row["url"] in online or (gone and self.repost_days is not None and self._before(gone, self.repost_days)):
                continue
            old.row.update(url=job.url, source=job.source, last_online=self.today.isoformat(), gone_since="")
            self.urls.add(job.url)
            if old.source != new.source:
                self._by_source[old.source].remove(old)
                self._by_source[new.source].append(old)
                old.source = new.source
            return True
        return False

    def track(self, source: str, online: Collection[str], complete: bool):
        """Note quelles offres de cette page carrières sont encore en ligne, une fois
        comparées (`known`). `complete` : la liste l'est, une offre absente est retirée."""
        for seen in self._by_source.get(_company(source), []) if source not in JOBSITES else []:
            if seen.row["url"] in online:
                seen.row.update(last_online=self.today.isoformat(), gone_since="")
            elif complete and not seen.row.get("gone_since"):
                seen.row["gone_since"] = self.today.isoformat()

    def save(self):
        os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
        with open(CSV_PATH + ".tmp", "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=self.fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(self.rows)
        os.replace(CSV_PATH + ".tmp", CSV_PATH)


def load_seen(repost_days: int | None = 7) -> SeenJobs:
    if not os.path.exists(CSV_PATH):
        return SeenJobs(repost_days=repost_days)
    with open(CSV_PATH, newline="") as f:
        reader = csv.DictReader(f)
        seen = SeenJobs(reader, repost_days=repost_days)
        seen.fields += [c for c in reader.fieldnames or [] if c not in seen.fields]      # colonnes de l'utilisateur
        return seen
