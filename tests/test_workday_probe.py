import unittest

from collect import ats
from collect.ats import workday as wd
from tests.fakes import FakeHttp

ROBOTS = ("Sitemap: https://acme.wd12.myworkdayjobs.com/Acme_Interns/siteMap.xml\n"
          "Sitemap: https://acme.wd12.myworkdayjobs.com/Acme_Careers/siteMap.xml\n")
API = "https://acme.wd12.myworkdayjobs.com/wday/cxs/acme/Acme_Careers/jobs"
JOB = {"title": "Welder", "externalPath": "/job/Paris/Welder_R1", "locationsText": "Paris"}
DETAIL = "https://acme.wd12.myworkdayjobs.com/wday/cxs/acme/Acme_Careers/job/Paris/Welder_R1"


def http(org):
    return FakeHttp(text={"https://acme.wd12.myworkdayjobs.com/robots.txt": ROBOTS},
                    post={API: {"total": 1, "jobPostings": [JOB]}},
                    json={DETAIL: {"hiringOrganization": {"name": org}}})


class WorkdayProbe(unittest.TestCase):
    def test_main_site_from_robots(self):
        b = wd.probe_sites("acme", http("Acme SAS"))
        self.assertEqual(b.params, {"tenant": "acme", "wd": "wd12", "site": "Acme_Careers"})

    def test_blocked_careers_page_found_on_workday(self):
        h = http("0042 Acme Industries France SAS")
        h.text["https://careers.acme.com/"] = ats.FetchError("HTTP 403", transient=False, status=403)
        b = ats.detect("https://careers.acme.com/", h, "Acme")
        self.assertEqual((b.ats, b.params["site"]), ("workday", "Acme_Careers"))

    def test_homonym_rejected(self):
        self.assertFalse(wd.owned_by("Acme Logistics Corp", "acme", "Acme Robotics", "https://acmerobotics.com/"))
        self.assertTrue(wd.owned_by("", "acme", "Acme", "https://www.acme.com/"))
        self.assertFalse(wd.owned_by("", "ac", "AC Group", "https://ac.com/"))
        self.assertFalse(wd.owned_by("Canada Life Assurance", "ada", "Ada", "https://www.ada.cx/"))
        self.assertTrue(wd.owned_by("609 Salesforce Taiwan Ltd.", "salesforce", "Salesforce", "https://careers.salesforce.com/"))


if __name__ == "__main__":
    unittest.main()
