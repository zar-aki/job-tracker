"""Liste des entreprises suivies (data/companies.json).

Identité d'une entreprise = son URL de page carrières normalisée. Le bot
quotidien et l'écoute Telegram peuvent tourner en même temps : toute écriture
passe par `mutate()` (verrou de fichier + relecture + écriture atomique)."""
from __future__ import annotations

import fcntl
import json
import os
import re
from contextlib import contextmanager
from datetime import date, timedelta
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

from core import DATA_DIR

JSON_PATH = os.path.join(DATA_DIR, "companies.json")
LOCK_PATH = os.path.join(DATA_DIR, ".companies.lock")
AUTO = "auto"            # `added_by` d'une entreprise ajoutée par le bot


def normalize_url(url: str) -> str:
    """Clé de déduplication : schéma/hôte en minuscules, sans fragment ni « / » final."""
    try:
        u = urlsplit(url.strip())
    except ValueError:
        raise ValueError(f"adresse mal formée : {url}") from None
    path = u.path.rstrip("/")
    return urlunsplit((u.scheme.lower() or "https", u.netloc.lower(), path, u.query, ""))


def default_name(url: str) -> str:
    """Nom provisoire à partir de l'URL (remplaçable par l'utilisateur)."""
    u = urlsplit(url)
    host = re.sub(r"^(www|careers?|jobs?|emplois?)\.", "", u.netloc.lower())
    ats_hosts = ("greenhouse.io", "lever.co", "ashbyhq.com", "workable.com",
                 "smartrecruiters.com", "myworkdayjobs.com")
    if any(host.endswith(h) for h in ats_hosts):
        # le nom de l'entreprise est dans le chemin ou le sous-domaine
        seg = next((p for p in u.path.split("/") if p and not re.fullmatch(r"[a-z]{2}(-\w{2})?", p)), "")
        label = host.split(".")[0] if host.endswith("myworkdayjobs.com") else seg
    else:
        label = host.split(".")[0]
    return label.replace("-", " ").replace("_", " ").title() or host


def new_company(url: str, name: str | None = None, added_by: str = "config") -> dict:
    url = normalize_url(url)
    return {
        "name": (name or default_name(url)).strip(),
        "url": url,
        "added_at": date.today().isoformat(),
        "added_by": added_by,
        "ats": None,              # {"type": "greenhouse", "params": {...}} une fois détecté
        "stats": {
            "last_checked_at": None,
            "last_status": None,   # ok | error | unsupported
            "last_error": None,
            "consecutive_errors": 0,
            "jobs_total": 0,
            "jobs_relevant": 0,
            "last_hit_at": None,   # dernière offre pertinente vue, même déjà envoyée
            "last_new_at": None,   # dernière NOUVELLE offre envoyée
            "last_free_at": None,  # dernière fois où elle se lisait sans IA
        },
    }


@contextmanager
def locked():
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(LOCK_PATH, "w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def _read() -> list[dict] | None:
    if not os.path.exists(JSON_PATH):
        return None
    with open(JSON_PATH) as f:
        return json.load(f)["companies"]


def _write(companies: list[dict]):
    tmp = JSON_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"version": 2, "companies": companies}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, JSON_PATH)


def seed_from_config(cfg: dict) -> list[dict]:
    return [
        new_company(c["url"], c.get("name"), added_by="config")
        for c in cfg.get("companies") or []
        if c.get("url")
    ]


def load_companies(cfg: dict | None = None) -> list[dict]:
    """Charge la base ; au tout premier run, la crée depuis `companies:` de config.yaml."""
    with locked():
        companies = _read()
        if companies is None:
            companies = seed_from_config(cfg or {})
            _write(companies)
        return companies


def mutate(fn: Callable[[list[dict]], object], cfg: dict | None = None):
    """Relit la base sous verrou, applique `fn(companies)` (qui modifie la liste
    en place) puis réécrit. Retourne la valeur de `fn`."""
    with locked():
        companies = _read()
        if companies is None:
            companies = seed_from_config(cfg or {})
        result = fn(companies)
        _write(companies)
        return result


def find(companies: list[dict], ref: str) -> dict | None:
    """Retrouve une entreprise par numéro (1-based, comme /list), URL ou nom."""
    ref = ref.strip()
    if ref.isdigit() and 1 <= int(ref) <= len(companies):
        return companies[int(ref) - 1]
    if re.match(r"https?://", ref):
        key = normalize_url(ref)
        return next((c for c in companies if c["url"] == key), None)
    return next((c for c in companies if c["name"].casefold() == ref.casefold()), None)


def add_company(companies: list[dict], url: str, name: str | None, added_by: str,
                ats: dict | None = None) -> tuple[dict, bool]:
    """Ajoute (ou retrouve) une entreprise. Retourne (entreprise, créée?)."""
    key = normalize_url(url)
    existing = next((c for c in companies if c["url"] == key), None)
    if existing:
        return existing, False
    c = new_company(url, name, added_by)
    c["ats"] = ats
    companies.append(c)
    return c, True


def add_company_obj(companies: list[dict], company: dict) -> tuple[dict, bool]:
    """Ajoute une fiche déjà construite (avec son état de vérification) si l'URL est nouvelle."""
    existing = next((c for c in companies if c["url"] == company["url"]), None)
    if existing:
        return existing, False
    companies.append(company)
    return company, True


def remove_company(companies: list[dict], ref: str) -> dict | None:
    c = find(companies, ref)
    if c:
        companies.remove(c)
    return c


def record_check(company: dict, status: str, error: str | None, jobs_total: int,
                 jobs_relevant: int, ats: dict | None, ai_locate: dict | None = None,
                 upgrade: dict | None = None, ai_read: str | None = None):
    """Met à jour la fiche après un contrôle. `ats=None` efface la détection
    (à refaire au prochain run)."""
    s = company["stats"]
    s["last_checked_at"] = date.today().isoformat()
    s["last_status"] = status
    s["last_error"] = error
    s["consecutive_errors"] = s["consecutive_errors"] + 1 if status == "error" else 0
    if status == "ok":
        s["jobs_total"] = jobs_total
        s["jobs_relevant"] = jobs_relevant
        if jobs_relevant:
            s["last_hit_at"] = date.today().isoformat()
    company["ats"] = ats
    if ats:
        s["last_free_at"] = date.today().isoformat()
    if ai_locate:
        company["ai_locate"] = ai_locate   # recherche IA de l'API : pas refaite avant l'échéance
    if upgrade:
        company["upgrade"] = upgrade       # recherche d'une meilleure source : idem
    if ai_read:
        company["ai_read"] = ai_read       # dernière lecture de la page par l'IA


def trial_over(company: dict, days: int) -> bool:
    """Entreprise ajoutée par le bot, sans accès gratuit et sans AUCUNE offre pertinente
    depuis `days` jours. Jamais concernées : celles de l'utilisateur, et celles qui se
    lisent gratuitement (les surveiller ne coûte rien) ou se lisaient encore ainsi depuis
    moins longtemps. Une panne ne prouve rien, sauf si elle se répète aussi longtemps ;
    une lecture reportée ne compte pas."""
    s = company["stats"]
    if company["added_by"] != AUTO or company["ats"] or (
            s["last_status"] == "error" and s["consecutive_errors"] < days):
        return False
    last_sign = max(filter(None, (s["last_hit_at"], s.get("last_free_at"), company["added_at"])))
    return date.fromisoformat(last_sign) <= date.today() - timedelta(days=days)
