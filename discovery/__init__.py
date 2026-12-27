"""Module 1 — découverte de nouvelles entreprises.

Entrée : le profil et la zone (`config.yaml`), les entreprises déjà suivies.
Sortie : des suggestions `{"name", "careers_url"}`. Rien n'est ajouté
automatiquement : l'orchestrateur vérifie chaque page (API reconnue ?) et
l'utilisateur choisit dans Telegram (`/discover`, puis `/add`).

Aujourd'hui une seule source, une recherche web par IA (`ai_search`) ;
d'autres sources (annuaires, listes sectorielles…) pourront s'ajouter ici."""
from discovery.ai_search import discover_companies  # noqa: F401
