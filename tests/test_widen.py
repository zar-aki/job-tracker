"""Ordre des dépenses du run et élargissement automatique (pipeline/widen.py)."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

import requests

from collect import ats
from collect.ai_locate import Located
from collect.ats import Board, FetchError, Job
from collect.tracker import CheckResult
from core import claude_query
from core import company_store as store
from core import leads_store as leads
from core.config import build
from discovery import catalog
from match import in_zone
from pipeline import daily, service, widen
from pipeline.service import Outcome, SiteOutcome
from telegram_bot import commands, notify
from tests.fakes import FakeHttp


def config(**discovery):
    return build({
        "profile": {"keywords": ["data engineer"]},
        "location": {"countries": ["France"], "cities": ["Paris"], "remote_ok": True},
        "collect": {"learning_enabled": False},
        "discovery": discovery,
    })


def ago(days):
    return (date.today() - timedelta(days=days)).isoformat()


def greenhouse(token, *jobs):
    """Réponses d'un tableau Greenhouse : (titre, lieu)…"""
    api = f"https://boards-api.greenhouse.io/v1/boards/{token}"
    return {api: {"name": token.title()},
            f"{api}/jobs": {"jobs": [{"id": i, "title": t, "absolute_url": f"https://g/{token}/{i}", "location": {"name": loc}}
                                     for i, (t, loc) in enumerate(jobs)]}}


def row(name, url=None, country="FR"):
    return {"name": name, "url": url or f"https://boards.greenhouse.io/{name.lower()}", "country": country}


GOOD = ("Data Engineer", "Paris, France")


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = tmp.name
        self.catalog = []
        for p in (mock.patch.multiple(store, DATA_DIR=d, JSON_PATH=os.path.join(d, "c.json"),
                                      LOCK_PATH=os.path.join(d, ".lock")),
                  mock.patch("core.seen_jobs.CSV_PATH", os.path.join(d, "seen.csv")),
                  mock.patch("pipeline.widen.catalog", side_effect=lambda countries: self.catalog)):
            p.start()
            self.addCleanup(p.stop)
        # aucune IA par défaut : tout appel inattendu échoue
        self.locate = self.patch("collect.ai_locate.locate", side_effect=AssertionError("recherche payante"))
        self.read = self.patch("collect.ai_fallback.query", side_effect=AssertionError("lecture payante"))
        self.search = self.patch("pipeline.widen.discover_companies", return_value=([], 0.0, None))
        claude_query.start_run(2.0, 2.0)
        self.addCleanup(claude_query.start_run)

    def patch(self, target, **kw):
        p = mock.patch(target, **kw)
        self.addCleanup(p.stop)
        return p.start()

    def statuses(self):
        return {l["name"]: l["status"] for l in leads.load()}

    def names(self):
        return [c["name"] for c in store.load_companies({})]


def spend(cost, result):
    """Faux appel payant : débite le budget en cours."""
    def call(*a, **k):
        claude_query._account({"total_cost_usd": cost})
        return result(*a, **k) if callable(result) else result
    return call


def located(token):
    def call(name, url, cfg, http, queries=None):
        return Located(Board("greenhouse", {"token": token}), [Job(*GOOD[:1], f"https://g/{token}/1", location=GOOD[1])],
                       0.1, None, [], f"https://boards.greenhouse.io/{token}")
    return call


