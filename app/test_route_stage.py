import csv, json, sqlite3, unittest
from pathlib import Path
from unittest import mock

import route_stage as rs

ROOT = Path(__file__).parent.parent


def answers(dept, private=0.02):
    return {"answers": {"dept": {"choice": max(dept, key=dept.get), "probabilities": dept},
                        "private_property": {"noul": private}}}


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:"); self.db.row_factory = sqlite3.Row
        self.db.executescript((Path(__file__).parent / "schema.sql").read_text())
        for r in csv.DictReader(open(ROOT / "seed" / "categories.csv", encoding="utf-8")):
            self.db.execute("INSERT INTO category (id, domain, name) VALUES (?,?,?)", (r["id"], r["domain"], r["name"]))
        rs.load_seed(self.db)
        self.db.execute("INSERT INTO problem_group (id, category_id, summary, created_at) VALUES ('g', 21, ?, 'x')",
                        (json.dumps({"object": "street light", "problem": "out", "severity": "unknown", "setting": "road"}),))
        self.db.execute("INSERT INTO problem_event (problem_group_id, action, actor_type, created_at) VALUES ('g','created','system','x')")
        self.job = {"id": "j", "problem_group_id": "g", "attempts": 0}

    def run_stage(self, resp=None, exc=None, attempts=0):
        self.job["attempts"] = attempts
        with mock.patch.object(rs, "post", side_effect=exc, return_value=resp) as p, \
                mock.patch.dict("sys.modules", {"worker": mock.Mock(PROXY="http://x", KEY="k")}):
            rs.stage_route(self.db, self.job)
        return p, self.db.execute("SELECT * FROM problem_event ORDER BY seq DESC LIMIT 1").fetchone()

    def test_seed_complete_and_idempotent(self):
        rs.load_seed(self.db)
        self.assertEqual(self.db.execute("SELECT count(*) FROM department").fetchone()[0], 8)
        self.assertEqual(self.db.execute("SELECT count(*) FROM category_department").fetchone()[0], 100)

    def test_confident(self):
        p, e = self.run_stage(answers({"lighting": 0.95, "roads": 0.03, "other": 0.02}))
        self.assertEqual((e["action"], e["department_id"], e["actor_type"]), ("assigned", "lighting", "ai"))
        self.assertEqual(e["public_note"], "Sent to the Public lighting department.")
        self.assertEqual(json.loads(e["internal_note"])["source"], "d1-3b")
        self.assertIn("street light", p.call_args[0][1]["state"])
        self.assertNotIn("images", p.call_args[0][1])

    def test_low_margin_escalates(self):
        _, e = self.run_stage(answers({"lighting": 0.88, "roads": 0.70}))
        self.assertEqual((e["action"], e["department_id"]), ("escalated", None))
        self.assertEqual(e["public_note"], rs.ESCALATE_NOTE)
        self.assertEqual(json.loads(e["internal_note"])["reason"], "low_confidence")

    def test_low_p1_escalates(self):
        _, e = self.run_stage(answers({"lighting": 0.6, "roads": 0.1}))
        self.assertEqual(e["action"], "escalated")

    def test_other_escalates(self):
        _, e = self.run_stage(answers({"other": 0.97, "lighting": 0.01}))
        self.assertEqual((e["action"], json.loads(e["internal_note"])["reason"]), ("escalated", "other"))

    def test_private_property_escalates(self):
        _, e = self.run_stage(answers({"lighting": 0.99, "roads": 0.0}, private=0.9))
        self.assertEqual((e["action"], json.loads(e["internal_note"])["reason"]), ("escalated", "private_property"))

    def test_fallback_on_last_attempt(self):
        _, e = self.run_stage(exc=OSError("phone down"), attempts=4)
        self.assertEqual((e["action"], e["department_id"]), ("assigned", "lighting"))
        self.assertEqual(json.loads(e["internal_note"])["source"], "category_map")

    def test_error_before_last_attempt_retries(self):
        with self.assertRaises(OSError):
            self.run_stage(exc=OSError("phone down"), attempts=1)

    def test_not_rerouted(self):
        self.run_stage(answers({"lighting": 0.95, "roads": 0.03}))
        self.run_stage(answers({"lighting": 0.95, "roads": 0.03}))
        self.assertEqual(self.db.execute("SELECT count(*) FROM problem_event").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
