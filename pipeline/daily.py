"""Run quotidien (cron) : pour chaque entreprise suivie, récupère les offres
(collect), garde les pertinentes (match) et envoie le récapitulatif (telegram_bot).
S'y ajoutent les offres des sites d'emploi (LinkedIn, Indeed), si activés.

Lecture gratuite de toutes les entreprises, puis deux budgets IA séparés :
  - `pipeline.budget_collect_usd`, pour les entreprises suivies : recherche Indeed par
    son connecteur si activée (environ un centime), recherche de l'API de celles qui n'en
    ont pas (payée une fois), lecture par l'IA des pages restées sans API ;
  - `pipeline.budget_discovery_usd`, pour en trouver de nouvelles (pipeline/widen.py)."""
import argparse
import fcntl
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime

import collect
from collect.ats import Http
from collect.tracker import CheckResult
from core import DATA_DIR, backup, claude_query, memory
from core import company_store as store
from core import review_queue
from core import leads_store as leads
from core.config import ConfigError, load_config
from core.seen_jobs import load_seen
from pipeline import service
from pipeline.widen import widen
from telegram_bot import commands as telegram_bot
from telegram_bot.notify import escape_md, format_digest, mask, send_telegram, setup_problem

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
LOCK_PATH = os.path.join(DATA_DIR, ".run.lock")


class CannotRun(Exception):
    """Le run ne peut pas commencer, pour une raison connue et expliquée."""


def parse_args():
    p = argparse.ArgumentParser(description="Suivi d'offres d'emploi par entreprise")
    p.add_argument("--dry-run", action="store_true",
                   help="pas de Telegram, pas de CSV, pas de sauvegarde ; affiche le message")
    p.add_argument("--only", metavar="NAME", help="une seule entreprise (nom, numéro ou URL), ou un site : linkedin, indeed")
    p.add_argument("--listen", action="store_true",
                   help="écoute les commandes Telegram en continu (processus dédié)")
    p.add_argument("--no-ai", action="store_true", help="aucun appel IA pour ce run (ni connecteur Indeed)")
    return p.parse_args()