class Free(Base):
    def test_every_free_company_enters_only_convincing_jobs_count(self):
        self.catalog = [row("Acme"), row("Vide"), row("Loin"), row("Flou"), row("Cloud"), row("Panne"),
                        row("Fermee", "https://fermee.com/jobs")]
        cloud = greenhouse("cloud", ("HR Business Partner", "Paris"))
        cloud["https://boards-api.greenhouse.io/v1/boards/cloud/jobs"]["jobs"][0]["content"] = "You will hire our data engineer team"
        http = FakeHttp(json={**greenhouse("acme", GOOD), **cloud, **greenhouse("vide"),
                              **greenhouse("loin", ("Data Engineer", "Remote - US")),     # télétravail, mais pas ici
                              **greenhouse("flou", ("Data Engineer", "")),
                              "https://boards-api.greenhouse.io/v1/boards/panne/jobs": FetchError("HTTP 503", True)},
                        text={"https://fermee.com/jobs": "<html/>"})
        w = widen.widen(config(), http, [])                           # avec du budget : le gratuit ne déclenche aucune dépense
        self.assertEqual({c["name"]: len(out.relevant) for c, out in w.added},
                         {"Acme": 1, "Vide": 0, "Loin": 0, "Flou": 0, "Cloud": 0})
        self.assertEqual({(c["added_by"], c["ats"]["type"]) for c in store.load_companies({})}, {("auto", "greenhouse")})
        self.locate.assert_not_called()
        self.assertEqual(self.statuses(), {"Fermee": "error"})        # rien à lire : réessayée dans une semaine
        http.json.update(greenhouse("panne", GOOD))                   # réparée : ajoutée dès la nuit suivante
        again = widen.widen(config(), http, store.load_companies({}))
        self.assertEqual((again.tried, [c["name"] for c, _ in again.added]), (1, ["Panne"]))

    def test_catalog_company_refusing_robots_is_left_alone(self):
        self.catalog = [row("Fermee", "https://fermee.com/jobs")]
        refused = Outcome(CheckResult(status="unsupported", blocked=True, needs_ai=False))
        with mock.patch.object(service, "evaluate", return_value=refused):
            widen.widen(config(), FakeHttp(), [])
        self.assertEqual(self.statuses(), {"Fermee": "nothing"})
        self.assertEqual(widen.widen(config(), FakeHttp(), []).tried, 0)

    def test_catalog_company_only_readable_in_a_browser(self):
        """Renault, Spotify… : apprises une fois, gratuitement ; en échec, réessayées une semaine plus tard, sans payer."""
        cfg = config()
        cfg["collect"]["learning_enabled"] = True
        self.catalog = [row("Ecran", "https://ecran.com/jobs"), row("Muet", "https://muet.com/jobs")]
        http = FakeHttp(text={"https://ecran.com/jobs": "<html/>", "https://muet.com/jobs": "<html/>"})
        recipe = CheckResult(jobs=[Job("Data Engineer", "https://e/1", location="Paris")], board={"type": "learned", "params": {}})
        with mock.patch.object(widen, "learn_recipe", side_effect=lambda c, *a: recipe if c["name"] == "Ecran" else None) as learn:
            w = widen.widen(cfg, http, [])
            self.assertEqual([(c["name"], len(out.relevant), out.ai_used) for c, out in w.added], [("Ecran", 1, False)])
            self.assertEqual(self.statuses(), {"Muet": "error"})
            self.assertEqual(widen.widen(cfg, http, store.load_companies({})).tried, 0)
            self.catalog = [row("Bug", "https://muet.com/jobs?bug")]
            http.text["https://muet.com/jobs?bug"] = "<html/>"
            learn.side_effect = RuntimeError("page imprévue")
            with self.assertLogs(level="WARNING"):
                widen.widen(cfg, http, store.load_companies({}))
            self.assertEqual((learn.call_count, self.statuses()["Bug"]), (3, "error"))

    def test_followed_refused_and_duplicates_skipped(self):
        followed = store.new_company("https://acme.com/jobs", "Acme Inc")
        followed["ats"] = {"type": "greenhouse", "params": {"token": "groupe"}}
        leads.remember("Refusee", None, leads.REFUSED)
        self.catalog = [row("Acme"), row("Refusee"), row("Filiale", "https://boards.greenhouse.io/groupe")]
        w = widen.widen(config(), FakeHttp(json=greenhouse("groupe", GOOD)), [followed])
        self.assertEqual((w.tried, w.added), (1, []))        # Filiale : même tableau d'offres qu'Acme

    def test_free_companies_are_not_limited(self):
        names = [f"Boite{i}" for i in range(12)]
        self.catalog = [row(n) for n in names]
        http = FakeHttp(json={k: v for n in names for k, v in greenhouse(n.lower(), GOOD).items()})
        self.assertEqual(len(widen.widen(config(max_added_per_run=1, tries_per_run=2), http, []).added), 12)
        self.search.assert_called_once()                              # le budget reste disponible pour chercher ailleurs

    def test_jobsite_employers_found_by_name(self):
        site = SiteOutcome("linkedin", "LinkedIn", relevant=[
            Job("Data Engineer", "u", company="Acme", location="Paris"),
            Job("Data Engineer", "v", company="Entreprise confidentielle", location="Paris")])
        w = widen.widen(config(), FakeHttp(json=greenhouse("acme", GOOD)), [], [site], allow_paid=False)
        self.assertEqual([(c["name"], c["url"]) for c, _ in w.added], [("Acme", "https://boards.greenhouse.io/acme")])
        self.assertEqual(w.tried, 1)

    def test_disabled(self):
        self.catalog = [row("Acme")]
        self.assertEqual(widen.widen(config(auto=False), FakeHttp(json=greenhouse("acme", GOOD)), []).tried, 0)

    def test_a_crashing_lead_does_not_stop_the_others(self):
        self.catalog = [row("Bug"), row("Acme")]
        real = service.evaluate

        def evaluate(c, *a, **k):
            if c["name"] == "Bug":
                raise KeyError("x")
            return real(c, *a, **k)
        with mock.patch("pipeline.service.evaluate", side_effect=evaluate):
            w = widen.widen(config(), FakeHttp(json=greenhouse("acme", GOOD)), [])
        self.assertEqual(([c["name"] for c, _ in w.added], self.statuses()), (["Acme"], {}))


