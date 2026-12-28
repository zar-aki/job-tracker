"""Suggestions d'employeurs par recherche web (`claude -p`, WebSearch).

Seule source de découverte payante : un appel par demande (`/discover`) ou par run
(élargissement automatique, s'il reste du budget), plafonné par
`discovery.max_budget_usd` (config.yaml)."""
from __future__ import annotations

import logging
from datetime import date

from collect.ats.base import absolute
from collect.ats.identity import same_name
from core.claude_query import ask

# Un angle de recherche par jour, en rotation : avec un prompt identique à chaque
# demande, WebSearch renvoie les mêmes annuaires et la découverte s'épuise vite.
# Remplaçable par `discovery.angles` dans config.yaml.
DEFAULT_ANGLES = [
    "les exploitants, industriels et grands donneurs d'ordre du secteur",
    "les bureaux d'études, sociétés d'ingénierie et de conseil technique",
    "les fournisseurs, fabricants d'équipements et sous-traitants spécialisés",
    "les organismes publics, régulateurs, laboratoires, universités et centres de recherche",
    "les startups, nouveaux entrants et entreprises liées à des projets récemment annoncés ou financés",
    "les membres d'associations professionnelles et les exposants de conférences du secteur",
    "les secteurs voisins qui recrutent les mêmes compétences",
]


def pick_angle(angles: list[str] | None, today: date | None = None) -> str:
    angles = angles or DEFAULT_ANGLES
    return angles[(today or date.today()).toordinal() % len(angles)]


def build_prompt(profile: dict, location: dict, known_names: set[str], max_new: int, angle: str) -> str:
    region = ", ".join(location.get("countries") or [])
    if location.get("cities"):
        region += f" (villes : {', '.join(location['cities'])})"
    known = ", ".join(sorted(known_names)) or "aucune"
    return (
        f"Je cherche de NOUVEAUX employeurs susceptibles de publier des offres "
        f"correspondant à ce profil : mots-clés {', '.join(profile.get('keywords') or [])} ; "
        f"zone géographique {region}.\n"
        f"Entreprises déjà suivies, à NE PAS proposer (ni sous une variante de nom, un sigle "
        f"ou une filiale partageant la même page carrières) : {known}.\n"
        f"Angle de recherche du jour : {angle}. Si cet angle ne donne plus rien de nouveau, élargis.\n"
        f"Utilise quelques requêtes WebSearch larges (listes ou annuaires d'employeurs) pour "
        f"identifier jusqu'à {max_new} nouvelles entreprises. Privilégie peu de recherches larges "
        f"plutôt qu'une par entreprise.\n"
        f"Critères : employeur direct (pas d'agence de placement ni de cabinet de recrutement), "
        f"présence réelle dans la zone, activité justifiant des postes correspondant au profil. "
        f"Mieux vaut moins de résultats que des résultats douteux. Classe-les de la plus "
        f"pertinente à la moins pertinente.\n"
        f"Réponds avec UNIQUEMENT un tableau JSON brut (pas de ```, pas de phrase autour), "
        f'une liste d\'objets {{"name": ..., "careers_url": ..., "reason": ...}} — careers_url '
        f"étant l'URL de la page carrières si tu l'as trouvée (ne la devine JAMAIS), sinon null ; "
        f"reason étant la justification en 10 mots maximum, en français. Si rien de pertinent, réponds []."
    )


def discover_companies(cfg: dict, known_names: set[str],
                       max_new: int | None = None) -> tuple[list[dict], float, str | None]:
    """Retourne (suggestions {name, careers_url, reason}, coût USD, erreur|None)."""
    d = cfg["discovery"]
    max_new = max_new or d["max_new"]
    angle = pick_angle(d.get("angles"))
    logging.info(f"Découverte : angle « {angle} »")
    res = ask(build_prompt(cfg["profile"], cfg["location"], known_names, max_new, angle), cfg["ai"],
              d["max_budget_usd"], label="Découverte")
    found = []
    for item in res.jobs:
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            continue
        name = str(item["name"]).strip()
        # doublons écartés AVANT la limite : ils ne prennent pas la place d'une nouveauté
        dup = next((k for k in known_names | {f["name"] for f in found} if same_name(name, k)), None)
        if dup:
            logging.info(f"Découverte : {name!r} ignorée, déjà connue sous {dup!r}")
            continue
        url, reason = item.get("careers_url"), item.get("reason")
        found.append({"name": name, "careers_url": url if isinstance(url, str) and absolute("", url).startswith("http") else None,
                      "reason": str(reason).strip()[:120] if reason else None})
    error = ("délai dépassé (IA)" if res.timed_out else "erreur claude -p") if res.error and not found else None
    return found[:max_new], res.cost_usd, error
