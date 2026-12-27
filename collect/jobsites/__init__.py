"""Sites d'emploi (LinkedIn, Indeed) : des offres de TOUTES les entreprises, en
complément des pages carrières suivies une à une.

Aucun des deux sites n'est interrogé par un robot : LinkedIn l'interdit
(robots.txt : `Disallow: /`) et n'a pas d'API de recherche ; Indeed ferme ses fiches
d'offre et répond 403 sur ses pages de résultats. On passe par les voies qu'ils
ouvrent eux-mêmes :

* `email_alerts`     : alertes e-mail LinkedIn et Indeed, lues dans ta boîte (IMAP,
  lecture seule, gratuit) ;
* `indeed_connector` : connecteur officiel Indeed de Claude, appelé par `claude -p`.

Tour d'horizon des voies possibles : docs/linkedin_indeed.md.
Sortie : des `SiteResult` (une liste de `core.models.Job` par site et par canal)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlsplit

from core.models import Job

SITES = {"linkedin": "LinkedIn", "indeed": "Indeed"}

_REMOTE = re.compile(r"\bremote\b|t[ée]l[ée]travail|[àa] distance|home.?office|work from home", re.I)


@dataclass
class SiteResult:
    """Ce qu'un canal (alertes e-mail, connecteur) a rapporté d'un site."""
    site: str                          # clé de SITES
    jobs: list[Job] = field(default_factory=list)
    error: Optional[str] = None        # canal en échec (affiché dans « À vérifier »)
    note: Optional[str] = None         # information sans gravité (« aucune alerte reçue »)
    trust_location: bool = True        # zone déjà choisie sur le site : pas de second filtre de ville
    cost_usd: float = 0.0


def is_remote(location: str) -> Optional[bool]:
    return True if _REMOTE.search(location or "") else None


def site_of(url: str) -> Optional[str]:
    """Site d'emploi auquel appartient une adresse (None : page carrières ordinaire)."""
    try:
        host = (urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        return None
    if host == "lnkd.in" or ((host == "linkedin.com" or host.endswith(".linkedin.com"))
                             and not host.startswith("careers.")):
        return "linkedin"
    if re.search(r"(^|\.)indeed\.(com|fr|ca|co\.uk|de|es|it|nl|be|ch)$", host):
        return "indeed"
    return None