class Paid(Base):
    SITE = SiteOutcome("indeed", "Indeed", relevant=[Job("Data Engineer", "u", company="Zeta", location="Paris")])

    def test_unknown_api_is_searched_then_company_enters(self):
        self.locate.side_effect = spend(0.1, located("zeta-board"))
        w = widen.widen(config(), FakeHttp(), [], [self.SITE])
        [(c, out)] = w.added
        self.assertEqual((c["url"], c["ai_locate"]["found"], out.ai_located),
                         ("https://boards.greenhouse.io/zeta-board", True, True))

    def test_not_found_is_paid_only_once(self):
        self.locate.side_effect = spend(0.1, Located(cost=0.1, error="introuvable"))
        widen.widen(config(), FakeHttp(), [], [self.SITE])
        self.assertEqual(self.statuses(), {"Zeta": "no_api"})
        widen.widen(config(), FakeHttp(), [], [self.SITE])
        self.assertEqual(self.locate.call_count, 1)

    def test_search_size_follows_what_is_left(self):
        def asked(cap):
            claude_query.start_run(0, cap)                            # budget des entreprises suivies : sans effet
            self.search.reset_mock()
            widen.widen(config(), FakeHttp(), [])
            return self.search.call_args[0][2] if self.search.called else 0
        self.assertEqual([asked(cap) for cap in (None, 2.0, 1.0, 0.5, 0.40, 0.1, 0)], [12, 11, 4, 1, 0, 0, 0])

    def test_suggestions_beyond_budget_wait_for_tomorrow(self):
        found = [{"name": n, "careers_url": u, "reason": None} for n, u in
                 (("Uno", "https://uno.com/jobs"), ("Dos", "https://www.linkedin.com/company/dos"), ("Tres", None))]
        self.search.side_effect = spend(0.3, (found, 0.3, None))
        self.locate.side_effect = spend(0.15, Located(cost=0.15, error="introuvable"))
        self.read.side_effect = None
        self.read.return_value = ([], 0.1, None)
        claude_query.start_run(0, 0.60)
        widen.widen(config(), FakeHttp(text={"https://uno.com/jobs": "<html/>"}), [])
        self.assertEqual(self.statuses(), {"Uno": "to_read", "Dos": "no_api", "Tres": "pending"})
        self.assertIsNone(self.locate.call_args_list[1][0][1])        # adresse LinkedIn jamais utilisée
        self.search.side_effect = None
        claude_query.start_run(0, 2.0)
        widen.widen(config(), FakeHttp(), [])
        self.assertEqual(self.locate.call_count, 3)                   # reprise sans repayer la recherche web
        self.assertEqual(self.statuses()["Tres"], "no_api")

    PAGE = {"https://uno.com/jobs": "<html/>"}
    OFFER = Job("Ingénieur données", "https://uno.com/jobs/1", location="Paris", score=0.9)

    def suggest_uno(self):
        self.search.side_effect = spend(0.1, ([{"name": "Uno", "careers_url": "https://uno.com/jobs", "reason": None}], 0.1, None))
        self.locate.side_effect = spend(0.1, Located(cost=0.1, error="introuvable"))

    def test_without_free_access_company_enters_if_ai_finds_offers(self):
        self.suggest_uno()
        self.read.side_effect = spend(0.1, ([self.OFFER], 0.1, None))
        http = FakeHttp(text=self.PAGE)
        [(c, out)] = widen.widen(config(), http, []).added
        self.assertEqual(http.calls.count("https://uno.com/jobs"), 1)  # page contrôlée une seule fois
        self.assertEqual((c["name"], c["ats"], out.ai_used, len(out.relevant)), ("Uno", None, True, 1))
        [live] = store.load_companies({})
        self.assertEqual((live["ai_read"], live["stats"]["last_hit_at"]), (date.today().isoformat(),) * 2)
        self.assertFalse(service.ai_locate.due(live, config()))             # recherche d'API pas repayée demain
        self.assertFalse(store.trial_over(live, 30))

    def test_paid_companies_are_limited_per_night(self):
        for n in ("Uno", "Dos"):
            leads.remember(n, f"https://{n.lower()}.com/jobs", leads.TO_READ)
        self.read.side_effect = spend(0.1, ([self.OFFER], 0.1, None))
        http = FakeHttp(text={"https://uno.com/jobs": "<html/>", "https://dos.com/jobs": "<html/>"})
        self.assertEqual(len(widen.widen(config(max_added_per_run=1), http, []).added), 1)
        self.assertEqual(self.statuses()["Dos"], "to_read")

    def test_without_free_access_nor_offer_company_stays_out(self):
        for jobs in ([], [Job("Data Engineer", "u", location="Berlin", score=0.9)]):
            leads.remember("Uno", "https://uno.com/jobs", leads.TO_READ)
            self.read.side_effect = spend(0.1, (jobs, 0.1, None))
            widen.widen(config(), FakeHttp(text=self.PAGE), [])
            self.assertEqual((self.names(), self.statuses()), ([], {"Uno": "nothing"}))

    def test_reading_waits_for_budget_without_paying_the_search_again(self):
        leads.remember("Uno", "https://uno.com/jobs", leads.TO_READ)
        claude_query.start_run(2.0, 0.02)
        widen.widen(config(), FakeHttp(text=self.PAGE), [])
        self.assertEqual(self.statuses(), {"Uno": "to_read"})
        claude_query.start_run(0, 2.0)
        self.read.side_effect = spend(0.1, ([self.OFFER], 0.1, None))
        self.assertEqual(len(widen.widen(config(), FakeHttp(text=self.PAGE), []).added), 1)
        self.locate.assert_not_called()

    def test_page_refusing_robots_is_never_read_by_ai(self):
        leads.remember("Uno", "https://uno.com/jobs", leads.TO_READ)
        widen.widen(config(), FakeHttp(text={"https://uno.com/jobs": FetchError("HTTP 403", False, 403)}), [])
        self.assertEqual(self.statuses(), {"Uno": "no_api"})
        self.read.assert_not_called()

    def test_ai_down_while_reading(self):
        leads.remember("Uno", "https://uno.com/jobs", leads.TO_READ)
        self.read.side_effect = lambda *a: ([], 0.0, "erreur claude -p")
        w = widen.widen(config(), FakeHttp(text=self.PAGE), [])
        self.assertEqual((self.statuses(), w.error), ({"Uno": "to_read"}, "erreur claude -p"))
        self.search.assert_not_called()

    def test_without_ai_leads_are_kept_for_later(self):
        widen.widen(config(), FakeHttp(), [], [self.SITE], allow_paid=False)
        self.assertEqual(self.statuses(), {"Zeta": "pending"})        # --no-ai : pas cherchée, donc pas écartée

    def test_unavailable_ai_stops_paid_part(self):
        self.locate.side_effect = lambda *a, **k: Located(error="IA : limite atteinte", attempted=False)
        site = SiteOutcome("indeed", "Indeed", relevant=[Job("Data Engineer", "u", company=n) for n in ("Zeta", "Yota")])
        w = widen.widen(config(), FakeHttp(), [], [site])
        self.assertEqual((self.locate.call_count, w.error), (1, "IA : limite atteinte"))
        self.assertEqual(self.statuses(), {"Zeta": "pending", "Yota": "pending"})
        self.search.assert_not_called()


