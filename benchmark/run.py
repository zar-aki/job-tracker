#!/usr/bin/env python3
"""Banc d'essai : lance la détection d'API + la récupération d'offres sur les
pages carrières de `benchmark/sites.csv` et compare à `benchmark/baseline.json`.

    python3 -m benchmark.run                  # tout, compare à la référence
    python3 -m benchmark.run --only FR        # un pays (US, CA, FR)
    python3 -m benchmark.run --match kinec    # sites dont le nom contient…
    python3 -m benchmark.run --save-baseline  # la passe courante devient la référence
    python3 -m benchmark.run --locate         # + recherche IA ponctuelle de l'API (PAYANT)

Résultat d'un site (`outcome`) :
    api          API reconnue et au moins une offre récupérée        ← succès
    api_empty    API reconnue mais 0 offre (suspect)
    api_error    API reconnue mais la récupération échoue
    unsupported  page lue, aucune API reconnue (→ repli IA en production)
    blocked      le site refuse les clients automatisés (401/403/418/429)
    unreachable  page introuvable / réseau (URL à corriger)

Pour les pages `unsupported`, `hints` liste les ATS connus mais non gérés dont
la signature apparaît dans le HTML : c'est la file d'attente des connecteurs à écrire.
Le réseau varie d'un jour à l'autre : un site isolé qui bascule n'est pas un
verdict, une tendance sur l'ensemble si."""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import collect  # noqa: E402
from collect import ats  # noqa: E402
from collect.ats import FetchError, Http  # noqa: E402
from core.config import build  # noqa: E402

# Réglages propres au banc (mêmes mécanismes que config.yaml, section `collect`) :
# une page par tenant suffit pour valider le connecteur ; Workday (Cloudflare)
# lance un défi anti-robot à toute l'IP au-delà d'un certain volume : on reste léger.
BENCH_COLLECT = {
    "network": {"slow_domains": {"myworkdayjobs.com": 3.0, "myworkdaysite.com": 3.0}},
    "max_jobs": {"workday": 20},
}
collect.configure(build({"collect": BENCH_COLLECT})["collect"])

HERE = os.path.dirname(os.path.abspath(__file__))
SITES = os.path.join(HERE, "sites.csv")
BASELINE = os.path.join(HERE, "baseline.json")
LATEST = os.path.join(HERE, "latest.json")       # non versionné
REPORT = os.path.join(HERE, "REPORT.md")

GOOD = ("api",)
ORDER = ["api", "api_empty", "api_error", "unsupported", "blocked", "unreachable"]

# Signatures d'ATS connus (gérés ou non) : sert à dire QUEL connecteur manque.
HINTS = {
    "workday": r"myworkdayjobs\.com|myworkdaysite\.com|workday\.com/",
    "successfactors": r"successfactors\.(com|eu)|jobs2web\.com|sapsf\.(com|eu)",
    "icims": r"icims\.com",
    "taleo": r"taleo\.net",
    "oracle-cloud": r"oraclecloud\.com/hcmUI|fa\.[\w.-]*oraclecloud\.com",
    "phenom": r"phenompeople\.com|cdn\.phenom|phenom-",
    "eightfold": r"eightfold\.ai",
    "avature": r"avature\.net|avature\.com",
    "jobvite": r"jobvite\.com",
    "talentsoft-cegid": r"talent-soft\.com|talentsoft\.com|cegidtalent",
    "welcometothejungle": r"welcometothejungle\.com|welcomekit\.co",
    "ukg-ultipro": r"ultipro\.com|ukg\.com",
    "adp": r"workforcenow\.adp\.com|recruiting\.adp\.com",
    "dayforce": r"dayforcehcm\.com",
    "paylocity": r"recruiting\.paylocity\.com",
    "rippling": r"ats\.rippling\.com",
    "jazzhr": r"applytojob\.com",
    "breezy": r"breezy\.hr",
    "pinpoint": r"pinpointhq\.com",
    "radancy": r"tbcdn\.talentbrew\.com|radancy",
    "beamery": r"beamery\.com",
    "flatchr": r"flatchr\.io",
    "jobteaser": r"jobteaser\.com",
    "greenhouse": r"greenhouse\.io",
    "lever": r"lever\.co",
    "ashby": r"ashbyhq\.com",
    "smartrecruiters": r"smartrecruiters\.com",
    "workable": r"workable\.com",
    "teamtailor": r"teamtailor",
    "recruitee": r"recruitee\.com",
    "personio": r"personio\.(de|com)",
    "bamboohr": r"bamboohr\.com",
}
HINT_RE = {k: re.compile(v, re.I) for k, v in HINTS.items()}


