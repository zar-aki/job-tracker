"""Ce qui ne doit pas arriver sur un serveur sans surveillance : nuit perdue à cause d'une
seule entreprise, panne passée sous silence, dépense inutile, tâche de nuit en double."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock

import requests

from collect import ai_fallback
from core import backup, claude_query, company_store as store, seen_jobs
from core.config import build
from core.models import Job
from pipeline import daily, service
from telegram_bot import commands, notify
from tests.fakes import FakeHttp
from tests.test_core import StoreFixture

CFG = build({"profile": {"keywords": ["data engineer"]}, "location": {"cities": ["Paris"]},
             "collect": {"learning_enabled": False, "ai_locate_enabled": False, "ai_fallback_enabled": False},
             "discovery": {"auto": False}})
BOARD = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"


def board(*titles):
    return {"jobs": [{"title": t, "location": {"name": "Paris"}, "absolute_url": f"https://g/{t}"} for t in titles]}


class Night(StoreFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(claude_query.start_run)
        self.sent, self.d = [], tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d)
        for p in [mock.patch("core.seen_jobs.CSV_PATH", os.path.join(self.d, "seen.csv")), mock.patch("collect.configure"),
                  mock.patch.multiple(daily, DATA_DIR=self.d, LOCK_PATH=os.path.join(self.d, ".run.lock"),
                                      load_config=lambda: CFG, setup_problem=lambda: None, send_telegram=self.sent.append),
                  mock.patch.object(commands, "process_updates"), mock.patch("sys.argv", ["bot"])]:
            p.start()
            self.addCleanup(p.stop)

    def follow(self, *names):
        store.mutate(lambda cs: cs.extend(store.new_company(f"https://boards.greenhouse.io/{n}", n) for n in names))

    def test_one_broken_company_does_not_cost_the_night(self):
        self.follow("bug", "bon")
        http = FakeHttp(json={BOARD.format("bon"): board("Data Engineer")})
        real = service.evaluate

        def evaluate(c, *a, **kw):
            if c["name"] == "bug":
                raise RuntimeError("imprévu")
            return real(c, *a, **kw)
        with mock.patch.object(daily, "Http", return_value=http), self.assertLogs(level="ERROR"), \
                mock.patch.object(service, "evaluate", side_effect=evaluate):
            daily.run()
        self.assertIn("1 nouvelle(s) offre(s)", self.sent[0])
        self.assertIn("bug (erreur inattendue : RuntimeError)", self.sent[0])

    def test_broken_jobsites_do_not_cost_the_night(self):
        self.follow("bon")
        with mock.patch.object(daily, "Http", return_value=FakeHttp(json={BOARD.format("bon"): board("Data Engineer")})), \
                mock.patch.object(service, "check_jobsites", side_effect=KeyError("x")), self.assertLogs(level="ERROR"):
            daily.run()
        self.assertIn("1 nouvelle(s) offre(s)", self.sent[0])
        self.assertIn("LinkedIn, Indeed (erreur inattendue", self.sent[0])

    def test_lost_files_come_back(self):
        """Offres envoyées perdues ou abîmées : remises en place, rien n'est renvoyé."""
        self.follow("bon")
        with mock.patch.object(daily, "Http", side_effect=lambda: FakeHttp(json={BOARD.format("bon"): board("Data Engineer")})):
            daily.run()
            self.assertIn("1 nouvelle(s) offre(s)", self.sent[0])
            for damage in (os.remove, lambda path: open(path, "w").close(), lambda path: open(path, "wb").write(b"\0" * 500)):
                for path in (seen_jobs.CSV_PATH, store.JSON_PATH):
                    damage(path)
                with self.assertLogs(level="WARNING"):
                    daily.run()
                self.assertIn("0 nouvelle(s) offre(s)", self.sent[-1])
                self.assertIn("remis en place : offres déjà envoyées (sauvegarde du", self.sent[-1])
                self.assertEqual([c["name"] for c in store.load_companies({})], ["bon"])
            daily.run()
        self.assertNotIn("remis en place", self.sent[-1])

    def test_backups_rotate_and_skip_a_damaged_one(self):
        self.follow("bon")
        folder = os.path.join(store.DATA_DIR, "sauvegardes")
        for day in range(1, 11):
            with mock.patch.object(backup, "date", mock.Mock(today=lambda: date(2026, 1, day))):
                backup.save()
        os.makedirs(os.path.join(folder, "à moi"))
        self.assertEqual(sorted(os.listdir(folder))[:-1], [f"2026-01-{d:02}" for d in range(4, 11)])      # 7 derniers jours
        open(os.path.join(folder, "2026-01-10", "companies.json"), "w").close()
        os.remove(store.JSON_PATH)
        with self.assertLogs(level="WARNING"):
            self.assertEqual(backup.restore(), ["entreprises suivies (sauvegarde du 09/01/2026)"])

    def test_backup_folder_unplugged(self):
        usb = os.path.join(self.d, "usb")
        self.follow("bon")
        with mock.patch.dict(CFG["pipeline"], backup_dir=usb), \
                mock.patch.object(daily, "Http", side_effect=lambda: FakeHttp(json={BOARD.format("bon"): board("Data Engineer")})):
            with self.assertLogs(level="WARNING"):
                daily.run()
            self.assertIn("Sauvegarde impossible", self.sent[0])
            self.assertFalse(os.path.exists(usb))                # pas créé à la place du disque absent
            os.mkdir(usb)
            daily.run()
        self.assertNotIn("Sauvegarde", self.sent[1])
        self.assertCountEqual(os.listdir(os.path.join(usb, date.today().isoformat())), ["companies.json", "jobs_seen.csv"])

    def test_failure_is_reported(self):
        with mock.patch.object(daily, "main", side_effect=OSError("disque plein")), self.assertLogs(level="ERROR"), \
                self.assertRaises(SystemExit):
            daily.run()
        self.assertIn("interrompu", self.sent[0])
        self.assertIn("disque plein", self.sent[0])

    def test_dry_run_failure_is_not_sent(self):
        with mock.patch("sys.argv", ["bot", "--dry-run"]), self.assertLogs(level="ERROR"), self.assertRaises(SystemExit), \
                mock.patch.object(daily, "main", side_effect=OSError("x")):
            daily.run()
        self.assertEqual(self.sent, [])

    def test_nothing_is_spent_when_telegram_is_not_configured(self):
        with mock.patch.object(daily, "setup_problem", return_value="TELEGRAM_TOKEN manquant"), \
                mock.patch.object(daily, "main") as main, self.assertLogs(level="ERROR") as logs, self.assertRaises(SystemExit):
            daily.run()
        main.assert_not_called()
        self.assertEqual(self.sent, [])
        self.assertIn("TELEGRAM_TOKEN manquant", logs.output[0])

    def test_two_runs_at_once(self):
        with daily.only_one():
            with mock.patch.object(daily, "main") as main, self.assertLogs(level="ERROR"), self.assertRaises(SystemExit):
                daily.run()
            main.assert_not_called()
            self.assertIn(f"déjà en cours, commencé le {datetime.now():%d/%m}", self.sent[0])
        with mock.patch.object(daily, "main") as main:           # verrou rendu
            daily.run()
        main.assert_called_once()

    def test_command_before_the_first_night_keeps_the_configured_list(self):
        cfg = build({"companies": [{"name": "Prévue", "url": "https://boards.greenhouse.io/prevue"}],
                     "discovery": {"auto": False}, "collect": {"learning_enabled": False, "ai_locate_enabled": False,
                                                               "ai_fallback_enabled": False}})
        http = FakeHttp(json={BOARD.format("ajout"): board("X"), BOARD.format("prevue"): board("Y")})
        with mock.patch.object(daily, "load_config", return_value=cfg), mock.patch.object(daily, "Http", return_value=http), \
                mock.patch.object(commands, "process_updates", side_effect=lambda c, h: commands.handle_message(
                    "https://boards.greenhouse.io/ajout", c, h)):
            daily.run()
        self.assertEqual([c["name"] for c in store.load_companies()], ["Prévue", "Ajout"])


