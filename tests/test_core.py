import os
import tempfile
import unittest
from unittest import mock

from collect import ai_fallback, ats
from collect.ats import FetchError, Job
from collect.tracker import CheckResult, check_company
from core import company_store as store
from core.config import ConfigError, build
from match import filter_jobs, in_zone, keyword_score, location_ok
from pipeline import service
from telegram_bot import commands as telegram_bot
from tests.fakes import FakeHttp

CFG = build({
    "profile": {"keywords": ["data-engineering", "machine learning"], "exclude_keywords": ["intern", "director"]},
    "location": {"countries": ["Canada"], "cities": ["Ottawa", "Kanata"], "remote_ok": True},
    "match": {"strictness": 0.7},
    "collect": {"ai_fallback_enabled": False, "learning_enabled": False, "ai_fallback_budget_usd": 0.1,
                "ai_locate_enabled": False},
    "ai": {"timeout_seconds": 5, "model": "m"},
})


class Matcher(unittest.TestCase):
    def test_r_and_d_is_one_word(self):
        score = lambda title: keyword_score(Job(title, "u"), ["R&D"])
        self.assertEqual([score(t) for t in ("R&D Engineer", "Head of R & D", "Registered Nurse - Emergency Department")],
                         [1.0, 1.0, 0.0])

    def test_keyword_normalisation_and_score(self):
        self.assertEqual(keyword_score(Job("Data Engineering Engineer", "u"), CFG["profile"]["keywords"]), 1.0)
        self.assertEqual(keyword_score(Job("Analyst", "u", description="work on Machine Learning"), CFG["profile"]["keywords"]), 0.6)
        self.assertAlmostEqual(keyword_score(Job("Machine Engineer", "u"), CFG["profile"]["keywords"]), 0.5)  # 1 mot sur 2
        self.assertAlmostEqual(keyword_score(Job("Cloud Security Project Manager", "u"), ["cloud security engineer"]), 2 / 3, places=2)
        self.assertEqual(keyword_score(Job("Risk Analysis Engineering", "u"), ["risk analysis engineer"]), 1.0)  # préfixe de mot
        self.assertEqual(keyword_score(Job("Cook", "u"), CFG["profile"]["keywords"]), 0.0)
        self.assertEqual(keyword_score(Job("Anything", "u"), []), 1.0)

    def test_location(self):
        loc = CFG["location"]
        self.assertTrue(location_ok(Job("t", "u", location="Ottawa, ON"), loc))
        self.assertTrue(location_ok(Job("t", "u", location="Remote - Canada"), loc))
        self.assertTrue(location_ok(Job("t", "u", location="Vancouver", remote=True), loc))
        self.assertFalse(location_ok(Job("t", "u", location="Vancouver, BC"), loc))
        self.assertTrue(location_ok(Job("t", "u"), loc))
        self.assertFalse(location_ok(Job("t", "u"), loc, keep_unknown=False))

    def test_remote_reserved_to_another_country(self):
        """« Remote - US » n'est pas pour toi si tu cherches en France ; dans le doute, l'offre est gardée."""
        loc = {"countries": ["France"], "cities": ["Paris"], "remote_ok": True}
        for place, ok in (("Remote", True), ("", True), ("Remote - France", True), ("Remote, Global", True), ("Remote - EMEA", True),
                          ("Remote - Europe", True), ("Paris, London", True), ("Remote - Lyon", True), ("Remote (UK or France)", True),
                          ("Remote - Trifouilly", True), ("VAL DE MARNE", True), ("Paris, TX or Remote US", True),
                          ("Remote - US", False), ("US-Remote", False), ("Remote, United States", False), ("Remote - Americas", False),
                          ("San Francisco, CA", False), ("Remote - TX", False), ("Plano TX 75024", False), ("Remote - Québec", False),
                          ("Remote (US), Remote (Canada)", False), ("Berlin", False), ("Remote - U.K.", False)):
            self.assertEqual(location_ok(Job("t", "u", location=place, remote=True), loc), ok, place)
        self.assertFalse(location_ok(Job("t", "u", location="Marseille, France"), loc))           # pas en télétravail
        self.assertTrue(location_ok(Job("t", "u", location="Remote - US"), {**loc, "countries": []}))
        self.assertTrue(location_ok(Job("t", "u", location="Remote - US"), {**loc, "countries": ["Wakanda"]}))
        canada = {"countries": ["Canada"], "cities": ["Ottawa"], "remote_ok": True}
        for place, ok in (("Remote - CA", True), ("Canada - Remote (ON, BC Only)", True), ("Remote US & Canada", True),
                          ("Remote - North America", True), ("San Francisco, CA, Remote", False), ("Santa Fe, New Mexico, Remote", False)):
            self.assertEqual(location_ok(Job("t", "u", location=place), canada), ok, place)

    def test_remote_only_offers_can_be_refused(self):
        cfg = build({"location": {"countries": ["France"], "cities": ["Paris"], "remote_ok": False}})
        jobs = [Job(t, f"u{i}", location=place, remote=remote, score=1) for i, (t, place, remote) in enumerate((
            ("bureau", "Paris, France", False), ("hybride", "Paris (Hybrid)", None), ("au choix", "Paris or Remote", None),
            ("inconnu", "", None), ("distance", "Remote - France", None), ("site", "Paris", True), ("vague", "Remote", None),
            ("linkedin", "Paris (À distance)", True)))]
        kept = ["bureau", "hybride", "au choix", "inconnu"]
        for source in ({}, {"trust_location": True}, {"prefiltered": True}):         # entreprise, LinkedIn / Indeed, IA
            self.assertEqual([j.title for j in filter_jobs(jobs, cfg, **source)], kept, source)
        self.assertIn("exclure les postes entièrement en télétravail", ai_fallback.build_prompt("A", "https://a", cfg))
        cfg["location"]["remote_ok"] = True
        self.assertEqual(len(filter_jobs(jobs, cfg)), len(jobs))
        self.assertNotIn("exclure les postes entièrement", ai_fallback.build_prompt("A", "https://a", cfg))
        self.assertFalse(location_ok(Job("t", "u", location="Remote - France"), {"countries": ["France"], "remote_ok": False}))

    def test_countries_without_any_city(self):
        loc = {"countries": ["France"], "cities": [], "remote_ok": False}
        self.assertEqual([location_ok(Job("t", "u", location=p), loc) for p in ("Marseille", "Pau", "Austin, TX")], [True, True, False])
        self.assertTrue(location_ok(Job("t", "u", location="Austin, TX"), {"countries": [], "cities": []}))

    def test_remote_abroad_read_by_ai(self):
        cfg = build({"location": {"countries": ["France"], "cities": ["Paris"], "remote_ok": True}})
        jobs = [Job("t", f"u{i}", location=p, score=0.9) for i, p in enumerate(("Puteaux", "Remote - US", "Remote"))]
        self.assertEqual([j.location for j in filter_jobs(jobs, cfg, prefiltered=True)], ["Puteaux", "Remote"])
        self.assertIn("télétravail explicite ouvert aux habitants de ces pays (France)", ai_fallback.build_prompt("A", "https://a", cfg))

    def test_accents_do_not_matter(self):
        for city, place in (("Montréal", "Montreal, QC"), ("Montreal", "Montréal, QC"), ("Orléans", "ORLEANS")):
            self.assertTrue(location_ok(Job("t", "u", location=place), {"cities": [city]}), (city, place))
        self.assertEqual(keyword_score(Job("Ingenieur systemes", "u"), ["ingénieur systèmes"]), 1.0)
        self.assertTrue(in_zone(Job("t", "u", location="Quebec, Canada"), {"cities": ["Québec"]}))

    def test_filter(self):
        jobs = [Job("Machine Learning Engineer", "u1", location="Kanata"),
                Job("Machine Learning Intern", "u2", location="Ottawa"),       # exclu
                Job("Machine Learning Engineer", "u3", location="Calgary"),     # hors zone
                Job("Analyst", "u4", location="Ottawa", description="data-engineering"),  # 0.6 < 0.7
                Job("Machine Learning Engineer", "", location="Ottawa")]       # sans URL
        self.assertEqual([j.url for j in filter_jobs(jobs, CFG)], ["u1"])
        CFG2 = {**CFG, "match": {**CFG["match"], "strictness": 0.5}}
        self.assertEqual([j.url for j in filter_jobs(jobs, CFG2)], ["u1", "u4"])
        CFG3 = {**CFG, "match": {**CFG["match"], "strictness": 0.55}}  # u4 : 0.6 en description
        self.assertEqual([j.url for j in filter_jobs(jobs, CFG3)], ["u1", "u4"])

    def test_prefiltered_ai(self):
        jobs = [Job("Whatever", "u1", score=0.9), Job("Low", "u2", score=0.3), Job("Director X", "u3", score=0.9)]
        self.assertEqual([j.url for j in filter_jobs(jobs, CFG, prefiltered=True)], ["u1"])


class StoreFixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        for p in (mock.patch.multiple(store, DATA_DIR=d, JSON_PATH=os.path.join(d, "c.json"),
                                      LOCK_PATH=os.path.join(d, ".lock")),
                  mock.patch.object(telegram_bot, "OFFSET_PATH", os.path.join(d, "offset.json"))):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)


class Store(StoreFixture, unittest.TestCase):

    def test_normalize_and_names(self):
        self.assertEqual(store.normalize_url("HTTPS://Careers.Acme.com/Jobs/#x"), "https://careers.acme.com/Jobs")
        self.assertEqual(store.default_name("https://careers.acme-corp.com/jobs"), "Acme Corp")
        self.assertEqual(store.default_name("https://boards.greenhouse.io/acme-inc/jobs/1"), "Acme Inc")
        self.assertEqual(store.default_name("https://kinectrics.wd3.myworkdayjobs.com/en-US/Careers"), "Kinectrics")

    def test_seed_add_dedupe_remove_find(self):
        cfg = {"companies": [{"name": "A", "url": "https://a.com/careers/"}]}
        cs = store.load_companies(cfg)
        self.assertEqual([c["name"] for c in cs], ["A"])
        # le seed n'est plus relu une fois la base créée
        self.assertEqual(len(store.load_companies({"companies": []})), 1)
        _, created = store.mutate(lambda l: store.add_company(l, "https://A.com/careers", None, "telegram"))
        self.assertFalse(created)
        store.mutate(lambda l: store.add_company(l, "https://b.com", "B", "telegram"))
        cs = store.load_companies()
        self.assertEqual(store.find(cs, "2")["name"], "B")
        self.assertEqual(store.find(cs, "a")["name"], "A")
        self.assertEqual(store.find(cs, "https://b.com/")["name"], "B")
        self.assertEqual(store.mutate(lambda l: store.remove_company(l, "B"))["name"], "B")
        self.assertEqual(len(store.load_companies()), 1)

    def test_record_check_error_counter(self):
        c = store.new_company("https://a.com")
        store.record_check(c, "error", "x", 0, 0, {"type": "lever", "params": {}})
        store.record_check(c, "error", "x", 0, 0, None)
        self.assertEqual(c["stats"]["consecutive_errors"], 2)
        store.record_check(c, "ok", None, 10, 2, {"type": "lever", "params": {}})
        self.assertEqual((c["stats"]["consecutive_errors"], c["stats"]["jobs_relevant"]), (0, 2))


