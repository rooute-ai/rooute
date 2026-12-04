"""Dynamic categories: shortlist -> d1-3b decision -> LLM create-or-reuse. The phone is faked; no network."""

import json

import pytest

from app import repo
from app.worker.categorize import (ACCEPT_MARGIN, ACCEPT_P1, MAX_NEW_PER_HOUR, NONE_OPTION, SHORTLIST_K)
from app.worker.common import now
from app.worker.phone import PhoneRequestTooBig
from app.worker.embed import stage_embed
from test_worker import (FakePhone, GOOD, conn, down, env_factory, job_of, new_report,  # noqa: F401 (fixtures)
                         with_attempts)

NEW_CAT = {"name": "Trip Hazard Cables", "domain": "public_safety", "description": "Loose cables across a walkway.",
           "default_pain": 5, "default_effort": 1, "default_cost": 1, "group_radius_m": 20}


def create_reply(**over):
    return json.dumps({"action": "create", "existing_name": None, "new": {**NEW_CAT, **over}})


def far_embed(texts):  # report -> x axis; seeded categories orthogonal (distance 1); new category text near the report
    return [[1.0, 0.0, 0.0] if ("pothole" in t or "Trip Hazard" in t) else [0.0, 1.0, 0.0] for t in texts]


def answer(top, p1=0.95, p2=0.02):
    return {"category": {"choice": top, "probabilities": {top: p1, "other": p2}}}


def unsure(*_a):
    return answer("x", 0.5, 0.4)


def run_embed(conn, env_factory, phone, notes="pothole", verdict=None, attempts=1):
    rid = new_report(conn, notes=notes)
    conn.execute("UPDATE reports SET ai_summary = ?, verdict = ? WHERE id = ?", (GOOD, verdict, rid))
    conn.execute("INSERT INTO ai_jobs (id, report_id, problem_group_id, kind) SELECT ?, id, problem_group_id, 'embed' "
                 "FROM reports WHERE id = ?", (repo.new_id(), rid))
    job = with_attempts(conn, job_of(conn, "embed", rid), attempts)
    stage_embed(conn, job, env_factory(phone))
    return conn.execute("SELECT r.*, c.name AS cname, c.source FROM reports r JOIN categories c "
                        "ON c.id = r.category_id WHERE r.id = ?", (rid,)).fetchone()


def n_cats(conn):
    return conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]


def first_name(conn):
    return conn.execute("SELECT name FROM categories ORDER BY id LIMIT 1").fetchone()[0]


def test_extremely_close_match_skips_the_phone(conn, env_factory):
    phone = FakePhone(systemone=lambda *a: pytest.fail("close"), chat=lambda b: pytest.fail("close"),
                      embed=lambda ts: [[1.0, 0.0] for _ in ts])
    assert run_embed(conn, env_factory, phone)["category_distance"] == pytest.approx(0.0, abs=1e-6)


def test_confident_decision_accepts_existing(conn, env_factory):
    name = first_name(conn)
    phone = FakePhone(systemone=lambda *a: answer(name), chat=lambda b: pytest.fail("confident"), embed=far_embed)
    before = n_cats(conn)
    r = run_embed(conn, env_factory, phone)
    assert r["cname"] == name and n_cats(conn) == before


@pytest.mark.parametrize("p1,p2", [(ACCEPT_P1 - 0.05, 0.0), (0.95, 0.95 - ACCEPT_MARGIN + 0.05)])
def test_unsure_decision_goes_to_llm_which_creates(conn, env_factory, p1, p2):
    name = first_name(conn)
    phone = FakePhone(systemone=lambda *a: answer(name, p1, p2), chat=lambda b: create_reply(), embed=far_embed)
    r = run_embed(conn, env_factory, phone)
    assert r["cname"] == "Trip Hazard Cables" and r["source"] == "llm" and r["category_distance"] == 0
    body = [c for c in phone.calls if c[0] == "chat"][0][1]
    assert body["response_format"]["type"] == "json_schema" and body["chat_template_kwargs"] == {"enable_thinking": False}


def test_escape_option_goes_to_llm(conn, env_factory):
    phone = FakePhone(systemone=lambda *a: answer(NONE_OPTION), chat=lambda b: create_reply(), embed=far_embed)
    assert run_embed(conn, env_factory, phone)["source"] == "llm"


def test_llm_may_reuse_a_shortlisted_category(conn, env_factory):
    def chat(body):
        name = body["messages"][-1]["content"].split("categories:\n- ")[1].split(" (")[0]
        return json.dumps({"action": "use_existing", "existing_name": name, "new": None})
    before = n_cats(conn)
    r = run_embed(conn, env_factory, FakePhone(systemone=unsure, chat=chat, embed=far_embed))
    assert n_cats(conn) == before and r["source"] != "llm"


def test_new_category_is_embedded_and_reused_by_similar_report(conn, env_factory):
    phone = FakePhone(systemone=unsure, chat=lambda b: create_reply(), embed=far_embed)
    run_embed(conn, env_factory, phone)
    cat = conn.execute("SELECT * FROM categories WHERE source = 'llm'").fetchone()
    assert cat["embedding"] and cat["embedding_model"] == "fake-embed" and cat["created_at"]
    again = FakePhone(systemone=lambda *a: pytest.fail("now extremely close"), embed=far_embed)
    assert run_embed(conn, env_factory, again, notes="pothole again")["category_id"] == cat["id"]


def test_phone_down_retries_then_falls_back_to_nearest(conn, env_factory):
    with pytest.raises(Exception):
        run_embed(conn, env_factory, FakePhone(systemone=down, embed=far_embed), attempts=1)
    r = run_embed(conn, env_factory, FakePhone(systemone=down, embed=far_embed), attempts=5)
    assert r["category_id"] is not None and r["category_distance"] == pytest.approx(1.0)


