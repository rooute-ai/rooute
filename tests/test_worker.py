"""AI worker: stages, spam gate, routing rule and scheduler. The phone is faked; no network."""

import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from app import repo
from app.db import connect, init_db
from app.seed import load_categories
from app.worker import gate, route, summarize
from app.worker.common import Env
from app.worker.describe import parse_answers, stage_describe
from app.worker.embed import stage_embed
from app.worker.phone import Phone, PhoneError, from_blob, to_blob
from app.worker.scheduler import STAGES, Scheduler, pick_order

SEED = Path(__file__).resolve().parents[1] / "seed"

VISION_OK = {"kind": "road_damage", "kind_p": 0.9, "real_problem": 0.95, "severity": "Annoying"}


def answers_vision(kind="Roads", p=0.9, real=0.95, sev="2"):
    return {"kind": {"choice": kind, "probabilities": {kind: p, "other": 1 - p}},
            "real_problem": {"noul": real},
            "severity": {"score": 0.5, "legend": {"0": "Cosmetic", "1": "Annoying", "2": "Needs fixing soon",
                                                  "3": "Dangerous now"},
                         "probabilities": {"0": 0.0, "1": 0.1, "2": 0.0, "3": 0.0, sev: 0.9}}}


class FakePhone:
    """Scripted phone. Each handler receives the request and returns the answer, or raises PhoneError."""
    embed_model = "fake-embed"

    def __init__(self, systemone=None, chat=None, embed=None):
        self._systemone, self._chat, self._embed = systemone, chat, embed
        self.calls = []

    def systemone(self, state, questions, images=None):
        self.calls.append(("systemone", state, questions, images))
        return self._systemone(state, questions, images)

    def chat_json(self, body):
        self.calls.append(("chat", body))
        return self._chat(body)

    def embed(self, texts):
        self.calls.append(("embed", texts))
        return self._embed(texts) if self._embed else [[1.0, 0.0] for _ in texts]


def down(*_a, **_k):
    raise PhoneError("down")


@pytest.fixture()
def conn(tmp_path):
    path = tmp_path / "rooute.sqlite3"
    init_db(path)
    c = connect(path)
    load_categories(c, SEED)
    c.commit()
    yield c
    c.close()