@contextmanager
def only_one():
    """Un seul run à la fois : deux enverraient chacun les mêmes offres, et les paieraient."""
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(LOCK_PATH, "a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.seek(0)
            raise CannotRun(f"un autre run est déjà en cours, commencé le {f.read().strip() or '?'}") from None
        f.truncate(0)
        f.write(datetime.now().strftime("%d/%m à %H:%M"))
        f.flush()
        yield                                # verrou rendu à la fermeture, même si le programme est tué


def attempt(check, c: dict, previous: service.Outcome | None = None) -> service.Outcome:
    """Contrôle d'une entreprise. Un comportement imprévu de son site ne doit pas faire
    perdre la nuit de toutes les autres : signalé, et on garde le contrôle précédent."""
    try:
        return check()
    except Exception as e:
        logging.exception(f"{c['name']}: erreur inattendue")
        return previous or service.Outcome(CheckResult(
            status="error", error=f"erreur inattendue : {e.__class__.__name__}", board=c["ats"]))


def main(args):
    memory.limit()
    cfg = load_config()
    p = cfg["pipeline"]
    collect.configure(cfg["collect"])
    claude_query.start_run(p["budget_collect_usd"], p["budget_discovery_usd"],
                           cfg["match"]["ai_review"]["budget_usd"])
    http = Http()
    restored = backup.restore(p["backup_dir"])
    store.load_companies(cfg)          # 1er lancement : liste de config.yaml, avant tout /add ou /remove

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
        problem = service.jobsite_problem(only_site, cfg)
        if problem:
            logging.error(f"{service.JOBSITES[only_site]} : {problem}")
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
        futures = {c["url"]: pool.submit(attempt, lambda c=c: service.evaluate(c, cfg, http, False, False), c)
                   for c in companies}
        for c in companies:
            outcomes[c["url"]] = futures[c["url"]].result()
    memory.release()                   # place au navigateur et à claude

    problems = []
    try:
        sites = service.check_jobsites(cfg, allow_ai, only_site) if only_site or not args.only else []
    except Exception as e:
        logging.exception("sites d'emploi : erreur inattendue")
        sites, problems = [], [f"LinkedIn, Indeed (erreur inattendue : {e.__class__.__name__})"]

    # Identifier une API se paie une fois, faire lire la page par l'IA se paie chaque
    # nuit : toutes les recherches d'API passent donc avant la première lecture.
    # Les entreprises sans aucune source d'abord, puis celles à améliorer.
    def result(c):
        return outcomes[c["url"]].result
    for c in sorted(companies, key=lambda c: (bool(result(c).jobs), c["added_by"] == store.AUTO)):
        if (result(c).needs_ai or result(c).weak or result(c).upgradable) and service.worth_paying(c, outcomes[c["url"]], cfg):
            out = outcomes[c["url"]] = attempt(
                lambda c=c: service.evaluate(c, cfg, http, allow_ai, True, allow_reading=False), c, outcomes[c["url"]])
            if not args.dry_run:
                service.save_search(c, out)
            if out.result.learned:
                logging.info(f"{c['name']}: recette apprise par navigateur")
            if out.ai_located:
                logging.info(f"{c['name']}: API trouvée par l'IA (une fois), coût ${out.ai_cost:.3f}")

    paid = [c for c in companies if allow_ai and service.needs_reading(outcomes[c["url"]], cfg)
            and service.worth_paying(c, outcomes[c["url"]], cfg)]
    for c in paid:                     # chacune à son rythme, selon les offres qu'elle donne
        outcomes[c["url"]].waiting = not args.only and not service.reading_due(c)
    # si le budget ne suffit pas à toutes : celles reportées une nuit précédente d'abord (sinon
    # les mêmes passeraient chaque nuit), puis celles de l'utilisateur, puis celles qui ont
    # déjà donné des offres, puis les plus anciennement lues
    paid.sort(key=lambda c: (c.get("postponed_since") or "9999", c["added_by"] == store.AUTO,
                             not c["stats"]["last_hit_at"], c.get("ai_read") or ""))
    for c in paid:
        if outcomes[c["url"]].waiting:
            continue
        out = attempt(lambda c=c: service.read_by_ai(c, outcomes[c["url"]], cfg), c, outcomes[c["url"]])
        if out.postponed:
            claude_query.postpone(c["name"])
        logging.info(f"{c['name']}: repli IA, " + (out.result.error if out.postponed else f"coût ${out.ai_cost:.3f}"))

    added, wide_error = [], None
    if not args.only and not args.dry_run:      # --dry-run n'enregistre rien : tout serait à refaire
        for c in companies:            # API trouvées ce soir : évite d'ajouter deux fois le même tableau
            c["ats"] = result(c).board or c["ats"]
        try:
            w = widen(cfg, http, companies, sites, allow_paid=allow_ai)
            added, wide_error = w.added, w.error
        except Exception as e:
            logging.exception("élargissement interrompu")
            wide_error = str(e)
    outcomes.update({c["url"]: out for c, out in added})
    companies = companies + [c for c, _ in added]

    seen = load_seen(p["repost_days"])
    for c in companies:
        for j in outcomes[c["url"]].relevant:
            j.source = c["name"]
    judged = [outcomes[c["url"]] for c in companies if not outcomes[c["url"]].waiting] + sites
    late, queue = service.screen_offers(judged, review_queue.load(), cfg, http, seen.urls, allow_ai,
                                        save=not args.dry_run)
    if queue:
        problems.append(f"{len(queue)} offre(s) en attente de la note de l'IA, reprise(s) au prochain passage")
    mine, from_sites, from_auto = [], [], []
    unreadable = waiting = 0
    for c in companies:
        out = outcomes[c["url"]]
        res = out.result
        if out.waiting:
            waiting += 1
            logging.info(f"{c['name']}: payante, pas relue ce soir (dernière lecture : {c['ai_read']})")
            continue
        fresh, online = [], {j.url for j in res.jobs}
        for j in out.relevant:
            j.source = c["name"]
            if not seen.known(j, online):
                seen.add(j)
                fresh.append(j)
        seen.track(c["name"], online, res.complete)
        auto = c["added_by"] == store.AUTO
        out.n_new = len(fresh)
        fresh.sort(key=lambda j: -j.score)
        (from_auto if auto else mine).extend(fresh)
        logging.info(f"{c['name']}: {res.status}, {len(res.jobs)} offre(s), "
                     f"{len(out.relevant)} pertinente(s), {len(fresh)} nouvelle(s)"
                     + (f" ({res.error})" if res.error else ""))
        if res.status != "ok" and not out.postponed:      # reportée : déjà dite avec le coût du run
            if auto:
                unreadable += 1                           # sur des centaines, toujours quelques pannes
            else:
                problems.append(f"{c['name']} ({res.error})")
    if backup.problem(p["backup_dir"]):
        problems.append(backup.problem(p["backup_dir"]))
    if wide_error:
        problems.append(f"Recherche de nouvelles entreprises ({wide_error})")

    # Sites d'emploi en dernier : à offre égale, le lien de la page carrières l'emporte.
    for s in sites:
        fresh = []
        for j in s.relevant:
            if not seen.known(j):
                seen.add(j)
                fresh.append(j)
        from_sites += fresh
        logging.info(f"{s.label}: {s.total} offre(s), {len(s.relevant)} pertinente(s), {len(fresh)} nouvelle(s)")
        problems += [f"{s.label} ({e})" for e in s.errors]

    for j in late:                          # reportées un soir précédent, notées ce soir
        if not seen.known(j):
            seen.add(j)
            mine.append(j)

    # Toutes les nouvelles offres retenues partent cette nuit : les entreprises de
    # l'utilisateur d'abord, puis ses sites d'emploi, puis celles du bot.
    from_auto.sort(key=lambda j: -j.score)
    new_jobs = mine + from_sites + from_auto
    usage = claude_query.run_usage()
    logging.info(f"Coût IA du run : ${usage['spent']:.2f} ({', '.join(usage['models']) or 'aucun modèle'})"
                 + (f", reporté (plafond) : {', '.join(usage['skipped'])}" if usage["skipped"] else ""))

    if args.dry_run:
        print(format_digest(new_jobs, len(companies) - waiting, problems, usage, sites, unreadable=unreadable,
                            waiting=waiting))
        return

    def apply(all_companies):  # relecture sous verrou : /add concurrents préservés
        by_url = {c["url"]: c for c in all_companies}
        for c in companies:
            live = by_url.get(c["url"])
            if live:
                service.record(live, outcomes[c["url"]])
        if args.only or not cfg["discovery"]["auto"]:
            return []
        over = [c for c in all_companies if store.trial_over(c, cfg["discovery"]["trial_days"])]
        for c in over:
            all_companies.remove(c)
        return over
    expired = store.mutate(apply)
    for c in expired:
        logging.info(f"{c['name']}: essai terminé sans aucune offre, retirée")
        leads.remember(c["name"], c["url"], leads.EXPIRED, c.get("ai_locate"))
    digest = format_digest(new_jobs, len(companies) - waiting, problems, usage, sites,
                           [(c["name"], len(out.relevant), out.ai_used) for c, out in added],
                           [c["name"] for c in expired], unreadable, waiting, restored)
    try:
        send_telegram(digest)
    except Exception:
        # Offres non notées comme envoyées : elles repartiront demain. Celles lues par l'IA
        # demandent de relire leur page dès demain, même si ce n'est pas son tour.
        unsent = {url for url, out in outcomes.items() if out.ai_used and out.n_new}
        store.mutate(lambda cs: [c.pop("ai_read", None) for c in cs if c["url"] in unsent])
        raise
    seen.save()
    review_queue.save(queue)              # après l'envoi : rien ne se perd si Telegram est en panne
    backup.save(p["backup_dir"])


def run():
    args = parse_args()
    sends = not (args.dry_run or args.listen)
    try:
        problem = None if args.dry_run else setup_problem()
        if problem:
            sends = False
            raise CannotRun(problem)
        if sends:
            with only_one():
                main(args)
        else:
            main(args)
    except Exception as e:
        reason = mask(str(e) or e.__class__.__name__)
        logging.error(f"Erreur : {reason}", exc_info=not isinstance(e, (CannotRun, ConfigError)))
        if sends:                            # sinon, une panne passerait pour une nuit sans offre
            try:
                send_telegram(f"⚠️ *Job Alert interrompu*\n{escape_md(reason)}\n"
                              "Les offres pas encore envoyées le seront au prochain passage.")
            except Exception as e2:
                logging.error(f"Alerte Telegram impossible : {mask(str(e2))}")
        sys.exit(1)


if __name__ == "__main__":
    run()