def test_shortlist_is_built_from_embeddings_and_fits_the_budget(conn, env_factory):
    near = conn.execute("SELECT id, domain, name FROM categories ORDER BY id DESC LIMIT 1").fetchone()
    near_text = f"{near['domain']}: {near['name']}"

    def emb(texts):  # one category at distance 0.2 from the report, everything else orthogonal
        return [[1.0, 0.0, 0.0] if "pothole" in t else [0.8, 0.6, 0.0] if t == near_text else [0.0, 1.0, 0.0]
                for t in texts]
    phone = FakePhone(systemone=lambda *a: answer(NONE_OPTION), chat=lambda b: create_reply(), embed=emb)
    run_embed(conn, env_factory, phone)
    call = [c for c in phone.calls if c[0] == "systemone"][0]
    criteria = call[2]["category"]["criteria"]
    assert NONE_OPTION in criteria and len(criteria) <= SHORTLIST_K + 1
    assert next(iter(criteria)) == near["name"]
    assert len(json.dumps(call[1:3])) / 3 < 24100  # tokens, conservative estimate


@pytest.mark.parametrize("reply", [
    "not json", create_reply(name="Spam Bags"), create_reply(name="Cables"), create_reply(default_pain=11),
    create_reply(group_radius_m=900), create_reply(domain="Bad Domain!"), create_reply(name="Unit Test Thing"),
    json.dumps({"action": "use_existing", "existing_name": "Not In Shortlist", "new": None})])
def test_invalid_llm_output_falls_back_to_nearest(conn, env_factory, reply):
    before = n_cats(conn)
    r = run_embed(conn, env_factory, FakePhone(systemone=unsure, chat=lambda b: reply, embed=far_embed))
    assert n_cats(conn) == before and r["category_id"] is not None and r["category_distance"] > 0.3


def test_duplicate_name_reuses_existing_row(conn, env_factory):
    existing = conn.execute("SELECT id, name FROM categories ORDER BY id LIMIT 1").fetchone()
    before = n_cats(conn)
    phone = FakePhone(systemone=unsure, chat=lambda b: create_reply(name=existing["name"].upper()), embed=far_embed)
    r = run_embed(conn, env_factory, phone)
    assert n_cats(conn) == before and r["category_id"] == existing["id"]


def test_rate_limit_caps_new_categories(conn, env_factory):
    for i in range(MAX_NEW_PER_HOUR):
        conn.execute("INSERT INTO categories (domain, name, default_pain, default_effort, default_cost, group_radius_m, "
                     "source, created_at) VALUES ('x', ?, 1, 1, 1, 10, 'llm', ?)", (f"Made Up {i}", now()))
    before = n_cats(conn)
    r = run_embed(conn, env_factory, FakePhone(systemone=unsure, chat=lambda b: create_reply(), embed=far_embed))
    assert n_cats(conn) == before and r["category_id"] is not None


def test_spam_never_creates_and_skips_the_phone(conn, env_factory):
    before = n_cats(conn)
    phone = FakePhone(systemone=lambda *a: pytest.fail("spam"), chat=lambda b: pytest.fail("spam"), embed=far_embed)
    r = run_embed(conn, env_factory, phone, verdict="spam")
    assert n_cats(conn) == before and r["category_id"] is not None


def test_no_categories_creates_the_first(conn, env_factory):
    conn.execute("DELETE FROM categories")
    r = run_embed(conn, env_factory, FakePhone(chat=lambda b: create_reply(), embed=far_embed))
    assert r["cname"] == "Trip Hazard Cables"


@pytest.mark.parametrize("total", [100, 300])
def test_budget_guard_fits_context_with_many_categories(conn, total):
    from app.worker.categorize import CHARS_PER_TOKEN, MAX_PROMPT_TOKENS, decision_question
    for i in range(total):
        conn.execute("INSERT INTO categories (domain, name, description, default_pain, default_effort, default_cost, "
                     "group_radius_m) VALUES ('d', ?, ?, 1, 1, 1, 10)",
                     (f"Generated Category Number {i}", "A fairly long description of the problem. " * 5))
    rows = conn.execute("SELECT * FROM categories ORDER BY id").fetchall()[:SHORTLIST_K]
    q = decision_question(rows, "pothole; deep hole; danger; Main St")
    criteria = q["category"]["criteria"]
    assert len(json.dumps(q)) <= MAX_PROMPT_TOKENS * CHARS_PER_TOKEN
    assert NONE_OPTION in criteria and len(criteria) >= 2
    assert list(criteria)[0] == rows[0]["name"]  # nearest first survives trimming


def test_http_400_drops_least_similar_and_retries(conn, env_factory):
    sizes = []

    def systemone(state, questions, images=None):
        n = len(questions["category"]["criteria"])
        sizes.append(n)
        if len(sizes) == 1:
            raise PhoneRequestTooBig("400")
        return answer(first_name(conn))
    r = run_embed(conn, env_factory, FakePhone(systemone=systemone, chat=lambda b: pytest.fail("confident"),
                                               embed=far_embed))
    assert len(sizes) == 2 and sizes[1] < sizes[0] and r["category_id"] is not None


def test_always_400_falls_back_to_nearest_without_job_retry(conn, env_factory):
    calls = []

    def systemone(*a):
        calls.append(1)
        raise PhoneRequestTooBig("400")
    r = run_embed(conn, env_factory, FakePhone(systemone=systemone, chat=lambda b: pytest.fail("no"), embed=far_embed))
    assert len(calls) == 5 and r["category_id"] is not None and r["category_distance"] == pytest.approx(1.0)
