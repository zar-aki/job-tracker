"""Configuration centralisée (config.yaml), découpée par module.

Toutes les valeurs par défaut sont ici (`DEFAULTS`) : config.yaml ne contient
que ce que l'on veut changer. Au chargement, le fichier est fusionné avec les
défauts et vérifié — une clé inconnue ou un type invalide arrête le programme
avec un message clair plutôt que d'être ignoré en silence. L'ancien format (une
section `settings` à plat) est encore accepté et converti, avec un avertissement.

Sections : `profile`, `location` (ce que tu cherches), `companies` (liste de
départ), puis une section par module : `discovery`, `collect`, `match`,
`pipeline`, `ai` (appel à claude -p, partagé par discovery et collect)."""
from __future__ import annotations

import copy
import logging
import os

import yaml

from core import ROOT

CONFIG_PATH = os.path.join(ROOT, "config.yaml")
# Config personnelle (profil, zone…), jamais versionnée : lue à la place de config.yaml
# si elle existe. config.yaml n'est qu'un exemple neutre.
LOCAL_CONFIG_PATH = os.path.join(ROOT, "config.local.yaml")

DEFAULTS: dict = {
    # experience_level et languages : seulement pour les pages lues par l'IA
    "profile": {"keywords": [], "exclude_keywords": [], "experience_level": "", "languages": []},
    # remote_ok : prendre les offres 100 % télétravail ouvertes à l'un des pays (jamais celles des autres)
    "location": {"countries": [], "cities": [], "remote_ok": False},
    "companies": [],
    # Module 1 — découverte : élargissement automatique (pipeline/widen.py) et /discover
    "discovery": {
        "auto": True,                  # ajoute seul de nouvelles entreprises ; les gratuites, toutes
        "tries_per_run": 20,           # employeurs connus par leur seul nom (LinkedIn, Indeed) essayés par run
        "max_added_per_run": 5,        # entreprises payantes (lues par l'IA) ajoutées au plus par run
        "trial_days": 30,              # payante, ajoutée par le bot, sans offre pendant ce délai : retirée
        "retry_days": 90,              # délai avant de réessayer une entreprise écartée
        "max_new": 5,                  # entreprises proposées par /discover
        "max_budget_usd": 0.30,        # budget IA d'une recherche web
        # Angles de recherche, un par jour en rotation (défaut : discovery/ai_search.py)
        "angles": [],
    },
    # Module 2 — récupération des offres
    "collect": {
        "learning_enabled": True,      # apprentissage par navigateur (node + playwright), gratuit
        # Recherche IA ponctuelle de l'API (adresse du tableau chez l'ATS), mémorisée :
        # une fois par entreprise, re-tentée après ai_locate_retry_days si rien trouvé
        "ai_locate_enabled": True,
        "ai_locate_budget_usd": 0.15,
        "ai_locate_retry_days": 30,    # rien trouvé : délai avant un nouvel essai payant
        "ai_locate_retries": 1,        # nombre de nouveaux essais, puis abandon (0 = aucun, null = sans fin)
        "ai_fallback_enabled": True,   # repli IA quand aucune API n'est reconnue (à chaque run)
        "ai_fallback_budget_usd": 0.25,
        "network": {
            "timeout_seconds": 40,
            "retries": 1,              # nouvel essai après une erreur réseau ou 5xx
            "retries_429": 2,          # essais supplémentaires sur « trop de requêtes »
            "max_retry_after_seconds": 20,   # Retry-After plus long : abandon pour ce run
            "min_interval_seconds": 0.3,     # pause entre deux requêtes vers un même site
            "slow_domains": {"myworkdayjobs.com": 2.0, "myworkdaysite.com": 2.0},
        },
        "learning": {
            "capture_timeout_seconds": 45,
        },
        # Sites d'emploi, facultatifs : l'un, l'autre, les deux ou aucun (défaut).
        "jobsites": {
            "linkedin": False,
            "indeed": False,
        },
        # Leurs alertes e-mail (collect/jobsites/email_alerts.py) ; demande MAIL_USER et
        # MAIL_APP_PASSWORD dans .env. Seuls les sites activés ci-dessus sont lus.
        "email_alerts": {
            "imap_host": "imap.gmail.com",
            "imap_port": 993,
            "folder": "INBOX",         # dossier ou libellé Gmail où arrivent les alertes
            "lookback_days": 7,        # messages relus à chaque run (le déjà-vu est écarté)
            "max_messages": 60,        # les plus récents d'abord
            "trust_location": True,    # zone déjà choisie dans l'alerte : pas de second filtre de ville
            # Expéditeurs lus : adresse exacte, ou domaine entier (sans « @ »)
            "senders": {
                "linkedin": ["jobalerts-noreply@linkedin.com", "jobs-listings@linkedin.com"],
                "indeed": ["alert@indeed.com", "jobalert.indeed.com"],
            },
        },
        # Recherche Indeed par son connecteur officiel pour Claude (collect/jobsites/
        # indeed_connector.py), en plus ou à la place des alertes ; sans effet si jobsites.indeed est false
        "indeed_connector": {
            "enabled": False,          # demande un compte Indeed connecté à `claude` (voir README)
            "country": "",             # code pays (FR, CA…) ; défaut : location.countries s'il est unique
            # Lieux cherchés ; défaut : location.cities + télétravail. Plusieurs pays :
            # [{where: "Paris", country: "FR"}, {where: "Toronto, ON", country: "CA"}]
            "locations": [],
            "max_searches": 8,         # mots-clés × lieux par run (au-delà : rotation quotidienne)
            "max_age_days": 14,        # offres plus anciennes ignorées (0 = pas de limite)
            "trust_location": True,
            "budget_usd": 0.10,        # plafond par run (coût constaté : moins d'un centime)
        },
        # Plafond d'offres récupérées par ATS, ex. {workday: 200} (défaut : celui du connecteur)
        "max_jobs": {},
    },
    # Module 3 — adéquation avec le profil
    "match": {
        # Pertinence minimale (0-1). Score = meilleur mot-clé, en fraction de ses mots
        # trouvés dans le TITRE ; à défaut 0.6 × cette fraction dans la description.
        "strictness": 0.6,
        "keep_unknown_location": True,
        # Second tri sur la description complète (match/screen.py). Vide = désactivé :
        # sinon l'offre doit citer un de ces termes dans son titre ou sa description.
        "domain_keywords": [],
        # Expressions qui écartent une offre si son titre OU sa description les cite
        # (conditions rédhibitoires : nationalité, habilitation…).
        "exclude_phrases": [],
        # Note de chaque offre par l'IA, par rapport à `profile` (texte libre ; vide :
        # composé depuis les réglages). Sous `min_score` (0-100), l'offre est écartée.
        "ai_review": {"enabled": False, "profile": "", "min_score": 60, "budget_usd": 0.50, "batch_size": 8},   # offre sans lieu : gardée (true) ou écartée
    },
    # Orchestration et notification
    "pipeline": {
        "max_workers": 2,              # sites consultés à la fois (petite machine ; jusqu'à 8 si 2 Go ou plus)
        # Offre retirée du site de l'entreprise depuis ce nombre de jours, puis publiée à
        # l'identique (titre, lieu) avec un autre lien : nouveau poste, envoyé.
        # Moins longtemps : même offre dont le lien a changé. null = jamais renvoyée.
        "repost_days": 7,
        "backup_dir": None,            # sauvegarde de chaque nuit ; défaut : data/sauvegardes
        # Budgets IA de chaque nuit, séparés : ce qui reste de l'un ne passe pas à l'autre.
        # Une fois atteint, les appels restants sont reportés au lendemain (protège aussi
        # d'un futur modèle plus cher). 0 = aucune dépense, null = pas de limite.
        "budget_collect_usd": 2.00,    # entreprises suivies : trouver leur accès gratuit, lire leurs offres
        "budget_discovery_usd": 2.00,  # nouvelles entreprises : les trouver, puis chercher leur accès
    },
    # Appel à l'IA (claude -p), partagé par discovery et collect
    "ai": {
        "claude_bin": None,            # chemin de la commande ; défaut : trouvée dans le PATH
        "timeout_seconds": 240,
        # Alias : le CLI claude les associe à la dernière version de chaque gamme
        # (`claude update` pour suivre) ; le modèle réel est affiché dans Telegram.
        # Un ID exact (ex. "claude-haiku-5-5") fige la version.
        "model": "haiku",
        "fallback_model": "sonnet",
        "effort": "medium",            # réflexion : low, medium, high (plus haut = plus de tokens)
    },
}