GH = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
GH_JOBS = {"jobs": [{"title": "Machine Learning Engineer", "absolute_url": "https://g/1", "location": {"name": "Ottawa"}}]}


class Tracker(unittest.TestCase):
    def company(self, **kw):
        c = store.new_company("https://boards.greenhouse.io/acme")
        c.update(kw)
        return c

    def test_detect_then_fetch(self):
        r = check_company(self.company(), FakeHttp(json={GH: GH_JOBS}))
        self.assertEqual((r.status, len(r.jobs), r.board["type"]), ("ok", 1, "greenhouse"))

    def test_cached_board_skips_detection(self):
        c = self.company(ats={"type": "greenhouse", "params": {"token": "acme"}})
        http = FakeHttp(json={GH: GH_JOBS})
        r = check_company(c, http)
        self.assertEqual(r.status, "ok")
        self.assertEqual(http.calls, [GH])

    def test_transient_keeps_cache(self):
        c = self.company(ats={"type": "greenhouse", "params": {"token": "acme"}})
        r = check_company(c, FakeHttp(json={GH: FetchError("HTTP 503", True)}))
        self.assertEqual(r.status, "error")
        self.assertEqual(r.board, c["ats"])

    def test_structural_failure_redetects(self):
        c = self.company(url="https://careers.acme.com",
                         ats={"type": "greenhouse", "params": {"token": "old"}})
        http = FakeHttp(json={GH: GH_JOBS},
                        text={"https://careers.acme.com": "boards.greenhouse.io/acme"})
        r = check_company(c, http)   # token « old » → 404 → re-détection sur la page
        self.assertEqual((r.status, r.board["params"]), ("ok", {"token": "acme"}))

    def test_challenged_ats_uses_public_alternative(self):
        wd = "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/External/jobs"
        calls = []

        def workday(body):       # 1re page (vérification) acceptée, défi anti-robot ensuite
            calls.append(body)
            if len(calls) > 1:
                raise FetchError("HTTP 429", transient=True, status=429)
            return {"jobPostings": [{"title": f"Job {i}", "externalPath": f"/job/{i}"} for i in range(20)],
                    "total": 40}
        c = self.company(url="https://acme.wd3.myworkdayjobs.com/External", name="Acme")
        http = FakeHttp(json={GH: GH_JOBS, "https://boards-api.greenhouse.io/v1/boards/acme": {"name": "Acme"}},
                        post={wd: workday})
        r = check_company(c, http)
        self.assertEqual((r.status, r.board["type"], len(r.jobs)), ("ok", "greenhouse", 1))

    def test_unsupported_flags_ai(self):
        c = self.company(url="https://x.com/c")
        r = check_company(c, FakeHttp(text={"https://x.com/c": "<html/>"}))
        self.assertEqual((r.status, r.needs_ai), ("unsupported", True))

    def test_evaluate_filters_and_ai_fallback(self):
        out = service.evaluate(self.company(), CFG, FakeHttp(json={GH: GH_JOBS}))
        self.assertEqual([j.company for j in out.relevant], ["Acme"])  # nom déduit
        c = self.company(url="https://x.com/c")
        cfg = {**CFG, "collect": {**CFG["collect"], "ai_fallback_enabled": True}}
        ai = [Job("Machine Learning Engineer", "https://x/ai", score=0.9)]
        with mock.patch("collect.ai_fallback.query", return_value=(ai, 0.05, None)) as q:
            out = service.evaluate(c, cfg, FakeHttp(text={"https://x.com/c": "<html/>"}))
        q.assert_called_once()
        self.assertTrue(out.ai_used)
        self.assertEqual((out.result.status, len(out.relevant), out.ai_cost), ("ok", 1, 0.05))
        self.assertIsNone(out.result.board)
        # désactivé → pas d'appel IA
        out = service.evaluate(c, cfg, FakeHttp(text={"https://x.com/c": "<html/>"}), allow_ai=False)
        self.assertEqual(out.result.status, "unsupported")