@pytest.fixture()
def env_factory(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    Image.new("RGB", (1600, 1200), (100, 100, 100)).save(images / "photo.jpg", "JPEG")

    def make(phone, **kw):
        return Env(phone=phone, images_dir=images, **kw)
    return make


def new_report(conn, notes="pothole on Main St", citizen=None, image="photo.jpg"):
    citizen = repo.ensure_citizen(conn, citizen)
    rid = repo.create_report(conn, citizen, image, 50.0, 14.4, 10.0, notes)
    conn.commit()
    return rid


def job_of(conn, kind, rid=None):
    q = "SELECT * FROM ai_jobs WHERE kind = ?" + (" AND report_id = ?" if rid else "") + " ORDER BY created_at DESC, rowid DESC"
    return conn.execute(q, (kind, rid) if rid else (kind,)).fetchone()


def kinds(conn):
    return [r[0] for r in conn.execute("SELECT kind FROM ai_jobs ORDER BY created_at, rowid")]


def with_attempts(conn, job, n):
    conn.execute("UPDATE ai_jobs SET attempts = ? WHERE id = ?", (n, job["id"]))
    return conn.execute("SELECT * FROM ai_jobs WHERE id = ?", (job["id"],)).fetchone()


def add_dept(conn, name, description=""):
    did = repo.new_id()
    conn.execute("INSERT INTO departments (id, name, description) VALUES (?, ?, ?)", (did, name, description))
    conn.commit()
    return did


def actions(conn, gid):
    return [r[0] for r in conn.execute("SELECT action FROM problem_events WHERE problem_group_id = ? ORDER BY seq", (gid,))]


# ---- schema ---------------------------------------------------------------------------------------------------------

def test_init_db_adds_worker_columns_idempotently(tmp_path):
    path = tmp_path / "x.sqlite3"
    init_db(path)
    init_db(path)
    c = connect(path)
    cols = {r["name"] for r in c.execute("PRAGMA table_info(reports)")}
    assert {"ai_vision", "image_sha256", "verdict", "verdict_detail"} <= cols


# ---- spam gate: combine rules ---------------------------------------------------------------------------------------

def vis(kind="road_damage", kp=0.9, rp=0.95):
    return {"kind": kind, "kind_p": kp, "real_problem": rp, "severity": "Annoying"}


@pytest.mark.parametrize("text, verdict, reason", [
    (0.9, "ok", None),                    # a notes-only report with a clear problem passes
    (0.35, "suspect", "notes_uncertain"),
    (0.05, "spam", "notes_not_problem"),
])
def test_gate_combine_without_photo(text, verdict, reason):
    v = gate.combine(None, text, ([], []), photo=False)
    assert v["verdict"] == verdict and ("no_vision" not in v["reasons"])
    if reason:
        assert reason in v["reasons"]


@pytest.mark.parametrize("vision, text, cheap, verdict, reason", [
    (vis(), 0.9, ([], []), "ok", None),
    (vis("other", 0.9, 0.695), 0.755, ([], []), "ok", None),                             # good notes vouch for unsure photo
    (vis("other", 0.9, 0.695), None, ([], []), "suspect", "vision_uncertain"),
    (vis("other", 0.9, 0.4), 0.9, ([], []), "suspect", "vision_uncertain"),
    (vis(), None, ([], []), "ok", None),                                                 # photo-only report passes
    (vis(rp=0.1), 0.9, ([], []), "spam", "not_real_problem"),
    (vis("person_selfie", 0.9, 0.9), None, ([], []), "spam", "selfie_or_meme"),
    (vis("meme_or_screenshot", 0.5, 0.9), None, ([], []), "suspect", "vision_uncertain"),  # bad kind but unsure
    (vis(rp=0.5), None, ([], []), "suspect", "vision_uncertain"),
    (None, None, ([], []), "suspect", "no_vision"),
    (None, 0.05, ([], []), "spam", "notes_not_problem"),                                 # no photo to vouch for it
    (vis(), 0.05, ([], []), "suspect", "notes_not_problem"),                             # good photo outranks junk text
    (vis(), 0.35, ([], []), "suspect", "notes_uncertain"),
    (vis(), 0.9, (["rate_limited"], []), "spam", "rate_limited"),
    (vis(), 0.9, (["duplicate_image"], []), "spam", "duplicate_image"),
    (vis(), 0.9, ([], ["duplicate_image_other_citizen"]), "suspect", "duplicate_image_other_citizen"),
])
def test_gate_combine(vision, text, cheap, verdict, reason):
    v = gate.combine(vision, text, cheap)
    assert v["verdict"] == verdict
    if reason:
        assert reason in v["reasons"]
    else:
        assert v["reasons"] == []


def test_gate_cheap_checks():
    assert gate.cheap_checks(5, False, False) == ([], [])
    assert gate.cheap_checks(6, False, False) == (["rate_limited"], [])
    assert gate.cheap_checks(1, True, True) == (["duplicate_image"], [])


# ---- describe -------------------------------------------------------------------------------------------------------

def test_parse_answers_validates():
    kinds_ = {"Roads": "x", "other": "y"}
    assert parse_answers(answers_vision(), kinds_) == {"kind": "Roads", "kind_p": 0.9, "real_problem": 0.95,
                                                      "severity": "Needs fixing soon"}
    bad = answers_vision()
    bad["real_problem"]["noul"] = 1.7
    with pytest.raises(PhoneError):
        parse_answers(bad, kinds_)
    with pytest.raises(PhoneError):
        parse_answers({"kind": {"choice": "Roads"}}, kinds_)
    with pytest.raises(PhoneError):
        parse_answers(answers_vision(kind="Alien"), kinds_)


def test_describe_happy_path(conn, env_factory):
    rid = new_report(conn)
    phone = FakePhone(systemone=lambda *a: answers_vision(kind="other"))
    stage_describe(conn, job_of(conn, "describe"), env_factory(phone))
    conn.commit()
    vision = json.loads(conn.execute("SELECT ai_vision FROM reports WHERE id = ?", (rid,)).fetchone()[0])
    assert vision["kind"] == "other" and vision["real_problem"] == 0.95
    assert job_of(conn, "triage", rid) is not None
    _, _, questions, images = phone.calls[0]
    assert images[0].startswith("data:image/jpeg;base64,")
    assert "person_selfie" in questions["kind"]["criteria"]


def test_report_without_photo_skips_the_phone_and_reaches_the_gate(conn, env_factory):
    rid = new_report(conn, image="")
    phone = FakePhone(systemone=lambda *a: pytest.fail("no photo, so no vision call"))
    stage_describe(conn, job_of(conn, "describe"), env_factory(phone))
    stage_gate_job = job_of(conn, "triage", rid)
    assert stage_gate_job is not None and phone.calls == []
    assert conn.execute("SELECT ai_vision FROM reports WHERE id = ?", (rid,)).fetchone()[0] is None


def test_describe_retries_then_falls_back(conn, env_factory):
    rid = new_report(conn)
    env = env_factory(FakePhone(systemone=down))
    job = job_of(conn, "describe")
    with pytest.raises(PhoneError):
        stage_describe(conn, with_attempts(conn, job, 1), env)
    stage_describe(conn, with_attempts(conn, job, 5), env)  # last attempt: carry on without vision
    assert job_of(conn, "triage", rid) is not None
    assert conn.execute("SELECT ai_vision FROM reports WHERE id = ?", (rid,)).fetchone()[0] is None


# ---- gate stage -----------------------------------------------------------------------------------------------------

def set_vision(conn, rid, v):
    conn.execute("UPDATE reports SET ai_vision = ? WHERE id = ?", (json.dumps(v), rid))


def run_gate(conn, env_factory, rid, phone, attempts=1):
    conn.execute("INSERT INTO ai_jobs (id, report_id, problem_group_id, kind, attempts) "
                 "SELECT ?, id, problem_group_id, 'triage', ? FROM reports WHERE id = ?", (repo.new_id(), attempts, rid))
    return gate.stage_gate(conn, job_of(conn, "triage", rid), env_factory(phone))


def test_gate_ok_continues_to_summarize(conn, env_factory):
    rid = new_report(conn)
    set_vision(conn, rid, VISION_OK)
    v = run_gate(conn, env_factory, rid, FakePhone(systemone=lambda *a: {"real_text": {"noul": 0.9}}))
    assert v["verdict"] == "ok"
    assert conn.execute("SELECT verdict FROM reports WHERE id = ?", (rid,)).fetchone()[0] == "ok"
    assert job_of(conn, "summarize", rid) is not None
    assert conn.execute("SELECT image_sha256 FROM reports WHERE id = ?", (rid,)).fetchone()[0]


def test_gate_spam_is_hidden_not_deleted(conn, env_factory):
    rid = new_report(conn)
    set_vision(conn, rid, vis(rp=0.05))
    v = run_gate(conn, env_factory, rid, FakePhone(systemone=lambda *a: {"real_text": {"noul": 0.9}}))
    assert v["verdict"] == "spam"
    assert job_of(conn, "summarize", rid) is None
    gid = conn.execute("SELECT problem_group_id FROM reports WHERE id = ?", (rid,)).fetchone()[0]
    assert actions(conn, gid) == ["created", "closed"]
    assert conn.execute("SELECT resolution FROM problem_events WHERE action = 'closed'").fetchone()[0] == "not_found"
    assert "low priority" in conn.execute("SELECT public_note FROM problem_events WHERE action = 'closed'").fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM reports WHERE id = ?", (rid,)).fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM problem_queue").fetchone()[0] == 0  # gone from the queue