# Ancien format `settings:` à plat → nouvel emplacement.
LEGACY = {
    "max_workers": ("pipeline", "max_workers"),
    "claude_timeout_seconds": ("ai", "timeout_seconds"),
    "claude_model": ("ai", "model"),
    "claude_fallback_model": ("ai", "fallback_model"),
    "claude_effort": ("ai", "effort"),
    "max_budget_usd_run": ("pipeline", "max_budget_usd_run"),
    "match_strictness": ("match", "strictness"),
    "keep_unknown_location": ("match", "keep_unknown_location"),
    "learning_enabled": ("collect", "learning_enabled"),
    "ai_fallback_enabled": ("collect", "ai_fallback_enabled"),
    "max_budget_usd_ai_fallback": ("collect", "ai_fallback_budget_usd"),
    "discovery_max_new": ("discovery", "max_new"),
    "max_budget_usd_discovery": ("discovery", "max_budget_usd"),
}

# Anciens plafonds d'envoi : toutes les nouvelles offres retenues partent chaque nuit.
# Acceptés sans effet, pour ne pas bloquer une configuration existante.
REMOVED = ("max_results_per_source", "max_results_per_jobsite", "max_results_per_run")

# Sections au contenu libre (pas de vérification clé par clé).
_FREE = {"companies", "collect.max_jobs", "collect.network.slow_domains", "discovery.angles",
         "collect.email_alerts.senders", "collect.indeed_connector.locations"}