class AiLocate(unittest.TestCase):
    """Recherche IA ponctuelle de l'API : vérifiée par nos connecteurs, mémorisée."""
    PAGE = {"https://x.com/c": "<html/>"}

    def company(self, **kw):
        return {**store.new_company("https://x.com/c", "Acme"), **kw}

    def cfg(self, fallback=True):
        return {**CFG, "collect": {**CFG["collect"], "ai_locate_enabled": True, "ai_fallback_enabled": fallback}}

    def test_found_board_is_cached_and_fallback_skipped(self):
        http = FakeHttp(text=self.PAGE, json={GH: GH_JOBS})
        with mock.patch("collect.ai_locate.ask_json",
                        return_value=({"job_board_urls": ["https://boards.greenhouse.io/acme"]}, 0.04, None)), \
                mock.patch("collect.ai_fallback.query") as fb:
            out = service.evaluate(self.company(), self.cfg(), http)
        fb.assert_not_called()
        self.assertTrue(out.ai_located)
        self.assertEqual((out.result.status, out.result.board["type"], out.ai_cost), ("ok", "greenhouse", 0.04))
        self.assertTrue(out.result.ai_locate["found"])
        self.assertIn("trouvée par l'IA", service.api_label(out))
        c = self.company()
        store.record_check(c, "ok", None, 1, 1, out.result.board, out.result.ai_locate)
        self.assertEqual(c["ats"]["type"], "greenhouse")      # runs suivants : API directe, sans IA

    def test_not_found_falls_back_and_is_not_retried(self):
        with mock.patch("collect.ai_locate.ask_json", return_value=({"job_board_urls": []}, 0.02, None)), \
                mock.patch("collect.ai_fallback.query", return_value=([], 0.05, None)):
            out = service.evaluate(self.company(), self.cfg(), FakeHttp(text=self.PAGE))
        self.assertFalse(out.result.ai_locate["found"])
        self.assertAlmostEqual(out.ai_cost, 0.07)
        c = self.company(ai_locate=out.result.ai_locate)
        with mock.patch("collect.ai_locate.ask_json") as ask:
            service.evaluate(c, self.cfg(fallback=False), FakeHttp(text=self.PAGE))
        ask.assert_not_called()                                  # pas avant ai_locate_retry_days

    def test_board_kept_when_api_rate_limited(self):
        wd = "https://acme.wd1.myworkdayjobs.com/AcmeCareers"
        api = "https://acme.wd1.myworkdayjobs.com/wday/cxs/acme/AcmeCareers/jobs"
        http = FakeHttp(text={**self.PAGE, wd: FetchError("HTTP 429", transient=True, status=429)},
                        post={api: FetchError("HTTP 429", transient=True, status=429)})
        with mock.patch("collect.ai_locate.ask_json", return_value=({"job_board_urls": [wd]}, 0.08, None)):
            out = service.evaluate(self.company(), self.cfg(fallback=False), http)
        self.assertEqual((out.result.status, out.result.board["type"]), ("error", "workday"))
        self.assertIn("momentanément indisponible", out.result.error)
        self.assertTrue(out.result.ai_locate["found"])

    def test_company_test_board_rejected(self):
        # Coveo : l'IA donne d'abord le tableau d'essai de l'entreprise (fausses offres)
        fake = "https://boards-api.greenhouse.io/v1/boards/acmedev/jobs"
        mocks = {"jobs": [{"title": f"Mock Dev Sitecore {i} test EN", "absolute_url": f"u{i}"} for i in range(6)]}
        urls = ["https://job-boards.greenhouse.io/acmedev", "https://boards.greenhouse.io/acme"]
        with mock.patch("collect.ai_locate.ask_json", return_value=({"job_board_urls": urls}, 0.04, None)):
            out = service.evaluate(self.company(), self.cfg(), FakeHttp(text=self.PAGE, json={fake: mocks, GH: GH_JOBS}))
        self.assertEqual(out.result.board["params"]["token"], "acme")
        real = [Job(t, t) for t in ("Test Engineer", "Software Engineer in Test", "Test Automation Lead")]
        self.assertFalse(ats.is_test_board(real))

    def test_unusable_url_rejected(self):
        with mock.patch("collect.ai_locate.ask_json",
                        return_value=({"job_board_urls": ["https://www.linkedin.com/company/acme/jobs"]}, 0.03, None)):
            out = service.evaluate(self.company(), self.cfg(fallback=False), FakeHttp(text=self.PAGE))
        self.assertEqual(out.result.status, "unsupported")
        self.assertIsNone(out.result.board)