class LocateBudget(unittest.TestCase):
    """Un essai qui n'a pas eu lieu ne compte pas pour les 30 jours d'attente."""
    def setUp(self):
        self.addCleanup(claude_query.start_run)
        self.cfg = config()
        self.cfg["collect"]["ai_fallback_enabled"] = False
        self.company = store.new_company("https://x.com/c", "Acme")
        self.http = FakeHttp(text={"https://x.com/c": "<html/>"})

    def test_postponed_when_budget_is_short(self):
        claude_query.start_run(1.0)
        claude_query._account({"total_cost_usd": 0.95})
        with mock.patch("subprocess.run") as run:
            out = service.evaluate(self.company, self.cfg, self.http)
        run.assert_not_called()
        self.assertEqual((out.result.ai_locate, out.result.upgrade), (None, None))
        self.assertEqual(claude_query.run_usage()["skipped"], ["Acme"])

    def test_subscription_exhausted_is_retried_but_paid_failure_is_not(self):
        claude_query.start_run(1.0)
        for cost, attempted in ((0.0, False), (0.12, True)):
            reply = mock.Mock(stdout=json.dumps({"total_cost_usd": cost, "is_error": True, "result": "limit"}))
            with mock.patch("subprocess.run", return_value=reply):
                out = service.evaluate(self.company, self.cfg, self.http)
            self.assertEqual(bool(out.result.ai_locate), attempted)