class CachingHttp(Http):
    """Mémorise les pages HTML : la détection et la recherche d'indices
    ne téléchargent chaque page qu'une fois."""

    def __init__(self):
        super().__init__()
        self.pages: dict[str, tuple[str, str]] = {}

    def get_text(self, url, **kw):
        if kw:
            return super().get_text(url, **kw)
        if url not in self.pages:
            self.pages[url] = super().get_text(url)
        return self.pages[url]


def check(site: dict) -> dict:
    http = CachingHttp()
    t0 = time.time()
    r = {"name": site["name"], "country": site["country"], "size": site["size"],
         "url": site["url"], "outcome": None, "ats": None, "jobs": 0, "error": None, "hints": []}
    try:
        board = ats.detect(site["url"], http, site["name"])
    except FetchError as e:
        r["outcome"] = "blocked" if e.status in (401, 403, 418, 429) else "unreachable"
        r["error"] = str(e)
        board = None
    else:
        if board is None:
            r["outcome"] = "unsupported"
            _, text = http.pages.get(site["url"], ("", ""))
            r["hints"] = sorted(k for k, rx in HINT_RE.items() if rx.search(text))
            r["page_bytes"] = len(text)
        else:
            r["ats"] = board.ats
            try:
                jobs = ats.fetch_jobs(board, http)
                r["jobs"] = len(jobs)
                r["outcome"] = "api" if jobs else "api_empty"
                if jobs:
                    r["with_location"] = round(sum(bool(j.location) for j in jobs) / len(jobs), 2)
                    r["sample"] = jobs[0].title[:80]
            except FetchError as e:
                r["outcome"], r["error"] = "api_error", str(e)
                alt = ats.alternative(site["url"], site["name"], board, http) if e.status in (403, 429) else None
                if alt:      # comme le bot : autre source publique
                    try:
                        jobs = ats.fetch_jobs(alt, http)
                    except FetchError:
                        jobs = []
                    if jobs:
                        r.update(outcome="api", ats=alt.ats, jobs=len(jobs), error=None,
                                 with_location=round(sum(bool(j.location) for j in jobs) / len(jobs), 2),
                                 sample=jobs[0].title[:80])
    r["seconds"] = round(time.time() - t0, 1)
    return r


def _upgradable(r: dict) -> bool:
    """Comme le bot : source absente (page lue sans rien de reconnu) ou médiocre."""
    from collect import quality
    if r["outcome"] in ("unsupported", "api_empty"):
        return r["outcome"] == "unsupported" or quality.tier(r["ats"]) != "A"
    return r["outcome"] == "api" and not quality.satisfactory_counts(r["ats"], r["jobs"], r.get("with_location", 0))


def _keep_better(r: dict, new: dict) -> dict:
    from collect import quality
    if quality.better_counts(new["ats"], new["jobs"], new.get("with_location", 0),
                             r["ats"] if r["outcome"] == "api" else None, r["jobs"] if r["outcome"] == "api" else 0,
                             r.get("with_location", 0)):
        return dict(new, replaced=f"{r['ats']} ({r['jobs']})" if r["outcome"] == "api" else None)
    return r


