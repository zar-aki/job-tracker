"""Entreprises déjà envisagées par l'élargissement automatique (data/leads.json).

Évite de réessayer chaque nuit les mêmes, de payer deux fois la même recherche
et de reproposer une entreprise que tu as retirée. Les entreprises SUIVIES sont
dans companies.json (core/company_store.py), pas ici."""
from __future__ import annotations

import json
import os
from datetime import date, timedelta

from core import company_store as store

REFUSED = "refused"      # retirée par l'utilisateur : jamais reproposée
NOTHING = "nothing"      # lisible gratuitement, mais aucune offre pour le profil
NO_API = "no_api"        # aucun accès direct trouvé, et page illisible par l'IA
EXPIRED = "expired"      # essai terminé sans aucune offre
ERROR = "error"          # panne passagère
TO_READ = "to_read"      # aucun accès direct trouvé, page pas encore lue par l'IA
PENDING = "pending"      # à reprendre au prochain run (budget ou quota atteint)

ERROR_RETRY_DAYS = 7


def _path() -> str:
    return os.path.join(store.DATA_DIR, "leads.json")


def load() -> list[dict]:
    """[{name, url, status, date}]"""
    try:
        with open(_path()) as f:
            return json.load(f)["leads"]
    except (OSError, ValueError, KeyError):
        return []


def remember(name: str, url: str | None, status: str):
    """Note le dernier résultat pour cette entreprise (remplace le précédent)."""
    with store.locked():
        kept = [l for l in load() if l["name"].casefold() != name.casefold()]
        kept.append({"name": name, "url": url, "status": status, "date": date.today().isoformat()})
        with open(_path() + ".tmp", "w") as f:
            json.dump({"version": 1, "leads": kept}, f, ensure_ascii=False, indent=1)
        os.replace(_path() + ".tmp", _path())


def closed(leads: list[dict], retry_days: int, today: date | None = None) -> list[dict]:
    """Celles à laisser de côté pour l'instant."""
    today = today or date.today()

    def waiting(lead: dict) -> bool:
        days = ERROR_RETRY_DAYS if lead["status"] == ERROR else retry_days
        return date.fromisoformat(lead["date"]) > today - timedelta(days=days)
    return [l for l in leads if l["status"] == REFUSED or (l["status"] != PENDING and waiting(l))]