def test_gate_report_without_photo_is_judged_on_notes(conn, env_factory):
    rid = new_report(conn, image="")
    v = run_gate(conn, env_factory, rid, FakePhone(systemone=lambda *a: {"real_text": {"noul": 0.9}}))
    assert v["verdict"] == "ok" and "no_vision" not in v["reasons"]
    assert job_of(conn, "summarize", rid) is not None
    assert conn.execute("SELECT image_sha256 FROM reports WHERE id = ?", (rid,)).fetchone()[0] is None


def test_gate_photo_only_skips_text_call(conn, env_factory):
    rid = new_report(conn, notes=None)
    set_vision(conn, rid, VISION_OK)
    phone = FakePhone(systemone=down)
    assert run_gate(conn, env_factory, rid, phone)["verdict"] == "ok"
    assert phone.calls == []


def test_gate_phone_down_marks_suspect_on_last_attempt(conn, env_factory):
    rid = new_report(conn)
    set_vision(conn, rid, VISION_OK)
    with pytest.raises(PhoneError):
        run_gate(conn, env_factory, rid, FakePhone(systemone=down), attempts=1)
    v = run_gate(conn, env_factory, rid, FakePhone(systemone=down), attempts=5)
    assert v["verdict"] == "suspect" and "gate_unavailable" in v["reasons"]
    assert job_of(conn, "summarize", rid) is not None


def test_gate_duplicate_photo_same_citizen_is_spam_other_citizen_suspect(conn, env_factory):
    a = new_report(conn)
    citizen_a = conn.execute("SELECT citizen_id FROM reports WHERE id = ?", (a,)).fetchone()[0]
    for r in (a,):
        set_vision(conn, r, VISION_OK)
    phone = FakePhone(systemone=lambda *a: {"real_text": {"noul": 0.9}})
    assert run_gate(conn, env_factory, a, phone)["verdict"] == "ok"
    b = new_report(conn, citizen=citizen_a)
    set_vision(conn, b, VISION_OK)
    assert run_gate(conn, env_factory, b, phone)["verdict"] == "spam"
    c = new_report(conn)  # a different citizen sends the same photo
    set_vision(conn, c, VISION_OK)
    v = run_gate(conn, env_factory, c, phone)
    assert v["verdict"] == "suspect" and "duplicate_image_other_citizen" in v["reasons"]


# ---- summarize ------------------------------------------------------------------------------------------------------

GOOD = json.dumps({"object": "pothole", "problem": "deep hole", "severity": "danger to cyclists", "setting": "Main St"})


def test_summarize_happy_path_request_shape(conn, env_factory):
    rid = new_report(conn)
    set_vision(conn, rid, VISION_OK)
    phone = FakePhone(chat=lambda body: GOOD)
    env = env_factory(phone)
    conn.execute("INSERT INTO ai_jobs (id, report_id, problem_group_id, kind) SELECT ?, id, problem_group_id, "
                 "'summarize' FROM reports WHERE id = ?", (repo.new_id(), rid))
    summarize.stage_summarize(conn, job_of(conn, "summarize"), env)
    body = phone.calls[0][1]
    assert body["response_format"]["type"] == "json_schema"
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert len(body["messages"]) == 1 + 2 * 5 + 1 and "photo shows road_damage" in body["messages"][-1]["content"]
    assert json.loads(conn.execute("SELECT ai_summary FROM reports WHERE id = ?", (rid,)).fetchone()[0])["object"] == "pothole"
    assert job_of(conn, "embed", rid) is not None


def test_summarize_invalid_json_retries_once_then_falls_back(conn, env_factory):
    rid = new_report(conn)
    replies = iter(["not json", '{"object": "x"}'])
    phone = FakePhone(chat=lambda body: next(replies))
    summarize.stage_summarize(conn, job_of(conn, "describe"), env_factory(phone))  # any job row for this report
    assert len(phone.calls) == 2
    assert conn.execute("SELECT ai_summary FROM reports WHERE id = ?", (rid,)).fetchone()[0] is None
    assert job_of(conn, "embed", rid) is not None  # fallback: embed will use the raw notes


