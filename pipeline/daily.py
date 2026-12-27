"""Run quotidien (cron) : pour chaque entreprise suivie, récupère les offres
(collect), garde les pertinentes (match) et envoie le récapitulatif (telegram_bot).
S'y ajoutent les offres des sites d'emploi (LinkedIn, Indeed), si configurés."""
import argparse
import logging
import sys
from concurrent.futures import ThreadPoolExecutor

import collect
from collect.ats import Http
from core import claude_query
from core import company_store as store
from core.config import load_config
from core.seen_jobs import append_jobs, load_seen
from pipeline import service
from telegram_bot import commands as telegram_bot
from telegram_bot.notify import format_digest, send_telegram

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


def parse_args():
    p = argparse.ArgumentParser(description="Suivi d'offres d'emploi par entreprise")
    p.add_argument("--dry-run", action="store_true",
                   help="pas de Telegram, pas de CSV, pas de sauvegarde ; affiche le message")
    p.add_argument("--only", metavar="NAME", help="une seule entreprise (nom, numéro ou URL), ou un site : linkedin, indeed")
    p.add_argument("--listen", action="store_true",
                   help="écoute les commandes Telegram en continu (processus dédié)")
    p.add_argument("--no-ai", action="store_true", help="aucun appel IA pour ce run (ni connecteur Indeed)")
    return p.parse_args()


def main():
    args = parse_args()
    cfg = load_config()
    p = cfg["pipeline"]
    collect.configure(cfg["collect"])
    claude_query.start_run(p["max_budget_usd_run"])
    http = Http()

    if args.listen:
        telegram_bot.listen(cfg, http)
        return

    # Commandes reçues depuis le dernier run (/add, /remove…) prises en compte d'abord.
    if not args.dry_run:
        try:
            telegram_bot.process_updates(cfg, http)
        except Exception as e:
            logging.warning(f"Commandes Telegram ignorées : {e}")

    companies = store.load_companies(cfg)
    only_site = args.only.casefold() if args.only and args.only.casefold() in service.JOBSITES else None
    if only_site:
        companies = []
        if not service.jobsites_configured(cfg, not args.no_ai).get(only_site):
            logging.error(f"{service.JOBSITES[only_site]} : aucun canal configuré (README, « LinkedIn et Indeed »)")
            sys.exit(1)
    elif args.only:
        c = store.find(companies, args.only)
        if not c:
            logging.error(f"Entreprise inconnue : {args.only}")
            sys.exit(1)
        companies = [c]
    logging.info(f"{len(companies)} entreprise(s) à vérifier")

    allow_ai = not args.no_ai
    outcomes = {}
    with ThreadPoolExecutor(max_workers=p["max_workers"]) as pool:
        # Ni navigateur ni IA dans le pool : apprentissage et repli IA sont
        # séquentiels (mémoire, coût maîtrisé).
        futures = {c["url"]: pool.submit(service.evaluate, c, cfg, http, False, False) for c in companies}
        for c in companies:
            outcomes[c["url"]] = futures[c["url"]].result()
    ai_cost = 0.0
    for c in companies:
        res = outcomes[c["url"]].result
        if res.needs_ai or res.weak or res.upgradable:
            out = service.evaluate(c, cfg, http, allow_ai, True)   # chaque option IA vérifiée dans evaluate
            ai_cost += out.ai_cost
            outcomes[c["url"]] = out
            if out.result.learned:
                logging.info(f"{c['name']}: recette apprise par navigateur")
            if out.ai_located:
                logging.info(f"{c['name']}: API trouvée par l'IA (une fois), coût ${out.ai_cost:.3f}")
            elif out.ai_used:
                logging.info(f"{c['name']}: repli IA, coût ${out.ai_cost:.3f}")

    sites = service.check_jobsites(cfg, allow_ai, only_site) if only_site or not args.only else []

    seen = load_seen()
    new_jobs, problems = [], []
    for c in companies:
        out = outcomes[c["url"]]
        res = out.result
        fresh = []
        for j in out.relevant:
            j.source = c["name"]
            if not seen.known(j):
                seen.add(j)
                fresh.append(j)
        new_jobs += fresh[: p["max_results_per_source"]]
        logging.info(f"{c['name']}: {res.status}, {len(res.jobs)} offre(s), "
                     f"{len(out.relevant)} pertinente(s), {len(fresh)} nouvelle(s)"
                     + (f" ({res.error})" if res.error else ""))
        if res.status != "ok":
            problems.append(f"{c['name']} ({res.error})")

    # Sites d'emploi en dernier : à offre égale, le lien de la page carrières l'emporte.
    for s in sites:
        fresh = []
        for j in s.relevant:
            if not seen.known(j, jobsite=True):
                seen.add(j, jobsite=True)
                fresh.append(j)
        new_jobs += fresh[: p["max_results_per_jobsite"]]
        logging.info(f"{s.label}: {s.total} offre(s), {len(s.relevant)} pertinente(s), {len(fresh)} nouvelle(s)")
        problems += [f"{s.label} ({e})" for e in s.errors]

    new_jobs = new_jobs[: p["max_results_per_run"]]
    usage = claude_query.run_usage()
    logging.info(f"Coût IA du run : ${usage['spent']:.2f} ({', '.join(usage['models']) or 'aucun modèle'})"
                 + (f", reporté (plafond) : {', '.join(usage['skipped'])}" if usage["skipped"] else ""))

    if args.dry_run:
        print(format_digest(new_jobs, len(companies), problems, usage, sites))
        return

    def apply(all_companies):  # relecture sous verrou : /add concurrents préservés
        by_url = {c["url"]: c for c in all_companies}
        for c in companies:
            live, out = by_url.get(c["url"]), outcomes[c["url"]]
            if live:
                r = out.result
                store.record_check(live, r.status, r.error, len(r.jobs), len(out.relevant), r.board, r.ai_locate, r.upgrade)
    store.mutate(apply)
    send_telegram(format_digest(new_jobs, len(companies), problems, usage, sites))
    if new_jobs:
        append_jobs(new_jobs)


def run():
    try:
        main()
    except Exception as e:
        logging.error(f"Erreur: {e}")
        sys.exit(1)


if __name__ == "__main__":
    run()
