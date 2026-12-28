"""Module 1 — découverte de nouvelles entreprises.

Entrée : le profil et la zone (`config.yaml`), les entreprises déjà connues.
Sortie : des suggestions, sans rien ajouter — c'est l'orchestrateur qui vérifie
chaque page et décide (`pipeline/widen.py`), ou l'utilisateur dans Telegram (`/discover`).

Deux sources : un catalogue gratuit (`catalog`) et une recherche web par IA (`ai_search`)."""
from discovery.ai_search import discover_companies  # noqa: F401
from discovery.catalog import catalog  # noqa: F401