def test_summarize_first_reply_bad_second_good(conn, env_factory):
    rid = new_report(conn)
    replies = iter(["```oops```", GOOD])
    phone = FakePhone(chat=lambda body: next(replies))
    summarize.stage_summarize(conn, job_of(conn, "describe"), env_factory(phone))
    assert conn.execute("SELECT ai_summary FROM reports WHERE id = ?", (rid,)).fetchone()[0] is not None


def test_summarize_photo_only_uses_template_without_llm(conn, env_factory):
    rid = new_report(conn, notes=None)
    set_vision(conn, rid, vis("waste", 0.9, 0.9))
    phone = FakePhone(chat=down)
    summarize.stage_summarize(conn, job_of(conn, "describe"), env_factory(phone))
    s = json.loads(conn.execute("SELECT ai_summary FROM reports WHERE id = ?", (rid,)).fetchone()[0])
    assert s["object"] == "waste" and s["problem"] == "photo only, no description"
    assert phone.calls == [] and job_of(conn, "embed", rid) is not None


def test_summarize_phone_down_retries_then_falls_back(conn, env_factory):
    rid = new_report(conn)
    env = env_factory(FakePhone(chat=down))
    job = job_of(conn, "describe")
    with pytest.raises(PhoneError):
        summarize.stage_summarize(conn, with_attempts(conn, job, 2), env)
    summarize.stage_summarize(conn, with_attempts(conn, job, 5), env)
    assert job_of(conn, "embed", rid) is not None


# ---- embed ----------------------------------------------------------------------------------------------------------

def test_embed_sets_category_pain_and_group(conn, env_factory):
    rid = new_report(conn)
    conn.execute("UPDATE reports SET ai_summary = ? WHERE id = ?", (GOOD, rid))
    target = conn.execute("SELECT id, default_pain FROM categories ORDER BY id LIMIT 1").fetchone()

    cat = conn.execute("SELECT domain, name FROM categories WHERE id = ?", (target["id"],)).fetchone()
    target_text = f"{cat['domain']}: {cat['name']}"

    def vectors(texts):  # the report and the first category share a vector, the other categories are orthogonal
        return [[1.0, 0.0] if t == target_text or "pothole" in t else [0.0, 1.0] for t in texts]

    phone = FakePhone(embed=vectors)
    conn.execute("INSERT INTO ai_jobs (id, report_id, problem_group_id, kind) SELECT ?, id, problem_group_id, 'embed' "
                 "FROM reports WHERE id = ?", (repo.new_id(), rid))
    stage_embed(conn, job_of(conn, "embed"), env_factory(phone))
    r = conn.execute("SELECT * FROM reports WHERE id = ?", (rid,)).fetchone()
    assert r["category_id"] == target["id"] and r["pain"] == target["default_pain"]
    assert r["category_distance"] == pytest.approx(0.0, abs=1e-6)
    assert list(from_blob(r["embedding"])) == [1.0, 0.0] and r["embedding_model"] == "fake-embed"
    g = conn.execute("SELECT * FROM problem_groups WHERE id = ?", (r["problem_group_id"],)).fetchone()
    assert g["category_id"] == target["id"] and g["summary"] == "pothole; deep hole; danger to cyclists; Main St"
    assert g["embedding"] == r["embedding"] and g["described_at"]
    assert job_of(conn, "route", rid) is not None


def test_blob_roundtrip_768d():
    v = [0.5] * 768
    assert len(to_blob(v)) == 768 * 4 and list(from_blob(to_blob(v))) == v


# ---- routing --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("probs, private_p, expected", [
    ({"Roads": 0.90, "Waste": 0.05, "other": 0.05}, 0.1, ("Roads", "confident")),
    ({"Roads": 0.85, "Waste": 0.05, "other": 0.10}, 0.0, ("Roads", "confident")),        # boundary p1 and margin
    ({"Roads": 0.80, "Waste": 0.05, "other": 0.15}, 0.1, (None, "low_confidence")),      # p1 < 0.85
    ({"Roads": 0.86, "Waste": 0.60, "other": 0.0}, 0.1, (None, "low_confidence")),       # margin < 0.30
    ({"other": 0.95, "Roads": 0.05}, 0.1, (None, "other")),
    ({"Roads": 0.99, "other": 0.01}, 0.5, (None, "private_property")),
])
def test_decide(probs, private_p, expected):
    assert route.decide(probs, private_p) == expected


def run_route(conn, env_factory, rid, phone, attempts=1):
    conn.execute("INSERT INTO ai_jobs (id, report_id, problem_group_id, kind, attempts) "
                 "SELECT ?, id, problem_group_id, 'route', ? FROM reports WHERE id = ?", (repo.new_id(), attempts, rid))
    route.stage_route(conn, job_of(conn, "route", rid), env_factory(phone))
    conn.commit()
    return conn.execute("SELECT problem_group_id FROM reports WHERE id = ?", (rid,)).fetchone()[0]


def routing_answer(probs, private=0.05):
    return lambda *a: {"dept": {"probabilities": probs}, "private_property": {"noul": private}}


