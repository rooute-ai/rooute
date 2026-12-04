import json, os, sqlite3, tempfile, unittest
from unittest import mock
os.environ["DATA_DIR"] = tempfile.mkdtemp()
import gate, worker

V_OK = {"kind": "pothole", "kind_p": 0.9, "real_problem": 0.9, "severity": 2}


class Combine(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(gate.combine(V_OK, 0.9)["verdict"], "ok")
        self.assertEqual(gate.combine(V_OK, None)["verdict"], "ok")

    def test_spam_vision(self):
        self.assertEqual(gate.combine({**V_OK, "real_problem": 0.1}, 0.9)["verdict"], "spam")
        v = gate.combine({**V_OK, "kind": "person_selfie", "kind_p": 0.8, "real_problem": 0.5}, None)
        self.assertEqual((v["verdict"], v["reasons"]), ("spam", ["selfie_or_meme"]))

    def test_suspect_between(self):
        v = gate.combine({**V_OK, "real_problem": 0.5}, None)
        self.assertEqual((v["verdict"], v["reasons"]), ("suspect", ["vision_uncertain"]))
        self.assertEqual(gate.combine({**V_OK, "kind": "meme_or_screenshot", "kind_p": 0.5}, None)["verdict"], "suspect")

    def test_notes(self):
        self.assertEqual(gate.combine(V_OK, 0.05)["verdict"], "suspect")  # good photo, junk text
        self.assertEqual(gate.combine({**V_OK, "real_problem": 0.5}, 0.05)["verdict"], "spam")
        self.assertEqual(gate.combine(V_OK, 0.4)["reasons"], ["notes_uncertain"])

    def test_no_vision(self):
        self.assertEqual(gate.combine(None, 0.9)["reasons"], ["no_vision"])


class Cheap(unittest.TestCase):
    def test_rate(self):
        self.assertEqual(gate.cheap_checks(5, False, False), ([], []))
        self.assertEqual(gate.cheap_checks(6, False, False)[0], ["rate_limited"])

    def test_dup(self):
        self.assertEqual(gate.cheap_checks(1, True, True)[0], ["duplicate_image"])
        self.assertEqual(gate.cheap_checks(1, False, True), ([], ["duplicate_image_other_citizen"]))


def mkdb():
    db = sqlite3.connect(":memory:"); db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE report (id, citizen_id, notes, ai_vision, created_at, image_sha256, verdict, verdict_detail)")
    gate.migrate(db)
    return db


def add(db, rid, cit="c1", notes=None, vis=V_OK, ts="2026-01-01T10:00:00+00:00", sha=None):
    db.execute("INSERT INTO report (id, citizen_id, notes, ai_vision, created_at, image_sha256) VALUES (?,?,?,?,?,?)",
               (rid, cit, notes, json.dumps(vis) if vis else None, ts, sha))


class Stage(unittest.TestCase):
    def run_gate(self, db, rid, attempts=0):
        q = []
        job = {"report_id": rid, "attempts": attempts}
        v = gate.stage_gate(db, job, lambda d, j, k: q.append(k))
        return v, q

    def test_ok_enqueues_summarize_with_notes_call(self):
        db = mkdb(); add(db, "r1", notes="pothole on Main St", sha="a")
        with mock.patch.object(gate, "_post", return_value={"answers": {"real_text": {"noul": 0.95}}}) as p:
            v, q = self.run_gate(db, "r1")
        self.assertEqual((v["verdict"], q, p.call_count), ("ok", ["summarize"], 1))
        self.assertEqual(db.execute("SELECT verdict FROM report").fetchone()[0], "ok")

    def test_spam_not_enqueued(self):
        db = mkdb(); add(db, "r1", vis={**V_OK, "real_problem": 0.1}, sha="a")
        v, q = self.run_gate(db, "r1")
        self.assertEqual((v["verdict"], q), ("spam", []))

    def test_rate_limit(self):
        db = mkdb()
        for i in range(7):
            add(db, f"r{i}", ts=f"2026-01-01T10:0{i}:00+00:00", sha=str(i))
        v, q = self.run_gate(db, "r6")
        self.assertIn("rate_limited", v["reasons"]); self.assertEqual(q, [])

    def test_duplicate_hash(self):
        db = mkdb(); add(db, "r1", sha="same", ts="2026-01-01T09:00:00+00:00"); add(db, "r2", sha="same")
        v, q = self.run_gate(db, "r2")
        self.assertEqual((v["verdict"], v["reasons"]), ("spam", ["duplicate_image"]))
        add(db, "r3", cit="c2", sha="same", ts="2026-01-01T11:00:00+00:00")
        v, q = self.run_gate(db, "r3")
        self.assertEqual((v["verdict"], q), ("suspect", ["summarize"]))

    def test_hash_computed_from_file(self):
        db = mkdb(); add(db, "r1")
        os.makedirs(gate.IMAGE_DIR, exist_ok=True)
        path = os.path.join(gate.IMAGE_DIR, "r1.jpg")
        with open(path, "wb") as f:
            f.write(b"abc")
        self.run_gate(db, "r1")
        self.assertEqual(db.execute("SELECT image_sha256 FROM report").fetchone()[0], gate.sha256_file(path))

    def test_failsafe(self):
        db = mkdb(); add(db, "r1", notes="x", sha="a")
        with mock.patch.object(gate, "_post", side_effect=OSError("down")):
            with self.assertRaises(OSError):
                self.run_gate(db, "r1", attempts=0)  # retried first
            v, q = self.run_gate(db, "r1", attempts=4)
        self.assertEqual((v["verdict"], q), ("suspect", ["summarize"]))
        self.assertIn("gate_unavailable", v["reasons"])


if __name__ == "__main__":
    unittest.main()
