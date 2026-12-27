"""Socle commun : modèles, configuration, stockage, appel à l'IA.

Ne dépend d'aucun autre module du projet ; tous les autres en dépendent."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
