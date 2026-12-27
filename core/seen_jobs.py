"""Offres déjà vues (data/jobs_seen.csv) : évite de notifier deux fois la même."""
import csv
import os
from datetime import date

from core import DATA_DIR

CSV_PATH = os.path.join(DATA_DIR, "jobs_seen.csv")
FIELDS = ["date_found", "source", "title", "company", "location", "url"]


def load_seen_urls() -> set[str]:
    if not os.path.exists(CSV_PATH):
        return set()
    with open(CSV_PATH, newline="") as f:
        return {row["url"] for row in csv.DictReader(f)}


def append_jobs(jobs: list[dict]):
    os.makedirs(os.path.dirname(CSV_PATH), exist_ok=True)
    new_file = not os.path.exists(CSV_PATH)
    with open(CSV_PATH, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if new_file:
            writer.writeheader()
        for j in jobs:
            row = {"source": j.source, "title": j.title, "company": j.company or j.source,
                   "location": j.location, "url": j.url}
            writer.writerow({**row, "date_found": date.today().isoformat()})