def learn_check(r: dict) -> dict:
    """Comme le bot : apprentissage par navigateur pour une source absente ou
    médiocre ; gardé seulement s'il fait mieux. Aucun appel IA."""
    from collect.ats import Board, learned
    http, t0 = CachingHttp(), time.time()
    recipe = learned.learn(r["url"], http, [])
    if not recipe:
        return r
    board = Board.from_dict(recipe["known"]) if "known" in recipe else Board("learned", recipe)
    try:
        jobs = ats.fetch_jobs(board, http)
    except FetchError:
        return r
    if not jobs:
        return r
    out = dict(r, outcome="api", ats=board.ats, jobs=len(jobs), error=None, via="navigateur",
               with_location=round(sum(bool(j.location) for j in jobs) / len(jobs), 2),
               sample=jobs[0].title[:80])
    out["seconds"] = round(r.get("seconds", 0) + time.time() - t0, 1)
    return _keep_better(r, out)


def locate_check(r: dict) -> dict:
    """Comme le bot, à l'ajout d'une entreprise non reconnue : l'IA cherche UNE fois
    l'adresse du tableau chez l'ATS, vérifiée par nos connecteurs. Résultat rangé à
    part (`ai_locate`) : le taux « sans IA » et la référence n'en dépendent pas."""
    from collect import ai_locate
    from core.config import load_config
    t0 = time.time()
    from collect import quality
    loc = ai_locate.locate(r["name"], r["url"], load_config(), CachingHttp())
    gain = bool(loc.board) and quality.better(loc.board.ats, loc.jobs, None, []) and quality.better_counts(
        loc.board.ats, len(loc.jobs), quality.located(loc.jobs),
        r["ats"] if r["outcome"] == "api" else None, r["jobs"] if r["outcome"] == "api" else 0, r.get("with_location", 0))
    return dict(r, ai_locate={"ats": loc.board.ats if loc.board else None, "jobs": len(loc.jobs), "better": gain,
                              "cost": round(loc.cost, 4), "urls": loc.urls, "error": loc.error,
                              "seconds": round(time.time() - t0, 1)})


def load_sites(only=None, match=None, path=None) -> list[dict]:
    with open(path or SITES, newline="") as f:
        sites = list(csv.DictReader(f))
    if only:
        sites = [s for s in sites if s["country"] == only.upper()]
    if match:
        sites = [s for s in sites if match.casefold() in s["name"].casefold()]
    return sites


