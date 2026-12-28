"""Modèles partagés entre les modules.

* `Job` : une offre, telle que la produit la récupération (`collect`) et que
  la consomment l'adéquation (`match`) et la notification (`telegram_bot`).
* Une entreprise suivie est un dict géré par `core.company_store`
  (`name`, `url`, `ats`, `stats`…) ; le profil recherché est la section
  `profile` / `location` de `config.yaml`."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Job:
    title: str
    url: str
    company: str = ""
    location: str = ""
    posted: Optional[str] = None       # date ISO (AAAA-MM-JJ…) si connue
    description: str = ""              # texte brut (tronqué), peut être vide
    remote: Optional[bool] = None
    score: float = 1.0
    source: str = ""                   # nom de l'entreprise suivie
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        """Champ absent chez un ATS (`"location": null`) : texte vide, jamais None."""
        for name in ("title", "url", "company", "location", "description"):
            value = getattr(self, name)
            if not isinstance(value, str):
                setattr(self, name, "" if value is None else str(value))
