"""Reprise d'une nuit sur l'autre : des semaines de runs complets, avec un faux `claude`
et une date qui avance. Rien ne doit être perdu, payé deux fois ni oublié dans la file."""
import collections
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

from collect import ai_locate
from collect.ats import FetchError
from core import claude_query, company_store as store, leads_store as leads
from core.config import build
from core.models import Job
from pipeline import daily, service
from pipeline.service import SiteOutcome
from telegram_bot import commands
from tests.fakes import FakeHttp

START = date(2026, 1, 1)
COST = {"accès": 0.15, "lecture": 0.25, "web": 0.30}       # au plus cher
Call = collections.namedtuple("Call", "night kind name")


class Page(dict):
    """Toutes les pages carrières existent, sans API reconnaissable."""
    def get(self, url, default=None):
        return "<html/>" if url.endswith("/jobs") else default


class Resume(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(claude_query.start_run)
        d, self.night, self.calls, self.sent, self.usage = tmp.name, 0, [], [], []
        test = self

        class Day(date):
            @classmethod
            def today(cls):
                return START + timedelta(days=test.night)
        for p in [mock.patch.multiple(store, DATA_DIR=d, JSON_PATH=os.path.join(d, "c.json"),
                                      LOCK_PATH=os.path.join(d, ".lock")),
                  mock.patch("core.seen_jobs.CSV_PATH", os.path.join(d, "seen.csv")),
                  mock.patch("pipeline.widen.catalog", return_value=[]), mock.patch("collect.configure"),
                  mock.patch("pipeline.widen.ats.find_by_name", return_value=None),
                  mock.patch.object(commands, "process_updates"),
                  mock.patch.object(claude_query.subprocess, "run", side_effect=self.claude),
                  mock.patch.object(service, "check_jobsites", side_effect=lambda *a: self.jobsites())] + [
                mock.patch.object(m, "date", Day) for n, m in list(sys.modules.items())
                if n.split(".")[0] in ("core", "collect", "pipeline", "discovery", "telegram_bot")
                and getattr(m, "date", None) is date]:
            p.start()
            self.addCleanup(p.stop)
        self.http = FakeHttp(text=Page(any="page"))
        self.employers = 0                      # nouveaux employeurs vus chaque nuit sur LinkedIn
        self.active = set()                     # entreprises qui publient une offre chaque nuit
        self.cfg = build({"profile": {"keywords": ["data engineer"]}, "location": {"cities": ["Paris"]},
                          "collect": {"learning_enabled": False}})

    def jobsites(self):
        names = [f"Vue{self.night}x{i}" for i in range(self.employers)]
        return [SiteOutcome("linkedin", "LinkedIn", relevant=[
            Job("Data Engineer", f"https://l/{n}", location="Paris", company=n, score=1.0) for n in names])] if names else []

    def claude(self, cmd, **kw):
        prompt = cmd[cmd.index("-p") + 1]
        name = (re.search("« (.+?) »", prompt) or [None, ""])[1]
        if "tableau d'offres" in prompt:
            kind, reply = "accès", {"job_board_urls": [f"https://{name.lower()}.com/jobs"]}
        elif "page carrières de" in prompt:
            # une active publie chaque nuit un NOUVEAU poste
            kind, reply = "lecture", [{"title": f"Data Engineer {self.night if name in self.active else ''}".strip(),
                                       "location": "Paris", "score": 1, "url": f"https://{name}/{self.night}"}
                                      ] if name in self.active or name.startswith("Vue") else []
        else:
            kind, reply, name = "web", [], ""
        self.calls.append(Call(self.night, kind, name))
        return mock.Mock(stdout=json.dumps({"total_cost_usd": COST[kind], "result": json.dumps(reply)}))

    def follow(self, *names):
        store.mutate(lambda cs: cs.extend(store.new_company(f"https://{n.lower()}.com/jobs", n, "telegram") for n in names))

    def run_night(self, send=None):
        with mock.patch.object(sys, "argv", ["bot"]), mock.patch.object(daily, "load_config", return_value=self.cfg), \
                mock.patch.object(daily, "Http", return_value=self.http), \
                mock.patch.object(daily, "send_telegram", side_effect=send or self.sent.append):
            daily.main(daily.parse_args())

    def run_nights(self, n):
        for _ in range(n):
            self.run_night()
            self.usage.append(claude_query.run_usage()["budgets"])
            self.night += 1

    def nights(self, kind, name):
        return [c.night for c in self.calls if (c.kind, c.name) == (kind, name)]

    def test_months_of_nights_with_more_work_than_budget(self):
        names = [f"Suivie{i:02}" for i in range(20)]
        self.active = set(names[:10])                            # 10 à relire chaque nuit, 8 lectures possibles
        self.follow(*names)
        self.run_nights(100)
        for usage in self.usage:                                 # chaque budget tenu, chaque nuit
            for spent, cap in usage.values():
                self.assertLessEqual(spent, cap + 1e-9)
        for n in names:
            first, second = self.nights("accès", n)              # un essai, un seul nouvel essai, puis abandon
            self.assertGreaterEqual(second - first, 30)
            read = [-1] + self.nights("lecture", n) + [100]
            waits = [b - a for a, b in zip(read[1:], read[2:])]
            # au pire quelques nuits après son tour (chaque nuit, ou chaque semaine)
            self.assertLessEqual(max(waits), 4 if n in self.active else 12, (n, waits))
            self.assertLessEqual(read[1], 5, n)
        self.assertEqual(len(store.load_companies({})), 20)

    def test_new_companies_queue_moves_forward(self):
        self.employers = 20                                      # bien plus que le budget n'en couvre
        self.run_nights(25)
        done = [c.name for c in self.calls if c.kind == "accès"]
        self.assertEqual(max(collections.Counter(done).values()), 1)             # aucune recherche payée deux fois
        read = [c.name for c in self.calls if c.kind == "lecture"]
        first_read = list(dict.fromkeys(read))
        order = {n: i for i, n in enumerate(done)}
        self.assertEqual(first_read, sorted(first_read, key=order.get))          # première arrivée, première lue
        for night in range(2, 25):                                               # et la file avance chaque nuit
            self.assertTrue([c for c in self.calls if c.night == night and c.kind == "lecture"], night)
        self.assertGreater(len(store.load_companies({})), 20)
        seen = [f"Vue{n}x{i}" for n in range(25) for i in range(20)]
        self.assertEqual(done, sorted(done, key=seen.index))                     # recherches : même règle
        tries = [l["ai_locate"]["tries"] for l in leads.load() if l["name"] in done]
        self.assertEqual(set(tries), {1})                                        # essais comptés pour plus tard

    def test_interrupted_night_is_not_paid_twice(self):
        self.follow("Uno", "Dos")
        real, count = self.claude, []

        def cut(cmd, **kw):
            count.append(1)
            if len(count) == 3:                                  # coupure pendant la première lecture
                raise KeyboardInterrupt
            return real(cmd, **kw)
        with mock.patch.object(claude_query.subprocess, "run", side_effect=cut), self.assertRaises(KeyboardInterrupt):
            self.run_night()
        self.assertEqual(self.sent, [])
        self.night = 1
        self.run_night()
        self.assertEqual([c.name for c in self.calls if c.kind == "accès"], ["Uno", "Dos"])
        self.assertEqual([c.name for c in self.calls if c.kind == "lecture"], ["Uno", "Dos"])

    def test_failed_message_is_sent_again_the_next_night(self):
        self.follow("Active")
        self.active = {"Active"}
        store.mutate(lambda cs: cs[0].update(added_at=(START - timedelta(days=90)).isoformat()))
        with self.assertRaises(RuntimeError):
            self.run_night(send=mock.Mock(side_effect=RuntimeError("Telegram en panne")))
        [c] = store.load_companies({})
        c["stats"]["last_new_at"] = None                         # même si son tour était dans une semaine
        self.assertTrue(service.reading_due(c))
        self.active, self.night = {"Active"}, 1
        self.run_night()
        self.assertIn("1. [Data Engineer 1 — Active", self.sent[0])

    def test_offer_whose_link_changes_is_sent_once(self):
        """Page lue par l'IA (lien différent à chaque lecture), qui devient ensuite gratuite."""
        self.follow("Uno")
        real, api = self.claude, {}

        def claude(cmd, **kw):
            reply = real(cmd, **kw)
            if self.calls[-1].kind == "lecture":
                offer = {"title": "Data Engineer", "location": "Paris", "score": 1, "url": f"https://uno.com/jobs/a?v={self.night}"}
                reply.stdout = json.dumps({"total_cost_usd": 0.25, "result": json.dumps([offer])})
            return reply
        with mock.patch.object(claude_query.subprocess, "run", side_effect=claude):
            self.run_nights(20)
            read = self.nights("lecture", "Uno")
            job = {"title": "Data Engineer (H/F)", "location": {"name": "Paris, France"}, "absolute_url": "https://g/1"}
            api["https://boards-api.greenhouse.io/v1/boards/uno/jobs"] = {"jobs": [job]}
            self.http = FakeHttp(json=api, text={"https://uno.com/jobs": '<a href="https://boards.greenhouse.io/uno">x</a>'})
            self.run_nights(2)
            self.assertEqual(store.load_companies({})[0]["ats"]["type"], "greenhouse")
            api["https://boards-api.greenhouse.io/v1/boards/uno/jobs"]["jobs"].append({**job, "absolute_url": "https://g/2"})
            self.run_nights(2)
        self.assertEqual([i for i, m in enumerate(self.sent) if "[Data Engineer" in m], [0, 22])   # l'offre, puis un vrai second poste
        self.assertEqual(read, [0, 1, 2, 3, 4, 5, 6, 9, 12, 19])     # un simple changement de lien ne relance pas les lectures

    def test_position_reopened_after_an_absence_is_sent(self):
        self.follow("Uno")
        board = "https://boards-api.greenhouse.io/v1/boards/uno/jobs"
        job = lambda n: {"title": "Data Engineer", "location": {"name": "Paris"}, "absolute_url": f"https://g/{n}"}
        other = {**job(0), "title": "Cook"}
        api = {board: {"jobs": [other]}}
        self.http = FakeHttp(json=api, text={"https://uno.com/jobs": '<a href="https://boards.greenhouse.io/uno">x</a>'})

        def nights(n, *jobs):
            api[board] = {"jobs": [other, *jobs]} if jobs != ("panne",) else FetchError("HTTP 503", True)
            self.run_nights(n)
        nights(70, job(1))                                       # nuits 0 à 69
        nights(5, job(2))                                        # lien changé après 70 jours en ligne : même offre
        nights(6)                                                # retirée 6 jours…
        nights(3, job(3))                                        # … et remise en ligne : même offre
        nights(10, "panne")                                      # site en panne : ne compte pas comme un retrait
        nights(3, job(4))
        nights(7)                                                # retirée 7 jours (nuits 97 à 103)
        nights(3, job(5))                                        # nouveau poste
        self.assertEqual([i for i, m in enumerate(self.sent) if "[Data Engineer" in m], [0, 104])

    def test_offer_missing_from_a_partial_list_is_not_a_withdrawal(self):
        """Offre sortie des premières pages d'une liste HTML, puis API trouvée, avec d'autres liens."""
        self.follow("Uno")
        self.cfg["collect"]["ai_locate_enabled"] = False
        url, others = "https://uno.com/jobs", ["Sales Manager", "Account Executive", "Legal Counsel", "Office Manager",
                                               "Sales Engineer", "Finance Analyst"]

        def page(*titles):
            return "".join(f'<a href="/jobs/{t.lower().replace(" ", "-")}-{len(t)}1234">{t}</a>' for t in titles)
        text = {url: page("Data Engineer", *others)}
        self.http = FakeHttp(text=text)
        self.run_nights(1)
        text[url] = page(*others)
        self.run_nights(20)
        self.assertEqual(store.load_companies({})[0]["ats"]["type"], "htmllist")
        job = {"title": "Data Engineer", "location": {"name": "Paris"}, "absolute_url": "https://g/1"}
        self.http = FakeHttp(json={"https://boards-api.greenhouse.io/v1/boards/uno/jobs": {"jobs": [job]}},
                             text={url: '<a href="https://boards.greenhouse.io/uno">x</a>'})
        store.mutate(lambda cs: cs[0].update(ats=None))
        self.run_nights(2)
        self.assertEqual(store.load_companies({})[0]["ats"]["type"], "greenhouse")
        self.assertEqual([i for i, m in enumerate(self.sent) if "[Data Engineer" in m], [0])

    def test_search_tries_are_configurable(self):
        for retries, days, expected in ((1, 30, [0, 30]), (0, 30, [0]), (2, 10, [0, 10, 20]), (None, 25, [0, 25, 50, 75])):
            self.calls, self.night = [], 0
            store.mutate(lambda cs: cs.clear())
            self.follow("Uno")
            self.cfg["collect"].update(ai_locate_retries=retries, ai_locate_retry_days=days)
            self.run_nights(80)
            self.assertEqual(self.nights("accès", "Uno"), expected)

    def test_tries_survive_a_discarded_company(self):
        done = {"date": "2025-01-01", "found": False, "tries": 2, "urls": []}
        leads.remember("Vue0x0", "https://vue0x0.com/jobs", leads.EXPIRED, done)
        self.night = 91                                          # réessayée après 90 jours…
        with mock.patch.object(self, "jobsites", return_value=[SiteOutcome("linkedin", "LinkedIn", relevant=[
                Job("Data Engineer", "https://l/1", location="Paris", company="Vue0x0", score=1.0)])]):
            self.run_night()
        self.assertEqual(self.nights("accès", "Vue0x0"), [])     # … sans repayer une recherche abandonnée

    def test_found_address_resets_the_count(self):
        company = {"ai_locate": {"date": "2025-01-01", "found": False, "tries": 2}}
        self.assertFalse(ai_locate.due(company, self.cfg))
        loc = ai_locate.Located(board=mock.Mock())
        self.assertEqual(ai_locate.stamp(loc, company, kept=True)["tries"], 0)
        self.assertEqual(ai_locate.stamp(loc, company, kept=False)["tries"], 3)
        self.assertTrue(ai_locate.due({"ai_locate": {"date": "2025-01-01", "found": False}}, self.cfg))    # ancienne fiche


if __name__ == "__main__":
    unittest.main()
