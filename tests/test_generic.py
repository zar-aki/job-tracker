import json
import unittest

from collect import ats
from collect.ats import embedded
from collect.ats.sitemap import find_job_urls, title_from_url
from tests.fakes import FakeHttp


def next_page(data):
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'


JOBS = [{"title": f"Machine Engineer {i}", "location": {"name": "Ottawa"}, "department": "Eng",
         "slug": f"machine-engineer-{i}", "id": 1000 + i} for i in range(4)]


class Embedded(unittest.TestCase):
    def test_next_data_jobs(self):
        html = next_page({"props": {"pageProps": {"jobs": JOBS, "menu": [{"title": "About us", "url": "/about"}] * 5}}})
        jobs = embedded.extract(html, "https://acme.com/careers")
        self.assertEqual(len(jobs), 4)
        self.assertEqual((jobs[0].title, jobs[0].location, jobs[0].url),
                         ("Machine Engineer 0", "Ottawa", "https://acme.com/careers/machine-engineer-0"))

    def test_navigation_menu_is_not_jobs(self):
        menu = [{"title": f"Page {i}", "url": f"/p{i}"} for i in range(10)]   # ni lieu, ni département…
        self.assertEqual(embedded.extract(next_page({"nav": menu}), "https://acme.com/"), [])

    def test_window_state_assignment(self):
        state = {"search": {"results": [{"jobTitle": f"Analyst {i}", "city": "Paris", "jobUrl": f"https://acme.com/job/{i}"}
                                        for i in range(3)]}}
        html = f"<script>window.__INITIAL_STATE__ = {json.dumps(state)};</script>"
        self.assertEqual([j.url for j in embedded.extract(html, "https://acme.com/")],
                         [f"https://acme.com/job/{i}" for i in range(3)])

    def test_detected_in_page(self):
        http = FakeHttp(text={"https://acme.com/careers": next_page({"jobs": JOBS})})
        b = ats.detect("https://acme.com/careers", http)
        self.assertEqual((b.ats, b.params), ("embedded", {"url": "https://acme.com/careers"}))


SITEMAP_INDEX = ('<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                 '<sitemap><loc>https://acme.com/sitemap-pages.xml</loc></sitemap>'
                 '<sitemap><loc>https://acme.com/sitemap-jobs.xml</loc></sitemap></sitemapindex>')
SITEMAP_JOBS = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                + "".join(f"<url><loc>https://acme.com/jobs/{s}</loc><lastmod>2026-11-0{i + 1}</lastmod></url>"
                          for i, s in enumerate(["senior-machine-developer-12345", "risk-analyst-R2231",
                                                 "software-engineer-77001", "R-1075582"]))
                + "<url><loc>https://acme.com/about</loc></url></urlset>")


class Sitemap(unittest.TestCase):
    def http(self):
        return FakeHttp(text={
            "https://acme.com/careers": "<p>Join us</p>",
            "https://acme.com/robots.txt": "User-agent: *\nSitemap: https://acme.com/sitemap.xml\n",
            "https://acme.com/sitemap.xml": SITEMAP_INDEX,
            "https://acme.com/sitemap-jobs.xml": SITEMAP_JOBS,
            "https://acme.com/jobs/senior-machine-developer-12345":
                '<script type="application/ld+json">{"@type":"JobPosting","title":"Senior Machine Developer",'
                '"jobLocation":{"address":{"addressLocality":"Ottawa"}}}</script>'})

    def test_title_from_url(self):
        self.assertEqual(title_from_url("https://a.com/jobs/senior-machine-developer-12345"), "Senior Machine Developer")
        self.assertEqual(title_from_url("https://a.com/fr/offres-d-emploi/ingenieur-surete_R2231.html"), "Ingenieur Surete")
        self.assertEqual(title_from_url("https://a.fr/offre/conseiller-paris-h-f-6aeb4be3fa639370165ff06c"), "Conseiller Paris H F")

    def test_job_sitemap_first_and_id_only_urls_dropped(self):
        http = self.http()
        urls = [u for u, _ in find_job_urls("https://acme.com/careers", http)]
        self.assertEqual(len(urls), 3)                       # R-1075582 : pas de titre lisible
        self.assertNotIn("https://acme.com/sitemap-pages.xml", http.calls)   # sitemap hors-sujet évité

    def test_detect_and_enrich(self):
        http = self.http()
        b = ats.detect("https://acme.com/careers", http)
        self.assertEqual(b.ats, "sitemap")
        jobs = ats.fetch_jobs(b, http, ["machine learning"])
        j = next(j for j in jobs if "Developer" in j.title)
        self.assertEqual((j.title, j.location, j.posted), ("Senior Machine Developer", "Ottawa", "2026-11-01"))

    def test_closest_titles_are_opened_first(self):
        from collect.ats.sitemap import closest
        jobs = [ats.Job(t, t) for t in ("Data Center Technician", "Cook", "Sales Engineer", "Senior Data Engineer")]
        self.assertEqual([j.title for j in closest(jobs, ["data engineer", "machine learning"])],
                         ["Senior Data Engineer", "Data Center Technician", "Sales Engineer"])


if __name__ == "__main__":
    unittest.main()


class Identity(unittest.TestCase):
    def test_names(self):
        from collect.ats.identity import same_name
        self.assertTrue(same_name("Palantir Technologies", "Palantir"))
        self.assertTrue(same_name("Jobs at Hugging Face", "Hugging Face"))
        self.assertTrue(same_name("Johnson & Johnson", "Johnson and Johnson Inc."))
        self.assertFalse(same_name("SpaceX", "Space"))
        self.assertFalse(same_name("General Motors", "General Dynamics"))

    def test_belongs(self):
        from collect.ats import Board, Job
        from collect.ats.identity import belongs
        gh = Board("greenhouse", {"token": "acme"})
        http = FakeHttp(json={"https://boards-api.greenhouse.io/v1/boards/acme": {"name": "Acme Inc."}})
        job = Job(title="Engineer", url="https://boards.greenhouse.io/acme/jobs/1")
        self.assertTrue(belongs(gh, [job], http, "ACME", "https://acme.com/careers"))
        self.assertFalse(belongs(gh, [job], http, "Other Co", "https://other.com/careers"))
        # lien d'offre sur le domaine de l'entreprise : preuve suffisante
        own = Job(title="Engineer", url="https://www.other.com/jobs/1?gh_jid=1")
        self.assertTrue(belongs(gh, [own], http, "Other Co", "https://other.com/careers"))
        # BambooHR : le nom de la page n'est pas une preuve (tableaux de démonstration)
        bb = Board("bamboohr", {"token": "acme"})
        page = FakeHttp(text={"https://acme.bamboohr.com/careers": "<title>Acme</title>"})
        self.assertFalse(belongs(bb, [Job(title="IT Security Engineer", url="https://acme.bamboohr.com/careers/15")],
                                 page, "Acme", "https://acme.com"))
