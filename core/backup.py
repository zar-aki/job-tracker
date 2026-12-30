"""Sauvegarde quotidienne de data/ : offres déjà envoyées, entreprises suivies ou écartées.

Sans ces fichiers, toutes les offres repartiraient et la liste d'entreprises serait à
refaire. Après chaque nuit, ils sont copiés dans un dossier à la date du jour (les KEEP
derniers sont gardés). Au démarrage, un fichier disparu ou illisible est remis en place
depuis la copie la plus récente encore lisible."""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import shutil
from datetime import date

from core import company_store as store
from core import leads_store, review_queue, seen_jobs

KEEP = 7
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _files() -> dict[str, tuple[str, str]]:
    """Nom de la copie → (fichier d'origine, ce qu'il contient)."""
    return {"jobs_seen.csv": (seen_jobs.CSV_PATH, "offres déjà envoyées"),
            "companies.json": (store.JSON_PATH, "entreprises suivies"),
            "leads.json": (leads_store._path(), "entreprises écartées"),
            "pending_reviews.json": (review_queue.path(), "offres en attente de note")}


def _readable(path: str) -> bool:
    """Existe et n'est ni vide ni abîmé (coupure de courant, disque plein)."""
    try:
        if path.endswith(".csv"):
            with open(path, newline="") as f:
                return {"url", "title"} <= set(csv.DictReader(f).fieldnames or ())
        with open(path) as f:
            data = json.load(f)
        return any(isinstance(data.get(key), list) for key in ("companies", "leads", "pending"))
    except (OSError, ValueError, csv.Error, AttributeError):
        return False


def _copy(source: str, target: str):
    shutil.copyfile(source, target + ".tmp")
    os.replace(target + ".tmp", target)


def _folder(custom: str | None) -> str:
    return os.path.expanduser(custom) if custom else os.path.join(store.DATA_DIR, "sauvegardes")


def _days(folder: str) -> list[str]:
    """Sauvegardes présentes, la plus récente d'abord."""
    return sorted((d for d in os.listdir(folder) if _DAY.fullmatch(d)), reverse=True) if os.path.isdir(folder) else []


def restore(custom: str | None = None) -> list[str]:
    """Remet en place les fichiers disparus ou illisibles. Retourne ce qui a été fait. Le
    fichier abîmé est gardé à côté (`.abime`)."""
    folder, done = _folder(custom), []
    with store.locked():
        for name, (path, label) in _files().items():
            if _readable(path):
                continue
            day = next((d for d in _days(folder) if _readable(os.path.join(folder, d, name))), None)
            if not day:
                continue                         # premier lancement : rien à remettre
            if os.path.exists(path):
                os.replace(path, path + ".abime")
            _copy(os.path.join(folder, day, name), path)
            done.append(f"{label} (sauvegarde du {date.fromisoformat(day):%d/%m/%Y})")
            logging.warning(f"{path} manquant ou illisible : remis en place depuis la sauvegarde du {day}")
    return done


def problem(custom: str | None) -> str | None:
    """Un dossier choisi par l'utilisateur n'est pas créé : absent, c'est sans doute un
    disque débranché, et la copie irait sur le disque qu'elle doit protéger."""
    if custom and not (os.path.isdir(_folder(custom)) and os.access(_folder(custom), os.W_OK)):
        return f"Sauvegarde impossible (dossier {custom} introuvable ou protégé)"
    return None


def save(custom: str | None = None):
    """Copie du jour. Un échec est signalé, sans faire échouer la nuit déjà envoyée."""
    folder = _folder(custom)
    try:
        if problem(custom):
            raise OSError(problem(custom))
        day = os.path.join(folder, date.today().isoformat())
        os.makedirs(day, exist_ok=True)
        with store.locked():
            for name, (path, _) in _files().items():
                if _readable(path):
                    _copy(path, os.path.join(day, name))
        for old in _days(folder)[KEEP:]:
            for name in _files():                # nos copies seulement : rien d'autre n'est effacé
                if os.path.exists(os.path.join(folder, old, name)):
                    os.remove(os.path.join(folder, old, name))
            if not os.listdir(os.path.join(folder, old)):
                os.rmdir(os.path.join(folder, old))
    except OSError as e:
        logging.warning(f"Sauvegarde de data/ : {e}")