def summarize(results: list[dict]) -> list[str]:
    n = len(results)
    out = Counter(r["outcome"] for r in results)
    lines = [f"## Résultat — {n} sites, {date.today().isoformat()}", "",
             "| Résultat | Sites | Part |", "|---|---:|---:|"]
    lines += [f"| {o} | {out[o]} | {out[o] / n:.0%} |" for o in ORDER if out[o]]
    reachable = n - out["unreachable"]
    if reachable:
        detected = out["api"] + out["api_empty"] + out["api_error"]
        lines += ["", f"**Taux de succès : {out['api']}/{reachable} = {out['api'] / reachable:.0%}** "
                      f"des sites joignables (offres récupérées par API, sans IA).",
                  f"**Taux de détection : {detected}/{reachable} = {detected / reachable:.0%}** "
                  f"(API identifiée, même si la récupération a échoué ce jour-là — "
                  f"moins sensible aux limites de débit du réseau)."]

    lines += ["", "### Par pays et taille", "", "| | Sites | api | Taux |", "|---|---:|---:|---:|"]
    for key in ("country", "size"):
        for v in sorted({r[key] for r in results}):
            grp = [r for r in results if r[key] == v]
            ok = sum(r["outcome"] == "api" for r in grp)
            lines.append(f"| {v} | {len(grp)} | {ok} | {ok / len(grp):.0%} |")

    from collect import quality
    ok = [r for r in results if r["outcome"] == "api"]
    if ok:
        tiers = Counter(quality.tier(r["ats"]) for r in ok)
        good = sum(quality.satisfactory_counts(r["ats"], r["jobs"], r.get("with_location", 0)) for r in ok)
        loc = sum(r.get("with_location", 0) for r in ok) / len(ok)
        lines += ["", "### Qualité des sources (sites réussis)", "",
                  "| Palier | Sites |", "|---|---:|",
                  f"| A — API officielle d'un ATS | {tiers['A']} |",
                  f"| B — JSON du site (appris, embarqué, JSON-LD) | {tiers['B']} |",
                  f"| C — reconstruit (sitemap, liste HTML) | {tiers['C']} |",
                  "", f"**Sources satisfaisantes : {good}/{len(ok)}** (A, ou B avec le lieu d'au moins "
                      f"la moitié des offres) ; lieu renseigné en moyenne sur {loc:.0%} des offres."]

    by_ats = Counter(r["ats"] for r in results if r["outcome"] == "api")
    lines += ["", "### API reconnues", "", "| ATS | Sites | Offres |", "|---|---:|---:|"]
    for a, c in by_ats.most_common():
        lines.append(f"| {a} | {c} | {sum(r['jobs'] for r in results if r['ats'] == a and r['outcome'] == 'api')} |")

    hints = Counter(h for r in results if r["outcome"] == "unsupported" for h in r["hints"])
    no_hint = sum(1 for r in results if r["outcome"] == "unsupported" and not r["hints"])
    lines += ["", "### Connecteurs manquants (indices dans les pages non reconnues)", "",
              "| ATS repéré | Pages |", "|---|---:|"]
    lines += [f"| {h} | {c} |" for h, c in hints.most_common()]
    lines.append(f"| *(aucun indice : site maison ou rendu JavaScript)* | {no_hint} |")
    return lines


def details(results: list[dict]) -> list[str]:
    lines = ["", "### Détail par site", "", "| Site | Pays | Taille | Résultat | ATS | Offres | Note |",
             "|---|---|---|---|---|---:|---|"]
    for r in sorted(results, key=lambda r: (ORDER.index(r["outcome"]), r["country"], r["name"])):
        note = r["error"] or ", ".join(r["hints"]) or ""
        lines.append(f"| {r['name']} | {r['country']} | {r['size']} | {r['outcome']} | "
                     f"{r['ats'] or ''} | {r['jobs'] or ''} | {note} |")
    return lines