class QualityOrder(unittest.TestCase):
    """La qualité d'abord, le coût ensuite."""

    def test_better(self):
        from collect import quality
        loc = [Job(f"Engineer {i}", f"u{i}", location="Paris") for i in range(20)]
        bare = [Job(f"Engineer {i}", f"u{i}") for i in range(50)]
        self.assertTrue(quality.better("workday", loc, "sitemap", bare))        # A > C
        self.assertFalse(quality.better("workday", loc[:5], "sitemap", bare))   # tableau secondaire
        self.assertTrue(quality.better("learned", loc, "htmllist", bare))       # B avec lieu > C
        self.assertFalse(quality.better("sitemap", bare, "greenhouse", loc))
        self.assertTrue(quality.satisfactory("embedded", loc) and not quality.satisfactory("embedded", bare))

    def cfg(self):
        return {**CFG, "collect": {**CFG["collect"], "ai_locate_enabled": True, "learning_enabled": True}}

    def test_mediocre_source_upgraded_by_ai_then_not_retried(self):
        c = {**store.new_company("https://x.com/c", "Acme")}
        weak = [Job(f"Machine {i}", f"https://x.com/job/{i}") for i in range(3)]
        res = CheckResult(jobs=weak, board={"type": "sitemap", "url": "https://x.com/c"})
        http = FakeHttp(json={GH: GH_JOBS})
        with mock.patch("pipeline.service.check_company", return_value=res), \
                mock.patch("collect.ai_locate.ask_json",
                           return_value=({"job_board_urls": ["https://boards.greenhouse.io/acme"]}, 0.05, None)), \
                mock.patch("pipeline.service.learn_recipe") as learn:
            out = service.evaluate(c, self.cfg(), http)
        learn.assert_not_called()                       # source A trouvée : navigateur inutile
        self.assertEqual((out.result.board["type"], out.ai_located), ("greenhouse", True))
        self.assertEqual(out.result.upgrade["from"], "sitemap")
        c["upgrade"], c["ai_locate"] = out.result.upgrade, out.result.ai_locate
        res2 = CheckResult(jobs=weak, board={"type": "sitemap", "url": "https://x.com/c"})
        with mock.patch("pipeline.service.check_company", return_value=res2), \
                mock.patch("collect.ai_locate.ask_json") as ask, mock.patch("pipeline.service.learn_recipe") as learn:
            service.evaluate(c, self.cfg(), http)
        ask.assert_not_called(); learn.assert_not_called()   # pas avant ai_locate_retry_days

    def test_blocked_page_ai_only_no_browser(self):
        c = store.new_company("https://x.com/c", "Acme")
        res = CheckResult(status="error", error="page inaccessible: HTTP 403", blocked=True)
        with mock.patch("pipeline.service.check_company", return_value=res), \
                mock.patch("collect.ai_locate.ask_json", return_value=({"job_board_urls": []}, 0.03, None)) as ask, \
                mock.patch("pipeline.service.learn_recipe") as learn:
            service.evaluate(c, self.cfg(), FakeHttp())
        ask.assert_called_once(); learn.assert_not_called()

    def test_empty_official_api_left_alone(self):
        c = store.new_company("https://x.com/c", "Acme")
        res = CheckResult(jobs=[], board={"type": "greenhouse", "token": "acme"})
        with mock.patch("pipeline.service.check_company", return_value=res), \
                mock.patch("collect.ai_locate.ask_json") as ask, mock.patch("pipeline.service.learn_recipe") as learn:
            service.evaluate(c, self.cfg(), FakeHttp())
        ask.assert_not_called(); learn.assert_not_called()