class Messages(unittest.TestCase):
    def chunks_for(self, message):
        chunks = []
        with mock.patch.object(notify, "_send", side_effect=chunks.append), mock.patch.object(notify.time, "sleep"):
            notify.send_telegram(message)
        return chunks

    def test_very_long_line_is_split(self):
        problems = [f"Entreprise {i} (réseau : ConnectionError)" for i in range(300)]
        message = notify.format_digest([], 300, problems)
        chunks = self.chunks_for(message)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(0 < len(c) <= notify.MAX_MESSAGE_LENGTH for c in chunks))
        self.assertEqual(" ".join(chunks).split(), message.split())          # rien de perdu
        self.assertEqual("".join(self.chunks_for("x" * 9000)), "x" * 9000)   # même sans aucune espace

    def test_no_empty_message(self):
        self.assertEqual(self.chunks_for("\n" + "a" * notify.MAX_MESSAGE_LENGTH), ["a" * notify.MAX_MESSAGE_LENGTH])
        self.assertEqual(self.chunks_for("\n\n"), [])

    def test_long_list_of_names_is_shortened(self):
        names = [f"E{i}" for i in range(100)]
        usage = {"models": ["m"], "spent": 2.0, "skipped": names}
        text = notify.format_digest([], 1, [], usage, expired=names)
        self.assertEqual(text.count("E14 et 85 autre(s)"), 2)

    def test_parentheses_do_not_cut_the_link(self):
        text = notify.format_digest([Job("Dev", "https://x.com/job(1)?a=b c", source="X", location="Paris")], 1, [])
        self.assertIn("(https://x.com/job%281%29?a=b%20c)", text)

    def test_date_in_french(self):
        with mock.patch.object(notify, "datetime", mock.Mock(now=lambda: datetime(2026, 8, 3))):
            self.assertIn("📅 Lundi 3 août 2026", notify.format_digest([], 1, []))

    def test_setup_problem(self):
        def problem(status=None, token="t", chat="1"):
            reply = {"side_effect": requests.ConnectionError()} if status is None else {"return_value": mock.Mock(status_code=status)}
            with mock.patch.multiple(notify, TELEGRAM_TOKEN=token, TELEGRAM_CHAT_ID=chat), \
                    mock.patch.object(notify.requests, "post", **reply):
                return notify.setup_problem()
        self.assertIn("manquant", problem(200, token=None))
        self.assertIn("manquant", problem(200, chat=""))
        self.assertIn("TELEGRAM_TOKEN", problem(401))
        self.assertIn("TELEGRAM_CHAT_ID", problem(400))
        for passing in (200, 429, 502, None):                    # Telegram en panne : pas une erreur de réglage
            self.assertIsNone(problem(passing))


