#!/usr/bin/env python3
"""Essai de l'apprentissage par navigateur sur les sites que la référence ne
gère pas (`unsupported`, `api_empty`). Écrit benchmark/LEARN_REPORT.md.

    python3 -m benchmark.learn_trial              # tous ces sites
    python3 -m benchmark.learn_trial --match opg  # quelques-uns
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from collect import ats  # noqa: E402
from collect.ats import Board, FetchError, learned  # noqa: E402
from benchmark.run import BASELINE, HERE, CachingHttp  # noqa: E402

REPORT = os.path.join(HERE, "LEARN_REPORT.md")
RESULTS = os.path.join(HERE, "learn_latest.json")   # non versionné


def trial(site: dict) -> dict:
    http, log, t0 = CachingHttp(), [], time.time()
    r = {"name": site["name"], "country": site["country"], "size": site["size"], "url": site["url"],
         "before": site["outcome"], "ok": False, "jobs": 0}
    recipe = learned.learn(site["url"], http, log)
    if recipe:
        known = Board.from_dict(recipe["known"]) if "known" in recipe else None
        try:
            jobs = ats.fetch_jobs(known, http) if known else learned.replay(recipe, http)
            api = f"{known.ats} {known.params}" if known else recipe["url"].split("?")[0][:100]
            r.update(ok=len(jobs) >= learned.MIN_JOBS, jobs=len(jobs), api=api, known=bool(known),
                     with_location=round(sum(bool(j.location) for j in jobs) / max(1, len(jobs)), 2),
                     real_links=round(sum("#job-" not in j.url for j in jobs) / max(1, len(jobs)), 2),
                     sample=jobs[0].title[:70] if jobs else "",
                     paging="connecteur" if known else (recipe["paging"] or {}).get("kind"))
        except FetchError as e:
            log.append(f"rejeu complet en échec : {e}")
    r["log"], r["seconds"] = log, round(time.time() - t0)
    print(f"{'✅' if r['ok'] else '—'} {r['name']:24} {r['jobs']:5} ({r['seconds']}s)", flush=True)
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--match")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()
    with open(BASELINE) as f:
        sites = [s for s in json.load(f) if s["outcome"] in ("unsupported", "api_empty")]
    if args.match:
        sites = [s for s in sites if args.match.casefold() in s["name"].casefold()]
    if not learned.available():
        sys.exit("node + playwright requis")
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(trial, sites))
    with open(RESULTS, "w") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    if args.match:
        return
    ok = [r for r in results if r["ok"]]
    lines = ["# Apprentissage par navigateur — essai", "",
             f"Sites non gérés par la référence (`unsupported` + `api_empty`) : **{len(results)}**.",
             f"Recette apprise et rejouée sans navigateur : **{len(ok)}** "
             f"({len(ok) / max(1, len(results)):.0%}), {sum(r['jobs'] for r in ok)} offres.", "",
             "| Site | Pays | Taille | Avant | Offres | Lieu | Vrais liens | Pagination | API apprise |",
             "|---|---|---|---|---:|---:|---:|---|---|"]
    for r in sorted(ok, key=lambda r: -r["jobs"]):
        lines.append(f"| {r['name']} | {r['country']} | {r['size']} | {r['before']} | {r['jobs']} | "
                     f"{r['with_location']:.0%} | {r['real_links']:.0%} | {r['paging'] or '—'} | `{r['api']}` |")
    lines += ["", "## Échecs : dernière étape du déroulé", "", "| Site | Raison |", "|---|---|"]
    for r in results:
        if not r["ok"]:
            reason = (r["log"][-1] if r["log"] else "?").strip().replace("|", "/")[:160]
            lines.append(f"| {r['name']} | {reason} |")
    with open(REPORT, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"\n{len(ok)}/{len(results)} recettes — rapport : {REPORT}")


if __name__ == "__main__":
    main()