def test_route_builds_criteria_from_departments_and_assigns(conn, env_factory):
    roads = add_dept(conn, "Roads", "Potholes and pavement")
    add_dept(conn, "Waste", "Bins and litter")
    rid = new_report(conn)
    conn.execute("UPDATE reports SET ai_summary = ? WHERE id = ?", (GOOD, rid))
    phone = FakePhone(systemone=routing_answer({"Roads": 0.95, "Waste": 0.03, "other": 0.02}))
    gid = run_route(conn, env_factory, rid, phone)
    criteria = phone.calls[0][2]["dept"]["criteria"]
    assert criteria["Roads"] == "Roads: Potholes and pavement" and "other" in criteria and len(criteria) == 3
    assert "object: pothole" in phone.calls[0][1]
    ev = conn.execute("SELECT * FROM problem_events WHERE action = 'assigned'").fetchone()
    assert ev["department_id"] == roads and ev["actor_type"] == "ai" and ev["job_id"]
    assert json.loads(ev["internal_note"])["reason"] == "confident"
    assert actions(conn, gid) == ["created", "assigned"]
    assert conn.execute("SELECT department_id FROM problem_queue").fetchone()[0] == roads


def test_route_not_confident_escalates(conn, env_factory):
    add_dept(conn, "Roads")
    add_dept(conn, "Waste")
    rid = new_report(conn)
    no_match = lambda body: json.dumps({"department_id": None, "confidence": 0.0, "matches_a_department": False,
                                        "reason": "none"})
    gid = run_route(conn, env_factory, rid, FakePhone(systemone=routing_answer({"Roads": 0.5, "Waste": 0.4, "other": 0.1}),
                                                       chat=no_match))
    assert actions(conn, gid) == ["created", "escalated"]


def test_route_phone_down_retries_then_escalates(conn, env_factory):
    add_dept(conn, "Roads")
    rid = new_report(conn)
    with pytest.raises(PhoneError):
        run_route(conn, env_factory, rid, FakePhone(systemone=down), attempts=2)
    gid = run_route(conn, env_factory, rid, FakePhone(systemone=down, chat=down), attempts=5)
    assert actions(conn, gid) == ["created", "escalated"]


def test_route_unknown_labels_in_answer_are_rejected(conn, env_factory):
    add_dept(conn, "Roads")
    rid = new_report(conn)
    with pytest.raises(PhoneError):
        run_route(conn, env_factory, rid, FakePhone(systemone=routing_answer({"Ghosts": 0.99})))


def test_route_without_departments_escalates_without_calling_phone(conn, env_factory):
    rid = new_report(conn)
    phone = FakePhone(systemone=down)
    gid = run_route(conn, env_factory, rid, phone)
    assert actions(conn, gid) == ["created", "escalated"] and phone.calls == []


def test_route_is_idempotent(conn, env_factory):
    add_dept(conn, "Roads")
    rid = new_report(conn)
    phone = FakePhone(systemone=routing_answer({"Roads": 0.95, "other": 0.05}))
    run_route(conn, env_factory, rid, phone)
    gid = run_route(conn, env_factory, rid, phone)
    assert actions(conn, gid) == ["created", "assigned"]


# ---- scheduler ------------------------------------------------------------------------------------------------------

def test_stage_order_keeps_d1_stages_adjacent():
    assert list(STAGES) == ["describe", "triage", "route", "summarize", "embed"]


def test_pick_order_stays_then_yields():
    ks = ["describe", "triage", "route", "summarize", "embed"]
    assert pick_order(ks, 3, 10, 120) == ["summarize", "embed", "describe", "triage", "route"]
    assert pick_order(ks, 3, 121, 120) == ["embed", "describe", "triage", "route", "summarize"]


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def queue(conn, kind, n):
    for _ in range(n):
        rid = new_report(conn)
        conn.execute("UPDATE ai_jobs SET status = 'done' WHERE report_id = ? AND kind = 'describe'", (rid,))
        conn.execute("INSERT INTO ai_jobs (id, report_id, problem_group_id, kind) SELECT ?, id, problem_group_id, ? "
                     "FROM reports WHERE id = ?", (repo.new_id(), kind, rid))
    conn.commit()


@pytest.fixture()
def noop_stages(monkeypatch):
    ran = []
    for k in list(STAGES):
        monkeypatch.setitem(STAGES, k, lambda conn, job, env, k=k: ran.append(k))
    return ran


def test_scheduler_drains_one_stage_before_switching(conn, env_factory, noop_stages):
    queue(conn, "summarize", 3)
    queue(conn, "describe", 2)
    s = Scheduler(conn, env_factory(FakePhone()), clock=Clock())
    s.cur = 3  # currently on summarize
    while s.step():
        pass
    # describe sits earlier in STAGES, but we finish the summarize queue first
    assert noop_stages == ["summarize"] * 3 + ["describe"] * 2


def test_scheduler_yields_after_time_cap(conn, env_factory, noop_stages):
    queue(conn, "summarize", 3)
    queue(conn, "describe", 1)
    clock = Clock()
    s = Scheduler(conn, env_factory(FakePhone()), max_stage_s=120, clock=clock)
    s.cur, s.since = 3, 0.0
    assert s.step() == "summarize"
    clock.t = 121
    assert s.step() == "describe"      # cap exceeded: another model has work, so we switch
    assert s.step() == "summarize"     # and the clock restarted on describe's turn; summarize is the only work
    assert noop_stages == ["summarize", "describe", "summarize"]