class Commands(StoreFixture, unittest.TestCase):
    def test_malformed_address_does_not_stop_the_bot(self):
        for text in ("https://[oups/jobs", "/add https://[oups/jobs"):
            with self.assertLogs(level="ERROR"):
                self.assertIn("mal formée", commands.handle_message(text, CFG, FakeHttp()))

    def test_arguments_on_the_next_line(self):
        self.assertIn("introuvable", commands.handle_message("/remove\nAcme", CFG, FakeHttp()))

    def test_company_already_followed_is_not_checked_again(self):
        store.mutate(lambda cs: cs.append(store.new_company("https://x.com/jobs", "X", store.AUTO)))
        with mock.patch.object(service, "evaluate") as evaluate:
            self.assertIn("gardée définitivement", commands.handle_message("https://x.com/jobs/", CFG, FakeHttp()))
            self.assertIn("déjà suivie.", commands.handle_message("https://x.com/jobs/", CFG, FakeHttp()))
        evaluate.assert_not_called()
        self.assertEqual(store.load_companies()[0]["added_by"], "telegram")

    def test_search_paid_by_check_is_remembered(self):
        store.mutate(lambda cs: cs.append(store.new_company("https://x.com/jobs", "X")))
        cfg = build({**CFG, "collect": {"learning_enabled": False, "ai_fallback_enabled": False}})
        reply = mock.Mock(stdout=json.dumps({"total_cost_usd": 0.1, "result": '{"job_board_urls": []}'}))
        with mock.patch.object(claude_query.subprocess, "run", return_value=reply) as run:
            for _ in range(2):
                commands.handle_message("/check X", cfg, FakeHttp(text={"https://x.com/jobs": "<html/>"}))
        self.assertEqual(run.call_count, 1)