class TelegramCommands(StoreFixture, unittest.TestCase):
    def test_add_list_check_remove(self):
        http = FakeHttp(json={GH: GH_JOBS})
        r = telegram_bot.handle_message("/add https://boards.greenhouse.io/acme Acme Nucléaire", CFG, http)
        self.assertIn("ajoutée", r)
        self.assertIn("Greenhouse", r)
        self.assertIn("1 pertinente", r)
        [c] = store.load_companies()
        self.assertEqual((c["name"], c["ats"]["type"], c["added_by"]), ("Acme Nucléaire", "greenhouse", "telegram"))
        self.assertIn("déjà suivie", telegram_bot.handle_message("https://boards.greenhouse.io/acme/", CFG, http))
        self.assertIn("Acme", telegram_bot.handle_message("/list", CFG, http))
        self.assertIn("Machine Learning Engineer", telegram_bot.handle_message("/check 1", CFG, http))
        self.assertIn("retirée", telegram_bot.handle_message("/remove Acme Nucléaire", CFG, http))
        self.assertIn("Aucune", telegram_bot.handle_message("/list", CFG, http))

    def test_add_failure_still_added(self):
        http = FakeHttp(text={"https://x.com/c": "<html/>"})
        r = telegram_bot.handle_message("/add https://x.com/c", CFG, http)
        self.assertIn("aucune API", r)
        self.assertEqual(len(store.load_companies()), 1)

    def test_usage_and_unknown(self):
        http = FakeHttp()
        self.assertIn("Usage", telegram_bot.handle_message("/add", CFG, http))
        self.assertIn("introuvable", telegram_bot.handle_message("/remove zzz", CFG, http))
        self.assertIn("inconnue", telegram_bot.handle_message("/foo", CFG, http))
        self.assertIn("/add", telegram_bot.handle_message("bonjour", CFG, http))

    def test_other_chat_ignored(self):
        updates = [{"update_id": 5, "message": {"chat": {"id": 999}, "text": "/list"}}]
        with mock.patch.object(telegram_bot, "_api", return_value=updates), \
             mock.patch.object(telegram_bot, "TELEGRAM_CHAT_ID", "1"), \
             mock.patch.object(telegram_bot, "send_telegram") as send:
            self.assertEqual(telegram_bot.process_updates(CFG, FakeHttp()), 1)
        send.assert_not_called()
        self.assertEqual(telegram_bot._load_offset(), 6)