def test_scheduler_keeps_going_when_nobody_else_waits(conn, env_factory, noop_stages):
    queue(conn, "summarize", 2)
    clock = Clock()
    s = Scheduler(conn, env_factory(FakePhone()), max_stage_s=120, clock=clock)
    s.cur = 3
    clock.t = 500
    assert s.step() == "summarize" and s.since == 500
    assert s.step() == "summarize"
    assert s.step() is None


def test_scheduler_marks_done_and_retries_then_fails(conn, env_factory, monkeypatch):
    queue(conn, "embed", 1)

    def boom(conn_, job, env):
        raise PhoneError("down")
    monkeypatch.setitem(STAGES, "embed", boom)
    s = Scheduler(conn, env_factory(FakePhone(), max_attempts=2), clock=Clock())
    s.cur = 4
    assert s.step() == "embed"
    j = job_of(conn, "embed")
    assert j["status"] == "queued" and j["attempts"] == 1 and j["error"] == "down" and j["run_after"]
    assert s.step() is None  # backoff: not due yet
    conn.execute("UPDATE ai_jobs SET run_after = NULL WHERE id = ?", (j["id"],))
    assert s.step() == "embed"
    j = job_of(conn, "embed")
    assert j["status"] == "failed" and j["attempts"] == 2 and j["finished_at"]


def test_scheduler_requeues_stale_running_jobs(conn, env_factory, noop_stages):
    queue(conn, "embed", 1)
    conn.execute("UPDATE ai_jobs SET status = 'running', locked_until = '2000-01-01T00:00:00.000Z' WHERE kind = 'embed'")
    conn.commit()
    s = Scheduler(conn, env_factory(FakePhone()), clock=Clock())
    assert s.step() == "embed"
    assert job_of(conn, "embed")["status"] == "done"


def test_full_pipeline_with_fake_phone(conn, env_factory):
    add_dept(conn, "Roads", "Potholes")
    rid = new_report(conn)

    def systemone(state, questions, images):
        if "kind" in questions:
            return answers_vision(kind="other")
        if "real_text" in questions:
            return {"real_text": {"noul": 0.9}}
        return {"dept": {"probabilities": {"Roads": 0.97, "other": 0.03}}, "private_property": {"noul": 0.01}}

    s = Scheduler(conn, env_factory(FakePhone(systemone=systemone, chat=lambda b: GOOD)), clock=Clock())
    ran = []
    while (k := s.step()):
        ran.append(k)
    assert ran == ["describe", "triage", "summarize", "embed", "route"]
    gid = conn.execute("SELECT problem_group_id FROM reports WHERE id = ?", (rid,)).fetchone()[0]
    assert actions(conn, gid) == ["created", "assigned"]
    assert conn.execute("SELECT COUNT(*) FROM ai_jobs WHERE status != 'done'").fetchone()[0] == 0


# ---- phone client (HTTP layer mocked) -------------------------------------------------------------------------------