class Rules(Base):
    def test_only_paid_companies_without_any_offer_are_removed(self):
        def over(added_by, added, hit=None, status="ok", ats=None, errors=0):
            c = store.new_company("https://x.com", "X", added_by)
            c["added_at"], c["ats"] = ago(added), ats
            c["stats"].update(last_hit_at=hit and ago(hit), last_status=status, consecutive_errors=errors)
            return store.trial_over(c, 30)
        self.assertTrue(over("auto", 31))
        self.assertTrue(over("auto", 90, hit=31))
        self.assertFalse(over("auto", 10))
        self.assertFalse(over("auto", 90, hit=5))                # donne des offres, lue par l'IA
        self.assertFalse(over("auto", 900, ats={"type": "lever"}))   # gratuite : surveillée sans limite
        self.assertFalse(over("auto", 90, status="error", errors=3))
        self.assertTrue(over("auto", 90, status="error", errors=30))  # illisible depuis un mois
        self.assertFalse(over("telegram", 400))                  # ajoutée par l'utilisateur : jamais

    def test_postponed_reading_is_not_a_failure(self):
        c = store.new_company("https://x.com/c", "Acme", store.AUTO)
        claude_query.start_run(0)
        for _ in range(40):
            service.record(c, service.read_by_ai(c, Outcome(CheckResult(status="unsupported", needs_ai=True)), config()))
        c["added_at"] = ago(60)
        self.assertEqual((c["stats"]["last_status"], c["stats"]["consecutive_errors"]), ("error", 0))
        self.assertFalse(store.trial_over(c, 30))

    def test_money_is_not_spent_on_free_companies_without_offers(self):
        def worth(added_by="auto", hit=None, jobs=()):
            c = store.new_company("https://x.com", "X", added_by)
            c["stats"]["last_hit_at"] = hit and ago(hit)
            return service.worth_paying(c, Outcome(CheckResult(jobs=list(jobs))), config())
        self.assertFalse(worth())
        self.assertFalse(worth(jobs=[Job("Cook", "u"), Job("Data Engineer", "u", location="Berlin")]))
        self.assertTrue(worth(jobs=[Job("Data Engineer", "u")]))      # bon titre, lieu à préciser
        self.assertTrue(worth(hit=5))
        self.assertTrue(worth(added_by="telegram"))

    def test_ai_read_offers_count_as_offers(self):
        c = store.new_company("https://x.com/c", "Acme", store.AUTO)
        c["added_at"] = ago(60)
        out = Outcome(CheckResult(status="unsupported", needs_ai=True))
        with mock.patch("collect.ai_fallback.query", return_value=([Job("Data Engineer", "u", score=0.9)], 0.05, None)):
            service.record(c, service.read_by_ai(c, out, config()))
        self.assertIsNone(c["ats"])                              # toujours pas d'accès gratuit…
        self.assertFalse(store.trial_over(c, 30))                # … mais gardée

    def test_reading_rhythm_follows_new_offers(self):
        def due(read, new=None, added=100, **stats):
            c = store.new_company("https://x.com", "X")
            c["added_at"], c["ai_read"] = ago(added), None if read is None else ago(read)
            c["stats"].update(last_new_at=new and ago(new), **stats)
            return service.reading_due(c)
        self.assertTrue(due(None))                               # jamais lue
        self.assertTrue(due(1, new=6))                           # moins d'une semaine : chaque nuit
        self.assertFalse(due(0, new=6))                          # déjà lue aujourd'hui
        for new in (7, 14):                                      # 1 à 2 semaines : tous les 3 jours
            self.assertEqual([due(r, new=new) for r in (1, 2, 3)], [False, False, True])
        for new in (15, 90, None):                               # au-delà, ou jamais : une fois par semaine
            self.assertEqual([due(r, new=new) for r in (3, 6, 7)], [False, False, True])
        self.assertTrue(due(1, added=2))                         # vient d'être ajoutée
        self.assertFalse(due(1, new=40, last_hit_at=ago(1)))     # toujours la même offre : pas une nouvelle

    def test_company_from_before_the_rhythm(self):
        c = store.new_company("https://x.com", "X")
        c["added_at"], c["ai_read"], c["stats"]["last_hit_at"] = ago(90), ago(1), ago(1)
        del c["stats"]["last_new_at"], c["stats"]["last_free_at"]
        self.assertTrue(service.reading_due(c))
        self.assertFalse(store.trial_over(c, 30))
        service.record(c, Outcome(CheckResult(status="ok")))
        self.assertEqual(c["stats"]["last_new_at"], ago(1))

    def test_free_company_that_stops_being_free_gets_time(self):
        c = store.new_company("https://x.com", "X", store.AUTO)
        c["added_at"] = ago(200)
        service.record(c, Outcome(CheckResult(status="ok", board={"type": "lever", "params": {}})))
        service.record(c, Outcome(CheckResult(status="unsupported", needs_ai=True)))     # page refaite cette nuit
        self.assertFalse(store.trial_over(c, 30))
        c["stats"]["last_free_at"] = ago(31)
        self.assertTrue(store.trial_over(c, 30))

    def test_zone(self):
        loc = {"countries": ["États-Unis"], "cities": ["Boston"]}
        for place, ok in (("Boston, MA", True), ("Remote - US", True), ("Remote, United States", True),
                          ("Remote", False), ("", False), ("Remote - Australia", False)):
            self.assertEqual(in_zone(Job("t", "u", location=place), loc), ok, place)
        self.assertFalse(in_zone(Job("t", "u", location="San Francisco, CA"), {"countries": ["Canada"]}))

    def test_public_url_is_recognised(self):
        params = {"token": "acme", "tld": "de", "tenant": "acme", "wd": "wd3", "site": "Jobs", "hosts": "acme.eightfold.ai"}
        from collect.ats import registry
        self.assertEqual(set(registry.PROBE) - {"lever_eu"} | {"workday", "eightfold"}, set(registry._PUBLIC))
        for name in registry._PUBLIC:
            self.assertEqual(ats.from_url(ats.public_url(Board(name, params))).ats, name)
        self.assertEqual(ats.from_url(ats.public_url(Board("lever", {"token": "a", "eu": True}))).params,
                         {"token": "a", "eu": True})

    def test_real_catalog(self):
        rows = catalog(["Canada"])
        self.assertGreater(len(rows), 200)
        self.assertEqual((rows[0]["country"], rows[-1]["country"] != "CA"), ("CA", True))

    def test_remove_is_remembered_and_add_keeps_for_good(self):
        http = FakeHttp(json=greenhouse("acme", GOOD))
        self.catalog = [row("Acme")]
        http.json.update(greenhouse("muette", ("Cook", "Paris")))
        self.catalog.append(row("Muette"))
        widen.widen(config(), http, [])
        listed = commands.handle_message("/list", config(), http)
        self.assertIn("Acme 🌱", listed)
        self.assertNotIn("Muette", listed)
        self.assertIn("1 autre(s) surveillée(s)", listed)
        self.assertIn("gardée définitivement", commands.handle_message("/add https://boards.greenhouse.io/acme", config(), http))
        self.assertEqual(store.find(store.load_companies({}), "Acme")["added_by"], "telegram")
        self.assertNotIn("Acme 🌱", commands.handle_message("/list", config(), http))
        self.assertIn("retirée", commands.handle_message("/remove Acme", config(), http))
        self.assertEqual(self.statuses(), {"Acme": "refused"})
        self.assertEqual(widen.widen(config(), http, store.load_companies({})).tried, 0)
        with mock.patch("pipeline.service.discover_companies", return_value=([], 0, None)) as ask:
            commands.handle_message("/discover", config(), http)
        self.assertIn("Acme", ask.call_args[0][1])               # /discover ne la repropose pas non plus

    def test_listen_resets_budget_each_day(self):
        days = iter([date(2026, 1, 1), date(2026, 1, 1), date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 2)])
        spent = []

        def updates(*a, **k):
            spent.append(claude_query.run_usage()["spent"])
            claude_query._account({"total_cost_usd": 1.0})
            if len(spent) == 3:
                raise KeyboardInterrupt
        with mock.patch.object(commands, "process_updates", side_effect=updates), \
                mock.patch.object(commands, "date", mock.Mock(today=lambda: next(days))):
            with self.assertRaises(KeyboardInterrupt):
                commands.listen(config(), None)
        self.assertEqual(spent, [0.0, 1.0, 0.0])


