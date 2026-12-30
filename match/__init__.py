"""Module 3 — adéquation des offres avec le profil.

Entrée : des `core.models.Job` et la config (`profile`, `location`, réglages).
Sortie : les offres retenues, avec un score. Aujourd'hui des règles
déterministes (`matcher.py` : mots-clés, exclusions, lieu) ; une notation fine
par IA pourra s'ajouter ici sans toucher à la récupération."""
from match.matcher import convincing, filter_jobs, in_zone, keyword_score, location_ok, title_matches  # noqa: F401

from match import screen  # noqa: E402,F401