def phone_with(handler):
    return Phone(url="http://phone.test/v1", key="secret-key", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_phone_embeddings_and_auth_header():
    seen = {}

    def handler(request):
        seen["url"], seen["auth"], seen["body"] = str(request.url), request.headers["authorization"], json.loads(request.content)
        return httpx.Response(200, json={"data": [{"index": 1, "embedding": [3, 4]}, {"index": 0, "embedding": [1, 2]}]})

    out = phone_with(handler).embed(["a", "b"])
    assert out == [[1.0, 2.0], [3.0, 4.0]]
    assert seen["url"] == "http://phone.test/v1/embeddings" and seen["auth"] == "Bearer secret-key"
    assert seen["body"] == {"model": "embeddinggemma-300m", "input": ["a", "b"]}


def test_phone_chat_and_systemone_paths():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
        return httpx.Response(200, json={"answers": {"x": 1}})

    p = phone_with(handler)
    assert p.chat_json({"messages": []}) == "{}"
    assert p.systemone("s", {}) == {"x": 1}
    assert paths == ["/v1/chat/completions", "/v1/systemone"]


def test_phone_errors_never_leak_key_or_url():
    p = phone_with(lambda request: httpx.Response(403, json={"error": "no scope"}))
    with pytest.raises(PhoneError) as e:
        p.systemone("s", {})
    assert "secret-key" not in str(e.value) and "phone.test" not in str(e.value)
    with pytest.raises(PhoneError):
        phone_with(lambda r: httpx.Response(200, json={"nope": 1})).chat_json({})
    with pytest.raises(PhoneError):
        phone_with(lambda r: httpx.Response(200, json={"data": []})).embed(["a"])


# ---- routing: LLM fallback and Unassigned ---------------------------------------------------------------------------

def llm_reply(dept, conf, match=True, reason="fits"):
    return lambda body: json.dumps({"department_id": dept, "confidence": conf, "matches_a_department": match,
                                    "reason": reason})


UNSURE = {"Roads": 0.5, "Waste": 0.4, "other": 0.1}


def unsure_phone(chat, embed=None):
    return FakePhone(systemone=routing_answer(UNSURE), chat=chat, embed=embed)


def chat_calls(phone):
    return [c[1] for c in phone.calls if c[0] == "chat"]


def note_of(conn, action):
    return json.loads(conn.execute("SELECT internal_note FROM problem_events WHERE action = ?", (action,)).fetchone()[0])


def two_depts(conn):
    roads = add_dept(conn, "Roads", "Potholes. Handles: potholes; pavement.")
    return roads, add_dept(conn, "Waste", "Bins and litter. Handles: bins; litter.")


def test_route_d1_confident_never_calls_llm(conn, env_factory):
    two_depts(conn)
    rid = new_report(conn)
    phone = FakePhone(systemone=routing_answer({"Roads": 0.95, "Waste": 0.03, "other": 0.02}), chat=down)
    run_route(conn, env_factory, rid, phone)
    assert [c[0] for c in phone.calls] == ["systemone"] and note_of(conn, "assigned")["source"] == "d1"


def test_route_d1_unsure_llm_confident_assigns(conn, env_factory):
    roads, _ = two_depts(conn)
    rid = new_report(conn)
    conn.execute("UPDATE reports SET ai_summary = ?, ai_vision = ? WHERE id = ?",
                 (GOOD, json.dumps({"kind": "road_damage", "real_problem": 0.9, "severity": "high"}), rid))
    phone = unsure_phone(llm_reply(roads, 0.9))
    gid = run_route(conn, env_factory, rid, phone)
    ev = conn.execute("SELECT * FROM problem_events WHERE action = 'assigned'").fetchone()
    assert ev["department_id"] == roads and actions(conn, gid) == ["created", "assigned"]
    n = note_of(conn, "assigned")
    assert n["source"] == "llm" and n["confidence"] == 0.9 and n["reason"] == "fits"
    body = chat_calls(phone)[0]
    assert body["response_format"]["type"] == "json_schema" and body["chat_template_kwargs"] == {"enable_thinking": False}
    assert "severity high" in body["messages"][1]["content"] and "object: pothole" in body["messages"][1]["content"]


def test_route_llm_no_match_goes_unassigned(conn, env_factory):
    two_depts(conn)
    rid = new_report(conn)
    gid = run_route(conn, env_factory, rid, unsure_phone(llm_reply(None, 0.9, False, "not municipal")))
    assert actions(conn, gid) == ["created", "escalated"]
    ev = conn.execute("SELECT * FROM problem_events WHERE action = 'escalated'").fetchone()
    assert ev["department_id"] is None and "spam" not in ev["public_note"].lower()
    assert note_of(conn, "escalated")["outcome"] == "no_match"
    assert conn.execute("SELECT department_id FROM problem_queue").fetchone()[0] is None


def test_route_llm_invalid_id_is_rejected(conn, env_factory):
    two_depts(conn)
    rid = new_report(conn)
    phone = unsure_phone(llm_reply("not-in-the-lists", 0.99))
    gid = run_route(conn, env_factory, rid, phone)
    assert actions(conn, gid) == ["created", "escalated"]
    assert note_of(conn, "escalated")["reason"] == "invalid_output"
    assert len(chat_calls(phone)) == 2  # one retry for invalid output


def test_route_llm_low_confidence_goes_unassigned(conn, env_factory):
    roads, _ = two_depts(conn)
    rid = new_report(conn)
    gid = run_route(conn, env_factory, rid, unsure_phone(llm_reply(roads, 0.69)))
    assert actions(conn, gid) == ["created", "escalated"]
    assert note_of(conn, "escalated")["outcome"] == "low_confidence"


def test_route_phone_down_last_attempt_unassigned(conn, env_factory):
    two_depts(conn)
    rid = new_report(conn)
    with pytest.raises(PhoneError):  # d1 up, LLM down, not the last attempt: retry
        run_route(conn, env_factory, rid, unsure_phone(down), attempts=2)
    gid = run_route(conn, env_factory, rid, unsure_phone(down), attempts=5)
    assert actions(conn, gid) == ["created", "escalated"]
    assert note_of(conn, "escalated")["reason"] == "phone_unavailable"


def test_route_d1_down_last_attempt_still_tries_llm(conn, env_factory):
    roads, _ = two_depts(conn)
    rid = new_report(conn)
    gid = run_route(conn, env_factory, rid, FakePhone(systemone=down, chat=llm_reply(roads, 0.8)), attempts=5)
    assert actions(conn, gid) == ["created", "assigned"]
    n = note_of(conn, "assigned")
    assert n["d1"] == "failed" and n["list_a"] == [] and n["list_b"]


def test_private_property_skips_llm(conn, env_factory):
    two_depts(conn)
    rid = new_report(conn)
    phone = FakePhone(systemone=routing_answer(UNSURE, private=0.9), chat=down)
    gid = run_route(conn, env_factory, rid, phone)
    assert actions(conn, gid) == ["created", "escalated"] and not chat_calls(phone)


def vec_embed(texts):
    # roads-ish text -> [1,0], waste-ish -> [0,1], everything else [1,1]
    return [[1.0, 0.0] if "otholes" in t or "pothole" in t else [0.0, 1.0] if "Bins" in t else [1.0, 1.0] for t in texts]


def test_llm_gets_two_labelled_lists_and_union_is_validated(conn, env_factory):
    ids = [add_dept(conn, f"Dept{i}", f"Handles: thing{i}.") for i in range(10)]
    roads = add_dept(conn, "Roads", "Potholes. Handles: potholes.")
    rid = new_report(conn)
    conn.execute("UPDATE reports SET ai_summary = ? WHERE id = ?", (GOOD, rid))
    probs = {f"Dept{i}": 0.05 + i * 0.01 for i in range(10)} | {"Roads": 0.01, "other": 0.5}
    phone = FakePhone(systemone=routing_answer(probs), chat=llm_reply(roads, 0.9), embed=vec_embed)
    run_route(conn, env_factory, rid, phone)
    body = chat_calls(phone)[0]
    text = body["messages"][1]["content"]
    a, b = text.split("List A (decision model):")[1].split("List B (embedding similarity):")
    assert a.count("- id=") == 6 and b.count("- id=") == 6 and f"id={roads}" in b and f"id={roads}" not in a
    allowed = body["response_format"]["json_schema"]["schema"]["properties"]["department_id"]["enum"]
    assert roads in allowed and None in allowed and len(allowed) == len(set(allowed))
    assert set(allowed) - {None} <= {*ids, roads}
    assert note_of(conn, "assigned")["list_b"][0] == roads  # nearest by cosine


def test_overlap_is_deduped_and_marked(conn, env_factory):
    roads, waste = two_depts(conn)
    rid = new_report(conn)
    conn.execute("UPDATE reports SET ai_summary = ? WHERE id = ?", (GOOD, rid))
    phone = FakePhone(systemone=routing_answer(UNSURE), chat=llm_reply(roads, 0.9), embed=vec_embed)
    run_route(conn, env_factory, rid, phone)
    body = chat_calls(phone)[0]
    enum = body["response_format"]["json_schema"]["schema"]["properties"]["department_id"]["enum"]
    assert sorted(x for x in enum if x) == sorted([roads, waste]) and len(enum) == 3
    assert body["messages"][1]["content"].count("(also in list") == 4  # both departments are in A and in B


def test_union_validation_rejects_id_outside_lists():
    from app.worker.route_llm import parse_pick
    ok = json.dumps({"department_id": "a", "confidence": 0.8, "matches_a_department": True, "reason": "x"})
    assert parse_pick(ok, {"a", "b"})["department_id"] == "a"
    for bad in (ok.replace('"a"', '"zzz"'), ok.replace("0.8", "1.5"), ok.replace("true", '"yes"'), "{}", "prose"):
        with pytest.raises(ValueError):
            parse_pick(bad, {"a", "b"})


def test_department_embeddings_are_cached_and_refreshed(conn, env_factory):
    from app.worker.route_llm import ensure_department_embeddings
    roads, waste = two_depts(conn)
    phone = FakePhone(embed=vec_embed)
    env = env_factory(phone)
    embeds = lambda: [c for c in phone.calls if c[0] == "embed"]
    ensure_department_embeddings(conn, env)
    assert conn.execute("SELECT COUNT(*) FROM departments WHERE embedding IS NOT NULL").fetchone()[0] == 2
    assert len(embeds()) == 1
    ensure_department_embeddings(conn, env)
    assert len(embeds()) == 1  # cached
    conn.execute("UPDATE departments SET description = 'Bins only. Handles: bins.' WHERE id = ?", (waste,))
    ensure_department_embeddings(conn, env)
    assert len(embeds()) == 2 and len(embeds()[1][1]) == 1  # only the changed department


def test_fifty_department_prompt_fits_the_phone_context():
    import sqlite3
    from app.db import SCHEMA
    from app.model_city import load_model_city
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    load_model_city(c, SEED / "model-city")
    criteria, ids = route.department_options(c)
    assert len(criteria) == 50
    request = json.dumps({"state": "object: pothole; problem: deep hole; severity: dangerous; setting: Main Street",
                          "criteria": {**criteria, "other": route.OTHER}})
    print("50-dept d1 request: chars", len(request), "est tokens", route.est_tokens(request))
    assert route.est_tokens(request) < 3300  # ctx 4096; chars/3 is pessimistic


@pytest.mark.parametrize("rp, kind, notes", [(0.9, "person_selfie", "lol"), (0.05, "meme_or_screenshot", "buy now")])
def test_gate_stub_passes_everything_without_phone(conn, env_factory, rp, kind, notes):
    rid = new_report(conn, notes=notes)
    set_vision(conn, rid, vis(kind, 0.95, rp))
    phone = FakePhone(systemone=down)
    conn.execute("INSERT INTO ai_jobs (id, report_id, problem_group_id, kind, attempts) "
                 "SELECT ?, id, problem_group_id, 'triage', 1 FROM reports WHERE id = ?", (repo.new_id(), rid))
    v = gate.stage_gate(conn, job_of(conn, "triage", rid), env_factory(phone, spam_gate=False))
    assert v == {"verdict": "ok", "reasons": ["gate_stubbed"], "scores": {}}
    assert phone.calls == [] and job_of(conn, "summarize", rid) is not None
    assert conn.execute("SELECT verdict FROM reports WHERE id = ?", (rid,)).fetchone()[0] == "ok"
    gid = conn.execute("SELECT problem_group_id FROM reports WHERE id = ?", (rid,)).fetchone()[0]
    assert "closed" not in actions(conn, gid)