def compare(results: list[dict], baseline: list[dict]) -> list[str]:
    old = {r["url"]: r for r in baseline}
    better, worse, changed = [], [], []
    for r in results:
        o = old.get(r["url"])
        if not o or o["outcome"] == r["outcome"]:
            if o and r["outcome"] == "api" and o["jobs"] and r["jobs"] < 0.5 * o["jobs"]:
                worse.append(f"{r['name']} : {o['jobs']} → {r['jobs']} offres")
            continue
        line = f"{r['name']} : {o['outcome']} → {r['outcome']}" + (f" ({r['ats']})" if r["ats"] else "")
        if r["outcome"] in GOOD:
            better.append(line)
        elif o["outcome"] in GOOD:
            worse.append(line)
        else:
            changed.append(line)
    urls = {r["url"] for r in results}
    det = ("api", "api_empty", "api_error")
    b_ok = sum(o["outcome"] == "api" for o in baseline if o["url"] in urls)
    n_ok = sum(r["outcome"] == "api" for r in results)
    b_det = sum(o["outcome"] in det for o in baseline if o["url"] in urls)
    n_det = sum(r["outcome"] in det for r in results)
    lines = ["", f"## Comparaison à la référence : {b_ok} → {n_ok} sites en `api` ({n_ok - b_ok:+d}), "
                 f"{b_det} → {n_det} API identifiées ({n_det - b_det:+d})"]
    for title, items in (("✅ Améliorations", better), ("❌ Régressions", worse), ("↔️ Autres changements", changed)):
        if items:
            lines += ["", f"**{title} ({len(items)})**"] + [f"- {i}" for i in items]
    if not (better or worse or changed):
        lines.append("Aucun changement.")
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="pays : US, CA ou FR")
    ap.add_argument("--match", help="sous-chaîne du nom")
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--set", default="sites",
                    help="jeu de sites : « sites » (référence) ou « sites_new » (élargissement), "
                         "soit benchmark/<set>.csv ; chaque jeu a sa propre référence")
    ap.add_argument("--no-learn", action="store_true",
                    help="sans l'apprentissage par navigateur (node + playwright)")
    ap.add_argument("--locate", action="store_true",
                    help="PAYANT (claude -p) : recherche IA ponctuelle de l'API sur les sites en échec, "
                         "plafonnée par collect.ai_locate_budget_usd de config.yaml par site")
    ap.add_argument("--save-baseline", action="store_true",
                    help="enregistre cette passe comme référence (et réécrit REPORT.md)")
    args = ap.parse_args()

    global BASELINE, LATEST, REPORT
    if args.set != "sites":
        BASELINE = os.path.join(HERE, f"baseline_{args.set}.json")
        LATEST = os.path.join(HERE, f"latest_{args.set}.json")
        REPORT = os.path.join(HERE, f"REPORT_{args.set}.md")
    sites = load_sites(args.only, args.match, os.path.join(HERE, f"{args.set}.csv"))
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(check, sites))
    if args.locate:   # comme le bot : avant le navigateur (palier A avant palier B)
        todo = [i for i, r in enumerate(results) if _upgradable(r) or r["outcome"] == "blocked"]
        print(f"Recherche IA de l'API sur {len(todo)} site(s)…", flush=True)
        with ThreadPoolExecutor(max_workers=3) as pool:
            for i, r in zip(todo, pool.map(locate_check, [results[i] for i in todo])):
                results[i] = r
    from collect.ats import learned
    if not args.no_learn and learned.available():
        todo = [i for i, r in enumerate(results) if _upgradable(r)]
        with ThreadPoolExecutor(max_workers=3) as pool:   # navigateurs : peu en parallèle
            for i, r in zip(todo, pool.map(learn_check, [results[i] for i in todo])):
                results[i] = r
    with open(LATEST, "w") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)

    report = summarize(results)
    located = [r for r in results if "ai_locate" in r]
    if located:
        found = [r for r in located if r["ai_locate"].get("better")]
        cost = sum(r["ai_locate"]["cost"] for r in located)
        report += ["", "### Recherche IA ponctuelle de l'API (--locate)", "",
                   f"**{len(found)}/{len(located)} sites améliorés** (source absente ou médiocre remplacée par une API) ; coût total ${cost:.2f} "
                   f"(${cost / len(located):.3f} par site), payé une seule fois par entreprise.", "",
                   "| Site | Avant | ATS trouvé | Offres | Coût | Note |", "|---|---|---|---:|---:|---|"]
        report += [f"| {r['name']} | {r['outcome']} | {r['ai_locate']['ats'] or '—'} | {r['ai_locate']['jobs'] or ''} | "
                   f"${r['ai_locate']['cost']:.3f} | {r['ai_locate']['error'] or ', '.join(r['ai_locate']['urls'])[:80]} |"
                   for r in located]
    print("\n".join(report))
    if os.path.exists(BASELINE):
        with open(BASELINE) as f:
            print("\n".join(compare(results, json.load(f))))
    if args.save_baseline:
        if args.only or args.match:
            sys.exit("--save-baseline exige une passe complète (sans --only/--match)")
        with open(BASELINE, "w") as f:
            json.dump(results, f, ensure_ascii=False, indent=1)
        with open(REPORT, "w") as f:
            f.write("# Banc d'essai — référence\n\n" + "\n".join(report + details(results)) + "\n")
        print(f"\nRéférence enregistrée : {BASELINE}")


if __name__ == "__main__":
    main()