class Sending(unittest.TestCase):
    """Des dizaines de messages d'affilée : aucun ne doit se perdre."""
    @staticmethod
    def response(status, body=None):
        r = requests.Response()
        r.status_code, r._content = status, json.dumps(body or {}).encode()
        return r

    def send(self, text, *responses):
        with mock.patch.object(notify.requests, "post", side_effect=list(responses)) as post, \
                mock.patch.object(notify.time, "sleep") as sleep:
            notify.send_telegram(text)
        return [c[1]["json"] for c in post.call_args_list], [c[0][0] for c in sleep.call_args_list]

    def test_long_message_is_split_without_loss(self):
        lines = [f"{i}. [Offre {i}](https://exemple.com/{'x' * 80}/{i})" for i in range(200)]
        sent, _ = self.send("\n".join(lines), *[self.response(200) for _ in range(20)])
        self.assertGreater(len(sent), 3)
        self.assertEqual("\n".join(p["text"] for p in sent).split("\n"), lines)
        self.assertTrue(all(len(p["text"]) <= 4096 for p in sent))

    def test_waits_when_telegram_asks(self):
        sent, slept = self.send("x", self.response(429, {"parameters": {"retry_after": 7}}), self.response(502), self.response(200))
        self.assertEqual((len(sent), slept), (3, [8, 6]))

    def test_refused_formatting_is_sent_as_plain_text(self):
        sent, _ = self.send("a_b", self.response(400), self.response(200))
        self.assertEqual(["parse_mode" in p for p in sent], [False, False])   # même dictionnaire, modifié
        self.assertEqual(len(sent), 2)

    def test_gives_up_on_a_real_refusal(self):
        with self.assertRaises(requests.RequestException):
            self.send("x", self.response(403))