class Discovery(StoreFixture, unittest.TestCase):
    def test_suggestions_are_checked_not_added(self):
        from core.claude_query import QueryResult
        found = QueryResult(None, None, [{"name": "Acme Software", "careers_url": "https://boards.greenhouse.io/acme"},
                                         {"name": "Acme Software", "careers_url": None},
                                         {"name": "NoPage Inc", "careers_url": None}], 0.12, False, False)
        http = FakeHttp(json={"https://boards-api.greenhouse.io/v1/boards/acme/jobs": {"jobs": [
            {"id": 1, "title": "Machine Engineer", "absolute_url": "https://boards.greenhouse.io/acme/jobs/1"}]}})
        with mock.patch("discovery.ai_search.ask", return_value=found):
            reply = telegram_bot.handle_message("/discover", CFG, http)
        self.assertIn("Acme Software", reply)
        self.assertIn("API Greenhouse", reply)
        self.assertIn("/add https://boards.greenhouse.io/acme Acme Software", reply)
        self.assertIn("NoPage Inc — page carrières introuvable", reply)
        self.assertEqual(reply.count("Acme Software —"), 1)
        self.assertEqual(store.load_companies(CFG), [])


class Config(unittest.TestCase):
    def test_defaults_and_sections(self):
        c = build({"match": {"strictness": 0.8}})
        self.assertEqual((c["match"]["strictness"], c["match"]["keep_unknown_location"]), (0.8, True))
        self.assertFalse(c["match"]["ai_review"]["enabled"])      # second tri désactivé par défaut
        self.assertEqual(c["pipeline"]["max_workers"], 2)
        self.assertEqual(c["collect"]["network"]["slow_domains"]["myworkdayjobs.com"], 2.0)

    def test_errors_are_reported(self):
        with self.assertRaisesRegex(ConfigError, "match.strictnes"):
            build({"match": {"strictnes": 0.5}})
        with self.assertRaisesRegex(ConfigError, "float attendu"):
            build({"match": {"strictness": "haut"}})
        with self.assertRaisesRegex(ConfigError, "settings.inconnu"), self.assertLogs(level="WARNING"):
            build({"settings": {"inconnu": 1}})

    def test_setting_left_empty_means_default(self):
        cfg = build({"profile": {"keywords": ["data"], "exclude_keywords": None}, "match": {"strictness": None},
                     "pipeline": {"max_workers": None, "budget_collect_usd": None}, "companies": None})
        self.assertEqual((cfg["profile"]["exclude_keywords"], cfg["match"]["strictness"], cfg["pipeline"]["max_workers"],
                          cfg["companies"]), ([], 0.6, 2, []))
        self.assertIsNone(cfg["pipeline"]["budget_collect_usd"])         # ici, vide = pas de limite
        self.assertEqual(filter_jobs([Job("Data", "u")], cfg)[0].title, "Data")
        self.assertEqual(build({"profile": {"keywords": [2025, None, "java"]}})["profile"]["keywords"], ["2025", "java"])

    def test_impossible_values_are_refused(self):
        for bad in ({"match": {"strictness": 60}}, {"pipeline": {"max_workers": 0}}):
            with self.assertRaises(ConfigError):
                build(bad)

    def test_legacy_settings_are_converted(self):
        with self.assertLogs(level="WARNING"):
            c = build({"settings": {"match_strictness": 0.5, "max_budget_usd_ai_fallback": 0.1,
                                    "claude_model": "m", "discovery_max_new": 3}})
        self.assertEqual((c["match"]["strictness"], c["collect"]["ai_fallback_budget_usd"],
                          c["ai"]["model"], c["discovery"]["max_new"]), (0.5, 0.1, "m", 3))

    def test_former_single_budget_is_split(self):
        def budgets(raw):
            with self.assertLogs(level="WARNING"):
                p = build(raw)["pipeline"]
            return p["budget_collect_usd"], p["budget_discovery_usd"]
        self.assertEqual(budgets({"pipeline": {"max_budget_usd_run": 3}}), (1.5, 1.5))
        self.assertEqual(budgets({"settings": {"max_budget_usd_run": 1.0}}), (0.5, 0.5))
        self.assertEqual(budgets({"pipeline": {"max_budget_usd_run": 0}}), (None, None))      # voulait dire : sans limite
        self.assertEqual(budgets({"pipeline": {"max_budget_usd_run": 3, "budget_collect_usd": 2}}), (2, 1.5))

    def test_collect_configure(self):
        import collect
        from collect.ats import base, workday
        saved = (base.MIN_INTERVAL, dict(base.SLOW_DOMAINS), workday.MAX_JOBS)
        try:
            collect.configure({"network": {"min_interval_seconds": 0.5, "slow_domains": {"x.com": 1.0}},
                               "max_jobs": {"workday": 20}})
            self.assertEqual((base.MIN_INTERVAL, base.SLOW_DOMAINS, workday.MAX_JOBS), (0.5, {"x.com": 1.0}, 20))
            with self.assertRaisesRegex(ValueError, "greenhouse"):
                collect.configure({"max_jobs": {"greenhouse": 5}})
        finally:
            base.MIN_INTERVAL, workday.MAX_JOBS = saved[0], saved[2]
            base.SLOW_DOMAINS.clear()
            base.SLOW_DOMAINS.update(saved[1])


if __name__ == "__main__":
    unittest.main()
