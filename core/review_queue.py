"""Offres qui attendent la note de l'IA (data/pending_reviews.json) : budget de la nuit
épuisé ou IA indisponible. Ni envoyées ni marquées comme envoyées ; reprises en premier
au passage suivant, même si elles ont quitté le site entre-temps."""
from __future__ import annotations

import json
import os
from datetime import date

from core import company_store as store
from core.models import Job

FIELDS = ("title", "url", "company", "location", "posted", "source", "remote")


def path() -> str:
    return os.path.join(store.DATA_DIR, "pending_reviews.json")


def load() -> list[Job]:
    try:
        with open(path()) as f:
            rows = json.load(f)["pending"]
    except (OSError, ValueError, KeyError):
        return []
    return [Job(**{k: r.get(k) for k in FIELDS}, extra={"since": r.get("since"), "attempts": r.get("attempts", 0)})
            for r in rows]


def save(jobs: list[Job]):
    if not jobs and not os.path.exists(path()):
        return
    rows = [{**{k: getattr(j, k) for k in FIELDS}, "since": j.extra.get("since") or date.today().isoformat(),
             "attempts": j.extra.get("attempts", 0)} for j in jobs]
    os.makedirs(store.DATA_DIR, exist_ok=True)
    with open(path() + ".tmp", "w") as f:
        json.dump({"version": 1, "pending": rows}, f, ensure_ascii=False, indent=1)
    os.replace(path() + ".tmp", path())