class Claude(unittest.TestCase):
    def setUp(self):
        claude_query.start_run(1.0, 1.0)
        self.addCleanup(claude_query.start_run)

    def test_ai_only_has_the_web(self):
        """Elle lit des pages d'inconnus, dans un dossier qui contient .env."""
        with mock.patch.object(claude_query.subprocess, "run", return_value=mock.Mock(stdout='{"result": "[]"}')) as run:
            claude_query.ask("?", CFG["ai"], 0.25)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[cmd.index("--tools"):][:3], ["--tools", "WebSearch", "WebFetch"])
        self.assertIn("--strict-mcp-config", cmd)

    def test_unanswered_call_counts_in_the_budget(self):
        late = subprocess.TimeoutExpired("claude", 240)
        with mock.patch.object(claude_query.subprocess, "run", side_effect=late) as run, self.assertLogs(level="WARNING"):
            for _ in range(10):
                claude_query.ask_json("?", CFG["ai"], 0.25)
            claude_query.call_tool(["mcp__x__y"], [{}], CFG["ai"], 0.25)
        self.assertEqual(run.call_count, 4)
        self.assertEqual(claude_query.run_usage()["spent"], 1.0)

    def test_offers_read_by_ai_are_cleaned(self):
        offers = [{"title": "A", "url": "/jobs/1", "score": 7}, {"title": None, "url": "https://x.com/2", "location": None},
                  {"title": "C", "url": 5}, {"title": "D", "url": "javascript:void(0)"}, {"title": "E", "url": "http://[x"}, "F"]
        reply = mock.Mock(stdout=json.dumps({"result": json.dumps(offers)}))
        with mock.patch.object(claude_query.subprocess, "run", return_value=reply):
            jobs, _, _ = ai_fallback.query("X", "https://x.com/careers", CFG)
        self.assertEqual([(j.title, j.url, j.location, j.score) for j in jobs],
                         [("A", "https://x.com/jobs/1", "", 1.0), ("", "https://x.com/2", "", 0.5)])

    def test_question_without_place_or_exclusion(self):
        self.assertIn("ces villes (Paris)", ai_fallback.build_prompt("X", "u", CFG))
        prompt = ai_fallback.build_prompt("X", "u", build({"profile": {"keywords": ["data"]}}))
        self.assertNotIn("GÉOGRAPHIQUE", prompt)                 # sinon l'IA écarterait tout
        self.assertNotIn("exclure si", prompt)


@unittest.skipUnless(shutil.which("bash"), "bash absent")
class Setup(unittest.TestCase):
    """setup.sh avec un faux `crontab` et sans rien installer."""
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="bot dossier ")
        self.addCleanup(shutil.rmtree, self.d)
        self.bin, self.cron = os.path.join(self.d, "bin"), os.path.join(self.d, "cron")
        os.mkdir(self.bin)
        for f in ("setup.sh", "requirements.txt", ".env.example"):
            shutil.copy(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), f), self.d)
        self.command("crontab", 'if [ "$1" = -l ]; then cat "$CRON" 2>/dev/null; else cat > "$CRON.n"; mv "$CRON.n" "$CRON"; fi')
        self.command("python3", "exit 0")

    def command(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w") as f:
            f.write(f"#!/bin/bash\n{body}\n")
        os.chmod(path, 0o755)

    def install(self):
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "CRON": self.cron, "HOME": self.d}
        r = subprocess.run(["bash", os.path.join(self.d, "setup.sh")], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(self.cron) as f:
            return f.read().splitlines()

    def test_installed_once_however_many_times_it_is_run(self):
        self.command("claude", "exit 0")
        first = self.install()
        self.assertEqual(len(first), 1)
        self.assertTrue(first[0].startswith(f'0 1 * * * cd "{self.d}" && PATH="{self.bin}:'), first[0])
        self.assertEqual(self.install(), first)

    def test_former_lines_are_replaced_and_others_kept(self):
        others = ["# mes tâches", "15 3 * * * /bin/autre", f'@reboot cd "{self.d}" && python3 job_alert_bot.py --listen']
        old = f"30 5 * * 1-5 cd {self.d} && /usr/bin/python3 job_alert_bot.py >> {self.d}/logs/job_alert.log 2>&1"
        with open(self.cron, "w") as f:
            f.write("\n".join([others[0], old, others[1], old, others[2]]) + "\n")
        lines = self.install()
        self.assertEqual(lines[:-1], others)
        self.assertTrue(lines[-1].startswith("30 5 * * 1-5 cd "), lines[-1])           # horaire de l'utilisateur gardé


if __name__ == "__main__":
    unittest.main()