# Réglages où `null` a un sens (« pas de limite », « jamais », « choix automatique »).
# Partout ailleurs, une valeur laissée vide vaut la valeur par défaut.
_NULLABLE = {"collect.ai_locate_retries", "pipeline.repost_days", "pipeline.budget_collect_usd",
             "pipeline.budget_discovery_usd", "pipeline.backup_dir", "ai.claude_bin", "ai.fallback_model", "ai.effort"}
_RANGES = {"match.strictness": (0, 1), "match.ai_review.min_score": (0, 100),
           "match.ai_review.batch_size": (1, 20), "pipeline.max_workers": (1, 32)}


class ConfigError(ValueError):
    pass


def load_config(path: str | None = None) -> dict:
    if path is None:
        path = LOCAL_CONFIG_PATH if os.path.exists(LOCAL_CONFIG_PATH) else CONFIG_PATH
    with open(path) as f:
        return build(yaml.safe_load(f) or {})


def build(raw: dict) -> dict:
    """Fichier brut → configuration complète et vérifiée."""
    raw = copy.deepcopy(raw or {})
    legacy = raw.pop("settings", None)
    for section in (legacy, raw.get("pipeline")):
        for key in REMOVED:
            if isinstance(section, dict) and section.pop(key, None) is not None:
                logging.warning(f"config.yaml : `{key}` n'a plus d'effet (toutes les offres retenues sont envoyées)")
    if legacy:
        logging.warning("config.yaml : la section `settings` est obsolète, voir README (Configuration)")
        for key, value in legacy.items():
            if key not in LEGACY:
                raise ConfigError(f"config.yaml : réglage inconnu `settings.{key}`")
            section, name = LEGACY[key]
            raw.setdefault(section, {}).setdefault(name, value)
    pipeline = raw.get("pipeline")
    if isinstance(pipeline, dict) and "max_budget_usd_run" in pipeline:      # ancien budget unique
        total = pipeline.pop("max_budget_usd_run") or None                   # 0 voulait dire « sans limite »
        half = total / 2 if isinstance(total, (int, float)) else total
        logging.warning("config.yaml : `pipeline.max_budget_usd_run` est remplacé par `budget_collect_usd` et "
                        "`budget_discovery_usd` (réparti à parts égales en attendant)")
        pipeline.setdefault("budget_collect_usd", half)
        pipeline.setdefault("budget_discovery_usd", half)
    return _merge(DEFAULTS, raw, "")


def _merge(default, value, path: str):
    if path.strip(".") in _FREE:
        if value is None:
            return copy.deepcopy(default)
        if not isinstance(value, type(default)):
            raise ConfigError(f"config.yaml : `{path.strip('.')}` doit être un(e) {type(default).__name__}")
        return copy.deepcopy(value) if not isinstance(default, dict) else {**default, **value}
    if isinstance(default, dict):
        if value is None:
            value = {}
        if not isinstance(value, dict):
            raise ConfigError(f"config.yaml : `{path.strip('.')}` doit être une section")
        unknown = set(value) - set(default)
        if unknown:
            raise ConfigError(f"config.yaml : réglage inconnu `{path}{sorted(unknown)[0]}`"
                              f" (attendus : {', '.join(default)})".replace("``", "`"))
        return {k: _merge(d, value.get(k, d), f"{path}{k}.") for k, d in default.items()}
    name = path.strip(".")
    if value is None:
        return None if name in _NULLABLE else copy.deepcopy(default)
    if default is None:
        return value
    if isinstance(default, bool) or isinstance(value, bool):
        ok = isinstance(value, bool) and isinstance(default, bool)
    elif isinstance(default, (int, float)):
        ok = isinstance(value, (int, float))
    else:
        ok = isinstance(value, type(default))
    if not ok:
        raise ConfigError(f"config.yaml : `{name}` = {value!r} : "
                          f"{type(default).__name__} attendu")
    low, high = _RANGES.get(name, (value, value))
    if not isinstance(value, (list, str)) and not low <= value <= high:
        raise ConfigError(f"config.yaml : `{name}` = {value!r} : entre {low} et {high} attendu")
    if isinstance(value, list):              # mots-clés, villes… : « - 2025 » ou « - » n'est pas un texte
        return [str(v) for v in value if v is not None]
    return value
