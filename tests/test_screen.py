import os
import tempfile
import unittest
from unittest import mock

from collect import details
from core import claude_query
from core.config import build
from core.models import Job
from match import screen
from tests.fakes import FakeHttp


def cfg(**review):
    return build({"match": {"domain_keywords": ["polymer"], "ai_review": review}})


class ScreenTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = mock.patch.object(screen, "CACHE_PATH", os.path.join(d.name, "reviews.json"))
        p.start()
        self.addCleanup(p.stop)
        claude_query.start_run()

    def jobs(self):
        return [Job("Scientist", "u/1"), Job("Automation Scientist", "u/2"), Job("Polymer Scientist", "u/3")]

    texts = {"u/1": "We design polymer hydrogels.", "u/2": "Robots and liquid handlers.", "u/3": "Lab work."}

    def test_domain_in_title_or_description(self):
        rejected = screen.screen(self.jobs(), cfg(), lambda j: self.texts[j.url])
        self.assertEqual(rejected, {"u/2"})

    def test_excluded_phrase_in_description(self):
        c = build({"match": {"exclude_phrases": ["must be a us citizen", "security clearance"]}})
        texts = {"u/1": "Applicants must be a U.S. Citizen.", "u/2": "Active Security Clearance needed.",
                 "u/3": "Must be authorized to work in the US. We do not discriminate on citizenship status."}
        self.assertEqual(screen.screen(self.jobs(), c, lambda j: texts[j.url]), {"u/1", "u/2"})

    def test_unreadable_description_is_kept(self):
        jobs = self.jobs()
        self.assertEqual(screen.screen(jobs, cfg(), lambda j: ""), set())
        self.assertIn("non évaluée", jobs[0].extra["review"])

    def test_ai_scores_and_cache(self):
        answer = [{"id": 0, "score": 80, "raison": "ok"}, {"id": 1, "score": 20, "raison": "hors sujet"}]
        with mock.patch.object(claude_query, "judge_json", return_value=(answer, 0.01, None)) as ai:
            jobs = self.jobs()
            rejected = screen.screen(jobs, cfg(enabled=True), lambda j: self.texts[j.url])
            self.assertEqual(rejected, {"u/2", "u/3"})
            self.assertEqual((jobs[0].score, jobs[0].extra["review"]), (0.8, "ok"))
            again = screen.screen(self.jobs()[::2], cfg(enabled=True), lambda j: self.texts[j.url])
            self.assertEqual(again, {"u/3"})
            self.assertEqual(ai.call_count, 1)

    def test_ai_failure_keeps_offers(self):
        with mock.patch.object(claude_query, "judge_json", return_value=(None, 0.0, "IA : panne")):
            rejected = screen.screen(self.jobs(), cfg(enabled=True), lambda j: self.texts[j.url])
        self.assertEqual(rejected, {"u/2"})


class DetailsTest(unittest.TestCase):
    def test_workday(self):
        url = "https://acme.wd5.myworkdayjobs.com/Site/job/Richmond/Scientist_R1"
        api = "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Site/job/Richmond/Scientist_R1"
        http = FakeHttp(json={api: {"jobPostingInfo": {"jobDescription": "<p>Polymer work</p>"}}})
        self.assertEqual(details.description(Job("S", url), http), "Polymer work")

    def test_generic_page_is_not_a_description(self):
        http = FakeHttp(text={"https://x.com/job/2": "<p>Our careers: chemistry, polymers and more.</p>"})
        self.assertEqual(details.description(Job("Lab Scientist", "https://x.com/job/2"), http), "")

    def test_phenom(self):
        url = "https://jobs.x.com/us/en/job/R-1"
        http = FakeHttp(text={url: 'phApp.ddo = {"refNum":"ACME"}'},
                        post={"https://jobs.x.com/widgets": {"jobDetail": {"data": {"job": {"description": "<p>Gels</p>"}}}}})
        self.assertEqual(details.description(Job("S", url), http), "Gels")

    def test_json_ld(self):
        page = ('<script type="application/ld+json">{"@type":"JobPosting","title":"S",'
                '"description":"&lt;p&gt;Hydrogels&lt;/p&gt;"}</script>')
        http = FakeHttp(text={"https://x.com/job/1": page})
        self.assertEqual(details.description(Job("S", "https://x.com/job/1"), http), "Hydrogels")