class NightlyRun(Base):
    """Le run complet : ordre des dépenses et message envoyé."""
    def run_daily(self, cfg, http, *args):
        self.sent = []
        with mock.patch.object(sys, "argv", ["bot", *args]), mock.patch.object(daily, "load_config", return_value=cfg), \
                mock.patch.object(daily, "Http", return_value=http), mock.patch.object(commands, "process_updates"), \
                mock.patch.object(daily, "send_telegram", side_effect=self.sent.append), \
                mock.patch("collect.configure"):
            daily.main(daily.parse_args())
        return self.sent[0] if self.sent else ""

    def follow(self, name, added_by="telegram", hit=None, read=None, locate=None, added=0):
        c = store.new_company(f"https://{name.lower()}.com/c", name, added_by)
        c["added_at"] = ago(added)
        c["stats"].update(last_hit_at=hit and ago(hit), last_new_at=hit and ago(hit))
        if read:
            c["ai_read"] = ago(read)
        if locate:
            c["ai_locate"] = {"date": ago(locate), "found": False}
        store.mutate(lambda cs: cs.append(c))

    def test_order_of_spending(self):
        log = []
        self.follow("Quiet", read=2, locate=3, added=60)
        self.follow("Useful", hit=1, read=1, locate=3)
        self.follow("Fresh")
        pages = {f"https://{n}.com/c": "<html/>" for n in ("quiet", "useful", "fresh")}
        self.locate.side_effect = spend(0.1, lambda n, *a, **k: log.append(f"API {n}") or Located(cost=0.1, error="introuvable"))
        self.search.side_effect = spend(0.3, lambda *a: log.append("élargir") or ([], 0.3, None))
        with mock.patch("collect.ai_fallback.query",
                        side_effect=spend(0.2, lambda n, *a: log.append(f"lire {n}") or ([], 0.2, None))):
            self.run_daily(config(), FakeHttp(text=pages))
        self.assertEqual(log, ["API Fresh", "lire Useful", "lire Fresh", "élargir"])   # Quiet : pas son tour

    def test_useful_company_read_before_widening_when_budget_is_short(self):
        self.follow("Quiet", read=2, locate=3, added=60)
        self.follow("Useful", hit=1, read=1, locate=3)
        cfg = config()
        cfg["pipeline"].update(budget_collect_usd=0.4, budget_discovery_usd=0)
        with mock.patch("collect.ai_fallback.query", side_effect=spend(0.25, lambda *a: (
                [Job("Data Engineer", "https://useful/1", location="Paris", score=0.9)], 0.25, None))) as read:
            msg = self.run_daily(cfg, FakeHttp(text={"https://quiet.com/c": "<html/>", "https://useful.com/c": "<html/>"}))
        self.assertEqual([c[0][0] for c in read.call_args_list], ["Useful"])
        self.search.assert_not_called()
        self.assertIn("useful/1", msg)
        self.assertNotIn("Quiet", msg)                           # attente normale : pas d'alerte
        self.assertEqual(sorted(self.names()), ["Quiet", "Useful"])

    def test_budgets_are_separate(self):
        self.follow("Lente", hit=1, read=1, locate=3)
        page = FakeHttp(text={"https://lente.com/c": "<html/>"})

        def night(collect, discovery):
            cfg = config()
            cfg["pipeline"].update(budget_collect_usd=collect, budget_discovery_usd=discovery)
            store.mutate(lambda cs: [c.update(ai_read=ago(1)) for c in cs])
            self.search.reset_mock()
            with mock.patch("collect.ai_fallback.query", side_effect=spend(0.25, ([], 0.25, None))) as read:
                msg = self.run_daily(cfg, page)
            return read.call_count, self.search.call_count, msg
        self.search.side_effect = spend(0.3, ([], 0.3, None))
        read, searched, msg = night(0.25, 1.0)                   # le premier épuisé, le second intact
        self.assertEqual((read, searched), (1, 1))
        self.assertIn("offres et accès gratuits $0.25 sur $0.25 · nouvelles entreprises $0.30 sur $1.00", msg)
        self.assertEqual(night(0, 1.0)[:2], (0, 1))
        self.assertEqual(night(1.0, 0)[:2], (1, 0))

    def test_interrupted_work_resumes_the_next_nights(self):
        names = [f"Boite{i}" for i in range(5)]
        for n in names:
            self.follow(n)
        http = FakeHttp(text={f"https://{n.lower()}.com/c": "<html/>" for n in names})
        cfg, searched, read = config(auto=False), [], []
        cfg["pipeline"]["budget_collect_usd"] = 0.5
        self.locate.side_effect = spend(0.15, lambda n, *a, **k: searched.append(n) or Located(cost=0.15, error="introuvable"))
        # comme la vraie recherche : pas lancée si le reste ne la couvre pas
        paid = self.locate.side_effect
        self.locate.side_effect = lambda *a, **k: paid(*a, **k) if claude_query.can_afford(0.15) else Located(attempted=False)
        per_night = []
        with mock.patch("collect.ai_fallback.query", side_effect=spend(0.25, lambda n, *a: read.append(n) or ([], 0.25, None))):
            for _ in range(5):
                before = len(searched), len(read)
                self.run_daily(cfg, http)
                per_night.append((len(searched) - before[0], len(read) - before[1]))
        self.assertEqual(sorted(searched), names)                # chaque accès cherché une seule fois
        self.assertEqual(sorted(read), names)                    # et chaque page lue, à son tour
        self.assertEqual(per_night, [(3, 0), (2, 1), (0, 2), (0, 2), (0, 0)])

    def test_postponed_reading_goes_first_the_next_night(self):
        for n in ("Active1", "Active2", "Active3"):              # donnent des offres : à relire chaque nuit
            self.follow(n, hit=1, read=1, locate=3)
        self.follow("Calme", added_by="auto", hit=20, read=9, locate=3)
        names = ("active1", "active2", "active3", "calme")
        http = FakeHttp(text={f"https://{n}.com/c": "<html/>" for n in names})
        cfg, nights, start = config(auto=False), [], date.today()
        cfg["pipeline"]["budget_collect_usd"] = 0.5              # deux lectures par nuit

        class Day(date):
            now = start

            @classmethod
            def today(cls):
                return cls.now
        with mock.patch.object(store, "date", Day), mock.patch.object(service, "date", Day), \
                mock.patch("collect.ai_fallback.query", side_effect=spend(0.25, lambda n, *a: nights[-1].append(n) or (
                    [Job("Data Engineer", f"https://{n}/{Day.now}", location="Paris", score=0.9)], 0.25, None))):
            for n in range(4):
                Day.now = start + timedelta(days=n)
                nights.append([])
                self.run_daily(cfg, http)
        self.assertEqual(nights[:2], [["Active1", "Active2"], ["Active3", "Calme"]])
        self.assertEqual(sorted(nights[2]), ["Active1", "Active2"])

    def test_own_companies_read_first_then_oldest_reading(self):
        log = []
        self.follow("Auto1", added_by="auto", hit=1, read=1, locate=3)
        self.follow("Auto2", added_by="auto", hit=1, read=2, locate=3)
        self.follow("Mienne", hit=1, read=1, locate=3)
        with mock.patch("collect.ai_fallback.query", side_effect=lambda n, *a: log.append(n) or ([], 0.1, None)):
            self.run_daily(config(), FakeHttp(text={f"https://{n}.com/c": "<html/>" for n in ("auto1", "auto2", "mienne")}))
        self.assertEqual(log, ["Mienne", "Auto2", "Auto1"])
        self.assertEqual(len(self.names()), 3)

    def test_digest_announces_added_and_expired(self):
        self.catalog = [row("Acme")]
        self.follow("Muette", added_by="auto", added=31)
        self.follow("Mienne", added=400)
        http = FakeHttp(json=greenhouse("acme", GOOD), text={})
        cfg = config()
        cfg["collect"]["ai_fallback_enabled"] = cfg["collect"]["ai_locate_enabled"] = False
        pages = {"https://muette.com/c": "<html/>", "https://mienne.com/c": "<html/>"}
        http.text = pages
        msg = self.run_daily(cfg, http)
        self.assertIn("1 entreprise(s) ajoutée(s), gratuite(s), dont 1 avec une offre pour toi : Acme (1)", msg)
        self.assertIn("https://g/acme/0", msg)                   # ses offres arrivent dès ce soir
        self.assertIn("depuis longtemps : Muette", msg)
        self.assertEqual(self.names(), ["Mienne", "Acme"])
        self.assertEqual(self.statuses()["Muette"], "expired")

    def test_every_offer_is_sent_the_same_night_own_companies_first(self):
        many = [("Data Engineer", "Paris")] * 60
        self.catalog = [row("Acme"), row("Bravo")]
        self.follow("Mienne")
        pages = {**greenhouse("acme", *many), **greenhouse("bravo", *many), **greenhouse("mienne", *many)}
        cfg = build({"pipeline": {"max_results_per_run": 30, "max_results_per_source": 5}, "profile": config()["profile"],
                     "location": config()["location"], "collect": {"learning_enabled": False}})      # anciens plafonds ignorés
        http = FakeHttp(json=pages, text={"https://mienne.com/c": '<a href="https://boards.greenhouse.io/mienne">x</a>'})
        msg = self.run_daily(cfg, http, "--no-ai")
        self.assertIn("Job Alert — 180 nouvelle(s)", msg)
        self.assertEqual(msg.count("https://g/"), 180)
        self.assertIn("60. [Data Engineer — Mienne", msg)
        self.assertIn("61. [Data Engineer — Acme", msg.replace("Bravo", "Acme"))
        self.assertIn("Job Alert — 0 nouvelle(s)", self.run_daily(cfg, http, "--no-ai"))

    def test_unreadable_companies_of_the_bot_are_only_counted(self):
        self.follow("Cassee", added_by="auto")
        msg = self.run_daily(config(), FakeHttp(), "--no-ai")
        self.assertIn("1 entreprise(s) vérifiée(s), dont 1 illisible(s)", msg)
        self.assertNotIn("Cassee", msg)

    def test_paid_company_is_read_less_often_when_it_gives_nothing_new(self):
        self.follow("Payante")
        http = FakeHttp(text={"https://payante.com/c": "<html/>"})
        offer = Job("Data Engineer", "https://payante.com/1", location="Paris", score=0.9)
        start, nights, sent = date.today(), [], []

        class Day(date):
            now = start

            @classmethod
            def today(cls):
                return cls.now
        with mock.patch("collect.ai_fallback.query", return_value=([offer], 0.1, None)) as query, \
                mock.patch.object(store, "date", Day), mock.patch.object(service, "date", Day), \
                mock.patch.object(service.ai_locate, "due", return_value=False):
            for n in range(36):
                Day.now, before = start + timedelta(days=n), query.call_count
                msg = self.run_daily(config(auto=False), http)
                nights += [n] if query.call_count > before else []
                sent += [n] if "1. [Data Engineer" in msg else []
                self.assertEqual("💤 1 payante(s)" in msg, query.call_count == before, n)
                self.assertNotIn("⚠️", msg)
        self.assertEqual(sent, [0])                              # la même offre n'est envoyée qu'une fois
        self.assertEqual(nights, [0, 1, 2, 3, 4, 5, 6, 9, 12, 19, 26, 33])
        [c] = store.load_companies({})
        self.assertEqual((c["stats"]["last_status"], c["stats"]["jobs_relevant"]), ("ok", 1))    # /list : dernier bilan

    def test_dry_run_does_not_widen(self):
        self.catalog = [row("Acme")]
        with mock.patch("builtins.print"):
            self.run_daily(config(), FakeHttp(json=greenhouse("acme", GOOD)), "--dry-run")
        self.assertEqual((self.names(), self.statuses()), ([], {}))

    def test_single_company_run_does_not_widen(self):
        self.catalog = [row("Acme")]
        self.follow("Mienne")
        cfg = config()
        cfg["collect"]["ai_fallback_enabled"] = cfg["collect"]["ai_locate_enabled"] = False
        self.run_daily(cfg, FakeHttp(json=greenhouse("acme", GOOD), text={"https://mienne.com/c": "<html/>"}), "--only", "Mienne")
        self.assertEqual(self.names(), ["Mienne"])

    def test_widening_failure_still_sends_digest(self):
        with mock.patch.object(daily, "widen", side_effect=requests.RequestException("boom")), self.assertLogs(level="ERROR"):
            self.assertIn("boom", self.run_daily(config(), FakeHttp()))


if __name__ == "__main__":
    unittest.main()
