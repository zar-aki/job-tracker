"""Apprentissage par navigateur : analyse d'une capture et rejeu, sans navigateur."""
import json
import unittest
from unittest import mock

from collect.ats import learned
from tests.fakes import FakeHttp

API = "https://acme.example/api/jobs"
PAGE = "https://careers.acme.example/search"


def job(i):
    return {"response": {"unifiedStandardTitle": f"Machine Engineer {i}", "id": str(160000 + i),
                         "unifiedUrlTitle": f"Machine-Engineer-{i}", "filter1": ["Ottawa"]}}


def page_body(n, start=0):
    return {"jobSearchResult": [job(i) for i in range(start, start + n)], "totalJobs": 25}


CAPTURE = {
    "url": PAGE, "final_url": PAGE, "error": None,
    "links": [f"https://careers.acme.example/job/Machine-Engineer-{i}/{160000 + i}-fr_FR" for i in range(10)]
             + ["https://careers.acme.example/about"],
    "responses": [
        {"url": "https://cdn.example/manifest.json", "method": "GET", "status": 200, "headers": {},
         "post_data": None, "body": {"entrypoints": ["main.js"]}},
        {"url": "https://acme.example/api/facets", "method": "GET", "status": 200, "headers": {},
         "post_data": None, "body": {"facets": [{"Name": f"Cat {i}", "TotalCount": 3} for i in range(5)]}},
        {"url": API, "method": "POST", "status": 200, "headers": {"content-type": "application/json"},
         "post_data": json.dumps({"locale": "fr_FR", "pageNumber": 0, "keywords": ""}),
         "body": page_body(10)},
    ],
}


def api_handler(body):
    p = json.loads(body)["pageNumber"]
    return page_body(max(0, min(10, 25 - 10 * p)), 10 * p)


class Learn(unittest.TestCase):
    def setUp(self):
        for target, value in (("available", lambda: True), ("capture", lambda url: CAPTURE)):
            p = mock.patch.object(learned, target, value)
            p.start()
            self.addCleanup(p.stop)

    def test_learns_replays_and_paginates(self):
        http = FakeHttp(post={API: api_handler})
        log = []
        recipe = learned.learn(PAGE, http, log)
        self.assertIsNotNone(recipe, log)
        self.assertEqual(recipe["unwrap"], "response")                     # offre emballée
        self.assertEqual(recipe["fields"]["title"], "unifiedStandardTitle")  # nom de champ inhabituel
        self.assertEqual(recipe["url_template"],                            # lien à deux champs
                         "https://careers.acme.example/job/{unifiedUrlTitle}/{id}-fr_FR")
        self.assertEqual(recipe["paging"], {"where": "body", "kind": "page", "start": 0})
        jobs = learned.replay(recipe, http)
        self.assertEqual(len(jobs), 25)                                     # 3 pages
        self.assertEqual(jobs[24].url, "https://careers.acme.example/job/Machine-Engineer-24/160024-fr_FR")
        self.assertIn("recette retenue", log[-1])

    def test_rejected_when_replay_differs(self):
        http = FakeHttp(post={API: lambda body: {"jobSearchResult": []}})   # l'API exige une session
        log = []
        self.assertIsNone(learned.learn(PAGE, http, log))
        self.assertTrue(any("rejeu différent" in l for l in log))

    def test_facets_are_not_jobs(self):
        self.assertEqual(learned.find_lists(CAPTURE["responses"][1]["body"]), [])


class Guards(unittest.TestCase):
    def test_cookie_list_is_not_jobs(self):
        cookies = {"Groups": [{"Cookies": [{"Name": n, "Host": "acme.example", "category": "Analytics",
                                            "description": "Google Analytics"} for n in
                                           ("_ga", "_gid", "_gat", "OptanonConsent", "_fbp")]}]}
        self.assertEqual(learned.find_lists(cookies), [])

    def test_articles_are_not_jobs(self):
        articles = {"items": [{"title": t, "date": "2026-12-01", "category": "News"} for t in
                              ("Our climate commitments", "Q3 results are in", "Meet the team in Lyon",
                               "A new office in Austin")]}
        self.assertEqual(learned.find_lists(articles), [])

    def test_known_ats_short_circuits(self):
        resps = [{"url": "https://boards-api.greenhouse.io/v1/boards/acme/departments", "body": {}}]
        board = learned.known_provider(resps)
        self.assertEqual((board.ats, board.params), ("greenhouse", {"token": "acme"}))


class Offsets(unittest.TestCase):
    def test_with_offset_keeps_separator(self):
        self.assertEqual(learned._with_offset("finder=findReqs;site=CX,limit=100", 100),
                         "finder=findReqs;site=CX,limit=100,offset=100")
        self.assertEqual(learned._with_offset('{"size": 100}', 200), '{"size": 100, "offset": 200}')


if __name__ == "__main__":
    unittest.main()
